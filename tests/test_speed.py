"""v1.2.1: the fixes that make Linis fast, without giving up safety. Fake files only."""

from __future__ import annotations

import os
import subprocess
import threading
import time

import pytest

from linis.core import actions, cleanup, dev_caches, llm, temp_clean
from linis.core.agent import Agent
from linis.gui.api import Api


def make(root, rel, size):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\0" * size)
    return p


def junction(link, target):
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
    if r.returncode != 0:
        pytest.skip("can't create a junction here")


# ------------------------------------------------------------------ folder sizes
def test_tree_size_uses_the_listing_and_never_follows_links(tmp_path, monkeypatch):
    make(tmp_path, "outside/big.bin", 5000)
    make(tmp_path, "cache/a.bin", 100)
    make(tmp_path, "cache/sub/deeper/b.bin", 200)
    junction(tmp_path / "cache" / "jump", tmp_path / "outside")
    real, calls = os.lstat, []
    monkeypatch.setattr(os, "lstat", lambda *a, **k: calls.append(a) or real(*a, **k))
    assert cleanup._tree_size(str(tmp_path / "cache")) == 300
    assert len(calls) <= 2                                   # the folder itself, not every entry


def test_parallel_size_matches_and_skips_links(tmp_path, monkeypatch):
    for i in range(30):
        make(tmp_path, f"cache/d{i % 7}/e{i}/f.bin", 10 + i)
    make(tmp_path, "cache/top.bin", 7)
    make(tmp_path, "outside/big.bin", 5000)
    junction(tmp_path / "cache" / "d1" / "jump", tmp_path / "outside")
    monkeypatch.setattr(dev_caches, "SIZE_SPLIT", 4)
    want = sum(10 + i for i in range(30)) + 7
    assert dev_caches._size(str(tmp_path / "cache")) == want == cleanup._tree_size(str(tmp_path / "cache"))
    assert dev_caches._size(str(tmp_path / "nope")) == 0


# ------------------------------------------------------------------ developer caches
def test_caches_are_asked_side_by_side_and_saved(ctx):
    lock, now, most = threading.Lock(), [0], [0]

    def slow(argv, timeout):
        with lock:
            now[0] += 1
            most[0] = max(most[0], now[0])
        time.sleep(0.2)
        with lock:
            now[0] -= 1
        return 1, ""

    found = dev_caches.find(ctx, runner=slow, which=lambda name: name)
    assert most[0] >= 3
    assert [c.tool for c in found] == ["npm", "pnpm", "yarn", "pip", "nuget", "gradle", "docker", "ollama",
                                       "huggingface"]
    when, saved = dev_caches.load(ctx)
    assert saved == found and time.time() - when < 60


def test_remembered_cache_folder_is_only_used_if_the_tool_still_names_it(ctx, tmp_path):
    make(tmp_path, "old/a.bin", 100)
    make(tmp_path, "new/b.bin", 300)
    where = [str(tmp_path / "old")]

    def npm(argv, timeout):
        return 0, where[0]

    def npm_row():
        rows = dev_caches.find(ctx, runner=npm, which=lambda n: n if n == "npm" else None)
        return next(c for c in rows if c.tool == "npm")

    assert npm_row().size == 100
    make(tmp_path, "old/more.bin", 1)
    assert npm_row().size == 101            # measured again, not the saved number
    where[0] = str(tmp_path / "new")
    row = npm_row()
    assert (row.path, row.size) == (where[0], 300)


def test_page_shows_saved_sizes_at_once_and_says_when_stale(ctx, monkeypatch):
    dev_caches.find(ctx, runner=lambda a, t: (1, ""), which=lambda n: None)
    monkeypatch.setattr(dev_caches, "find", lambda *a, **k: pytest.fail("measured while showing saved sizes"))
    api = Api(ctx)
    try:
        r = api.caches_list()
        assert r["caches"] and r["stale"] is False
        monkeypatch.setattr("linis.gui.api.CACHES_TTL", 0)
        assert api.caches_list()["stale"] is True
    finally:
        api.close()


# ------------------------------------------------------------------ the app doesn't queue
def test_a_slow_read_or_change_does_not_hold_up_the_overview(ctx):
    api = Api(ctx)
    gate = threading.Event()
    try:
        api.overview()
        threads = [threading.Thread(target=api._run, args=(lambda: gate.wait(20),)),
                   threading.Thread(target=api._read, args=(lambda: gate.wait(20),))]
        for t in threads:
            t.start()
        time.sleep(0.2)
        start = time.monotonic()
        assert "disk" in api.overview()
        assert time.monotonic() - start < 5
    finally:
        gate.set()
        for t in threads:
            t.join(20)
        api.close()


def test_changes_still_run_one_at_a_time(ctx):
    api = Api(ctx)
    lock, now, most = threading.Lock(), [0], [0]

    def change():
        with lock:
            now[0] += 1
            most[0] = max(most[0], now[0])
        time.sleep(0.1)
        with lock:
            now[0] -= 1
        return {}

    try:
        threads = [threading.Thread(target=api._run, args=(change,)) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)
        assert most[0] == 1
    finally:
        api.close()


def test_temp_summary_file_is_used_until_the_plan_is_newer(ctx, monkeypatch):
    ctx.data_dir.mkdir(parents=True, exist_ok=True)
    (ctx.data_dir / temp_clean.PLAN_FILE).write_text("{}", encoding="utf-8")
    (ctx.data_dir / temp_clean.SUMMARY_FILE).write_text(
        '{"old_bytes": 5, "total_bytes": 9, "days": 7, "when": 1.0, "from": "plan"}', encoding="utf-8")
    later = time.time() + 60
    os.utime(ctx.data_dir / temp_clean.SUMMARY_FILE, (later, later))
    monkeypatch.setattr(temp_clean, "load", lambda c: pytest.fail("parsed the plan"))
    assert temp_clean.summary(ctx)["old_bytes"] == 5
    os.utime(ctx.data_dir / temp_clean.PLAN_FILE, (later + 60, later + 60))
    monkeypatch.setattr(temp_clean, "load", lambda c: None)
    assert temp_clean.summary(ctx)["old_bytes"] == 0


# ------------------------------------------------------------------ chat
@pytest.mark.parametrize("text", ["hello", "Hi there!", "thank you so much", "What can you do?", "help"])
def test_small_talk_is_answered_without_the_model(ctx, conn, monkeypatch, text):
    monkeypatch.setattr(llm, "chat", lambda *a, **k: pytest.fail("asked the model"))
    assert Agent(ctx, conn).ask(text).text


@pytest.mark.parametrize("text", ["hello, delete CapCut", "help me clear temp files", "thanks, now scan"])
def test_small_talk_never_swallows_a_request(ctx, conn, text):
    r = actions.route(ctx, conn, text)
    assert r is None or r.name != "smalltalk"


def test_chat_is_streamed_to_the_page(ctx, monkeypatch):
    from linis.core import agent as agent_mod

    gate = threading.Event()

    def fake_ask(self, text, on_token=None):
        on_token("Your disk ")
        gate.wait(20)
        on_token("is fine.")
        return agent_mod.AgentReply(text="Your disk is fine.")

    monkeypatch.setattr(agent_mod.Agent, "ask", fake_ask)
    api = Api(ctx)
    try:
        assert api.chat_start("how is my disk") == {"started": True}
        end = time.monotonic() + 20
        while not api.chat_progress()["partial"] and time.monotonic() < end:
            time.sleep(0.02)
        p = api.chat_progress()
        assert p["running"] and p["partial"] == "Your disk " and p["reply"] is None
        assert "error" in api.chat_start("again")
        gate.set()
        while api.chat_progress()["running"] and time.monotonic() < end:
            time.sleep(0.02)
        assert api.chat_progress()["reply"]["text"] == "Your disk is fine."
    finally:
        gate.set()
        api.close()


def test_auto_prefers_the_model_that_fits_the_gpu(monkeypatch):
    monkeypatch.setattr(llm, "installed_models", lambda url, timeout=3.0: ["qwen2.5:7b", "qwen2.5:3b"])
    assert llm.resolve_model("http://localhost:11434", "auto") == "qwen2.5:3b"
    assert llm.resolve_model("http://localhost:11434", "qwen2.5:7b") == "qwen2.5:7b"
    assert llm.CHAT_OPTIONS["num_ctx"] == 4096


def test_ollama_is_reached_by_ip_not_by_name():
    assert llm._direct("http://localhost:11434") == "http://127.0.0.1:11434"
    assert llm._direct("http://127.0.0.1:11434") == "http://127.0.0.1:11434"
    assert llm._direct("http://[::1]:11434") == "http://[::1]:11434"
    assert llm._direct("http://localhost.evil.com") == "http://localhost.evil.com"   # never rewritten
