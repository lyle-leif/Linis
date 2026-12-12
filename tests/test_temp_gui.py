"""Desktop app bridge for old temp files and developer caches (PRD S24/S25).

Sandbox + fake files only: a fake process list (nothing in use), a fake dev_caches module
(no real tool ever runs), and a tiny fake Recycle Bin capacity for the overflow question.
"""

from __future__ import annotations

import os
import sys
import threading
import time
import types
from dataclasses import dataclass, field
from pathlib import Path

import pytest

import linis.core
from linis.core import autoclean, recyclebin, temp_clean
from linis.core.inuse import InUse
from linis.devtools.sandbox import set_times
from linis.gui.api import Api

DAY = 86400
NOW = time.time()


def age(p: Path, days: float) -> None:
    t = NOW - days * DAY
    items = [p] if p.is_file() else [*sorted(p.rglob("*"), reverse=True), p]
    for x in items:
        set_times(x, created=t, modified=t)


def mk(root: Path, rel: str, size: int = 1000, days: float = 40) -> Path:
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"x" * size)
    age(f, days)
    return f


def nobody() -> InUse:
    return InUse(procs=[], rm=lambda paths: [])


@pytest.fixture
def temp(ctx) -> Path:
    t = temp_clean.user_temp(ctx)
    for x in t.iterdir():
        if x.is_file():
            x.unlink()
    mk(t, "1opimmzi/vs_setup/a.dll", 5000)
    mk(t, "1opimmzi/vs_setup/b.dll", 4000)
    mk(t, "VSTelem/log.txt", 3000)
    mk(t, "pytest-of-you/run1/x.bin", 2000)
    mk(t, "old.tmp", 1500)
    mk(t, "fresh/new.bin", 900, days=0.1)          # newer than 7 days: left alone
    return t


@pytest.fixture
def api(ctx, temp):
    a = Api(ctx, opener=lambda t: None, temp_kwargs={"inuse": nobody(), "now": NOW})
    yield a
    a.temp_scan_cancel()
    a.temp_clean_cancel()
    for th in (a._ts_thread, a._tc_thread, a._cc_thread):
        if th is not None:
            th.join(10)
    autoclean.release(ctx)
    a.close()


def wait(fn, timeout: float = 30.0) -> dict:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        p = fn()
        if not p["running"]:
            return p
        time.sleep(0.03)
    raise AssertionError("job did not finish in time")


def scan(api: Api, days=7) -> dict:
    r = api.temp_scan_start(days)
    assert r == {"started": True, "days": days}, r
    p = wait(api.temp_scan_progress)
    assert p["done"] and not p["error"] and not p["cancelled"], p
    res = api.temp_scan_result()
    assert res["has_plan"], res
    return res


def by_name(res: dict) -> dict:
    return {i["name"]: i for i in res["items"]}


# ------------------------------------------------------------------ scan
def test_scan_start_progress_result(api, temp, ctx):
    assert api.temp_scan_result() == {"has_plan": False}
    res = scan(api)
    p = api.temp_scan_progress()
    assert p["n"] >= 5 and p["i"] == p["n"] and p["current_name"] and p["result"]["items"] == len(res["items"])
    names = set(by_name(res))
    assert names == {"1opimmzi", "VSTelem", "pytest-of-you", "old.tmp"}
    assert not any("fresh" in n for n in names)
    assert res["days"] == 7 and res["earlier"] is False and res["roots"] == [str(temp)]
    t = res["totals"]
    assert t["old_bytes"] == 15500 and t["new_bytes"] == 900 and t["in_use_bytes"] == 0
    sizes = [i["size"] for i in res["items"]]
    assert sizes == sorted(sizes, reverse=True) and res["more"] == 0 and res["more_ids"] == []
    assert res["sources"][0]["name"] == "1opimmzi" and res["sources"][0]["old_bytes"] == 9000
    # the plan was saved: a new window (new Api) shows it as an earlier scan
    a2 = Api(ctx, opener=lambda t: None)
    try:
        r2 = a2.temp_scan_result()
        assert r2["has_plan"] and r2["earlier"] is True and r2["totals"]["old_bytes"] == 15500
    finally:
        a2.close()
    assert "error" in api.temp_scan_start(5)          # not a day choice
    o = api.overview()
    assert o["temp"]["old_bytes"] == 15500 and o["temp"]["from"] == "plan" and o["caches"] is None


def test_page_rows_capped_with_stable_rest_ids(api, temp, monkeypatch):
    import linis.gui.api as gui_api

    monkeypatch.setattr(gui_api, "TEMP_PAGE_ROWS", 2)
    res = scan(api)
    assert len(res["items"]) == 2 and res["more"] == 2 and len(res["more_ids"]) == 2
    assert res["more_bytes"] == res["totals"]["old_bytes"] - sum(i["size"] for i in res["items"])
    assert set(res["more_ids"]).isdisjoint(i["id"] for i in res["items"])


# ------------------------------------------------------------------ clean
def test_clean_only_the_given_ids(api, temp):
    res = scan(api)
    ids = by_name(res)
    pick = [ids["VSTelem"]["id"], ids["old.tmp"]["id"]]
    r = api.temp_clean_start(pick, "permanent")
    assert r["started"] and r["items"] == 2 and r["bytes"] == 4500, r
    p = wait(api.temp_clean_progress)
    assert p["done"] and not p["error"], p
    out = p["result"]
    assert out["deleted"] == 2 and out["recycled"] == 0 and not out["skipped"] and out["message"]
    assert api.history()["batches"][0]["purged"] == 2   # shown in the History table's Deleted column
    assert not (temp / "VSTelem").exists() and not (temp / "old.tmp").exists()
    assert (temp / "1opimmzi" / "vs_setup" / "a.dll").exists() and (temp / "pytest-of-you").exists()
    assert (temp / "fresh" / "new.bin").exists()
    after = api.temp_scan_result()
    assert set(by_name(after)) == {"1opimmzi", "pytest-of-you"} and after["totals"]["old_bytes"] == 11000
    # the lock was released: another clean can start
    assert autoclean.acquire(api._ctx)
    autoclean.release(api._ctx)


def test_unknown_ids_ignored_and_paths_rejected(api, temp):
    scan(api)
    target = str(temp / "VSTelem")
    for bad in (target, [target], [str(temp)], "1", None, {"id": 1}, [True], []):
        r = api.temp_clean_start(bad, "permanent")
        assert "error" in r, (bad, r)
    assert "error" in api.temp_clean_start([999, 1000], "permanent")      # not in the plan
    assert "error" in api.temp_clean_start([1], "shred")                  # unknown destination
    assert "error" in api.temp_clean_start([1], str(temp))
    assert (temp / "VSTelem" / "log.txt").exists() and (temp / "old.tmp").exists()
    assert (temp / "1opimmzi").exists() and (temp / "pytest-of-you").exists()
    assert api.temp_clean_progress()["running"] is False
    # unknown ids mixed with a real one: only the real one goes
    old = by_name(api.temp_scan_result())["old.tmp"]["id"]
    assert api.temp_clean_start([old, 999, "C:\\Windows", -1], "permanent")["items"] == 1
    p = wait(api.temp_clean_progress)
    assert p["result"]["deleted"] == 1 and not (temp / "old.tmp").exists() and (temp / "VSTelem").exists()


def test_clean_needs_a_scan_first(ctx, temp):
    a = Api(ctx, opener=lambda t: None, temp_kwargs={"inuse": nobody()})
    try:
        assert "Scan" in a.temp_clean_start([1], "permanent")["error"]
    finally:
        a.close()


def test_busy_refusals(api, temp, ctx):
    res = scan(api)
    one = res["items"][0]["id"]
    assert autoclean.acquire(ctx)                    # e.g. the weekly run holds the lock
    try:
        r = api.temp_clean_start([one], "permanent")
        assert "Another cleanup is running" in r["error"]
    finally:
        autoclean.release(ctx)
    assert (temp / "1opimmzi").exists()

    gate = threading.Event()
    real_plan = temp_clean.plan

    def slow_plan(*a, progress=None, **k):
        gate.wait(10)
        return real_plan(*a, progress=progress, **k)

    import linis.core.temp_clean as tc
    tc.plan = slow_plan
    try:
        assert api.temp_scan_start(7)["started"]
        assert "error" in api.temp_scan_start(7)                   # a second scan
        assert "scanned" in api.temp_clean_start([one], "permanent")["error"]
    finally:
        gate.set()
        tc.plan = real_plan
    wait(api.temp_scan_progress)


def test_recycle_overflow_no_deletes_nothing(api, temp, monkeypatch):
    res = scan(api)
    monkeypatch.setattr(recyclebin, "capacity", lambda drive="C:": recyclebin.BinCapacity(100, 0, False, "test"))
    ids = [i["id"] for i in res["items"]]
    assert api.temp_clean_start(ids, "recycle")["started"]
    end = time.monotonic() + 10
    while api.temp_clean_progress()["overflow"] is None and time.monotonic() < end:
        time.sleep(0.02)
    p = api.temp_clean_progress()
    assert p["running"] and p["overflow"] == 15500
    assert api.temp_overflow_answer(False) == {"ok": True}
    p = wait(api.temp_clean_progress)
    assert p["result"]["declined"] and p["result"]["deleted"] == 0 and p["result"]["recycled"] == 0
    assert p["overflow"] is None
    for n in ("1opimmzi", "VSTelem", "pytest-of-you", "old.tmp"):
        assert (temp / n).exists()
    assert "error" in api.temp_overflow_answer(True)          # nobody is waiting any more


def test_recycle_overflow_yes_deletes_that_part(api, temp, monkeypatch):
    res = scan(api)
    monkeypatch.setattr(recyclebin, "capacity", lambda drive="C:": recyclebin.BinCapacity(100, 0, False, "test"))
    pick = [by_name(res)["VSTelem"]["id"]]
    assert api.temp_clean_start(pick, "recycle")["started"]
    end = time.monotonic() + 10
    while api.temp_clean_progress()["overflow"] is None and time.monotonic() < end:
        time.sleep(0.02)
    assert api.temp_clean_progress()["overflow"] == 3000
    assert api.temp_overflow_answer("true") == {"ok": True}
    p = wait(api.temp_clean_progress)
    assert p["result"]["deleted"] == 1 and not (temp / "VSTelem").exists() and (temp / "old.tmp").exists()


def test_cancel_while_asked_means_no(api, temp, monkeypatch):
    res = scan(api)
    monkeypatch.setattr(recyclebin, "capacity", lambda drive="C:": recyclebin.BinCapacity(100, 0, False, "test"))
    assert api.temp_clean_start([i["id"] for i in res["items"]], "recycle")["started"]
    end = time.monotonic() + 10
    while api.temp_clean_progress()["overflow"] is None and time.monotonic() < end:
        time.sleep(0.02)
    assert api.temp_clean_cancel()["running"]
    p = wait(api.temp_clean_progress)
    assert p["result"]["declined"] and (temp / "VSTelem").exists()


# ------------------------------------------------------------------ settings + never
def test_settings_get_set_and_validation(api, ctx):
    s = api.temp_settings_get()
    assert s["older_days"] == 7 and s["destination"] == "permanent" and s["never"] == [] and s["windows"] is False
    assert s["auto"] == "off" and s["auto_enabled"] is False and s["day_choices"] == [1, 3, 7, 30, 0]
    assert api.temp_settings_set("older_days", 3)["older_days"] == 3
    assert api.temp_settings_set("older_days", "30")["older_days"] == 30
    assert api.temp_settings_set("destination", "recycle")["destination"] == "recycle"
    assert api.temp_settings_set("windows", True)["windows"] is True
    assert api.temp_settings_set("windows", "nope")["windows"] is False
    for k, v in (("older_days", 5), ("older_days", "abc"), ("older_days", True), ("destination", "shred"),
                 ("auto", "daily"), ("never", [str(ctx.home)]), ("always", ["C:\\"]), ("bogus", 1)):
        r = api.temp_settings_set(k, v)
        assert "error" in r and "Something went wrong" not in r["error"], (k, v, r)
    r = api.temp_settings_set("auto", "weekly")          # sandbox: kept in memory, no real task
    assert r["auto"] == "weekly" and r["auto_enabled"] is True
    r = api.temp_settings_set("auto", "off")
    assert r["auto"] == "off" and r["auto_enabled"] is False
    s = api.temp_settings_get()
    assert s["older_days"] == 30 and s["destination"] == "recycle" and s["never"] == []


def test_never_add_by_id_then_remove(api, temp):
    res = scan(api)
    vs = by_name(res)["1opimmzi"]
    r = api.temp_never_add(vs["id"])
    assert r["ok"] and r["name"] == "1opimmzi" and r["removed"] == 1 and r["bytes"] == 9000
    s = api.temp_settings_get()
    assert s["never"] == [str(temp / "1opimmzi")]
    after = api.temp_scan_result()
    assert "1opimmzi" not in by_name(after) and after["totals"]["never_bytes"] == 9000
    assert after["totals"]["old_bytes"] == 6500
    for bad in (str(temp / "VSTelem"), 999, True, None, 1.5):
        assert "error" in api.temp_never_add(bad), bad
    assert api.temp_settings_get()["never"] == [str(temp / "1opimmzi")]
    # the next scan leaves it alone
    res2 = scan(api)
    assert "1opimmzi" not in by_name(res2) and res2["totals"]["never_bytes"] == 9000
    assert "error" in api.temp_never_remove(3) and "error" in api.temp_never_remove("0")
    assert api.temp_never_remove(0)["never"] == []


def test_nested_item_never_adds_its_top_folder(api, temp):
    mk(temp, "mix/old/a.bin", 700)
    mk(temp, "mix/newer/b.bin", 300, days=0.1)
    age(temp / "mix" / "old", 40)
    res = scan(api)
    nested = by_name(res)[os.path.join("mix", "old")]
    assert api.temp_never_add(nested["id"])["name"] == "mix"
    assert api.temp_settings_get()["never"] == [str(temp / "mix")]


# ------------------------------------------------------------------ caches (fake dev_caches)
@dataclass
class CacheItem:
    name: str
    size: int
    detail: str = ""


@dataclass
class Cache:
    tool: str
    label: str
    available: bool
    path: str | None
    size: int
    command: list | None
    hint: str = ""
    note: str = ""
    items: list | None = None
    options: dict = field(default_factory=dict)


@dataclass
class ClearResult:
    tool: str
    ok: bool
    bytes_freed: int
    output: str
    message: str
    partial: bool = False


@pytest.fixture
def fake_dev(monkeypatch):
    ran: list = []
    MODELS = ["qwen2.5vl:3b", "llama3.1:8b"]

    def find(ctx, *, runner=None, which=None):
        ran.append(("find", runner, which))
        return [
            Cache("npm", "npm", True, "C:\\npm-cache", 5 * 1024**3, ["npm.cmd", "cache", "clean", "--force"]),
            Cache("docker", "Docker", True, None, 5 * 1024**3, ["docker", "system", "prune", "-f"],
                  hint="The WSL disk file doesn't shrink by itself.",
                  options={"all": "Also remove unused images and volumes"}),
            Cache("ollama", "Ollama models", True, None, 8 * 1024**3, None,
                  items=[CacheItem("qwen2.5vl:3b", 3 * 1024**3), CacheItem("llama3.1:8b", 5 * 1024**3)]),
            Cache("huggingface", "Hugging Face", True, "C:\\hf", 2000, None,
                  items=[CacheItem("models--a--b", 2000)]),
            Cache("yarn", "yarn", False, None, 0, None),
        ]

    def commands_for(tool, options=None, items=None, *, caches=None):
        if tool == "npm":
            return [["npm.cmd", "cache", "clean", "--force"]]
        if tool == "docker":
            return [["docker", "system", "prune", "-f"] + (["-a", "--volumes"] if options and options.get("all") else [])]
        if tool == "ollama":
            if not items or any(i not in MODELS for i in items):
                raise ValueError("unknown model")
            return [["ollama", "rm", i] for i in items]
        if tool == "huggingface":
            return []
        if tool == "yarn":
            return [["yarn", "cache", "clean"]]
        raise ValueError(f"unknown tool {tool}")

    def clear(ctx, conn, tool, *, options=None, items=None, runner=None, which=None, confirm_permanent=None):
        ran.append(("clear", tool, options, items, runner))
        if tool == "huggingface":
            ok = confirm_permanent(2000)
            return ClearResult(tool, ok, 2000 if ok else 0, "", "Deleted 1 model." if ok else "Nothing was deleted.")
        return ClearResult(tool, True, 1234, "done\n", f"Cleared {tool}.")

    mod = types.SimpleNamespace(TOOLS=("npm", "pnpm", "yarn", "pip", "nuget", "gradle", "docker", "ollama",
                                       "huggingface"),
                                find=find, commands_for=commands_for, clear=clear, Cache=Cache,
                                CacheItem=CacheItem, ClearResult=ClearResult)
    monkeypatch.setitem(sys.modules, "linis.core.dev_caches", mod)
    monkeypatch.setattr(linis.core, "dev_caches", mod, raising=False)
    return ran


@pytest.fixture
def capi(ctx, fake_dev):
    runner = object()
    a = Api(ctx, opener=lambda t: None, caches_kwargs={"runner": runner, "which": lambda n: None})
    a._fake_runner = runner
    yield a
    if a._cc_thread is not None:
        a._cc_ask.release()
        a._cc_thread.join(10)
    a.close()


def test_caches_list_is_cached_and_shaped(capi, fake_dev):
    r = capi.caches_list()
    rows = {c["tool"]: c for c in r["caches"]}
    assert set(rows) == {"npm", "docker", "ollama", "huggingface", "yarn"}
    assert rows["npm"]["command"] == "npm.cmd cache clean --force" and rows["npm"]["items"] is None
    assert rows["docker"]["options"] == {"all": "Also remove unused images and volumes"} and rows["docker"]["hint"]
    assert [i["name"] for i in rows["ollama"]["items"]] == ["qwen2.5vl:3b", "llama3.1:8b"]
    assert rows["yarn"]["available"] is False
    assert r["total"] == sum(c["size"] for c in r["caches"] if c["available"])
    assert fake_dev[0][1] is capi._fake_runner                       # the fake runner was passed through
    capi.caches_list()
    assert sum(1 for x in fake_dev if x[0] == "find") == 1           # cached
    capi.caches_list(True)
    assert sum(1 for x in fake_dev if x[0] == "find") == 2
    assert capi.overview()["caches"]["total"] == r["total"]


def test_caches_commands_and_clear(capi, fake_dev):
    c = capi.caches_commands("docker", {"all": True}, None)
    assert c["commands"] == ["docker system prune -f -a --volumes"]
    assert capi.caches_commands("docker", {}, None)["commands"] == ["docker system prune -f"]
    c = capi.caches_commands("ollama", None, ["llama3.1:8b"])
    assert c["commands"] == ["ollama rm llama3.1:8b"] and c["bytes"] == 5 * 1024**3
    r = capi.caches_clear("npm", None, None)
    assert r["started"] and r["commands"] == ["npm.cmd cache clean --force"]
    p = wait(capi.caches_progress)
    assert p["done"] and p["tool"] == "npm" and p["result"]["ok"] and p["result"]["bytes_freed"] == 1234
    assert ("clear", "npm", None, None, capi._fake_runner) in fake_dev
    assert capi._cl_cache is None                                      # sizes are measured again
    r = capi.caches_clear("ollama", {}, ["qwen2.5vl:3b"])
    assert r["started"]
    wait(capi.caches_progress)
    assert fake_dev[-1][:4] == ("clear", "ollama", None, ["qwen2.5vl:3b"])


def test_caches_refusals_run_nothing(capi, fake_dev):
    for args in (("rm -rf C:\\", None, None), ("npm && del", None, None), ("", None, None),
                 ("yarn", None, None),                          # not installed
                 ("ollama", None, ["qwen2.5vl:3b; rm"]),        # not a listed model
                 ("ollama", None, []), ("ollama", None, None),  # nothing ticked
                 ("ollama", None, "qwen2.5vl:3b"),              # a string, not a list
                 ("npm", None, ["x"]),                          # npm has no models
                 ("docker", {"volumes_too": True}, None),       # unknown option
                 ("docker", ["all"], None)):
        r = capi.caches_clear(*args)
        assert "error" in r and "Something went wrong" not in r["error"], (args, r)
        assert "error" in capi.caches_commands(*args), args
    assert not any(x[0] == "clear" for x in fake_dev)
    assert capi.caches_progress()["running"] is False


def test_huggingface_permanent_confirm_flow(capi, fake_dev):
    assert capi.caches_clear("huggingface", None, ["models--a--b"])["started"]
    end = time.monotonic() + 10
    while capi.caches_progress()["overflow"] is None and time.monotonic() < end:
        time.sleep(0.02)
    assert capi.caches_progress()["overflow"] == 2000
    assert capi.caches_overflow_answer(False) == {"ok": True}
    p = wait(capi.caches_progress)
    assert p["result"]["ok"] is False and p["result"]["bytes_freed"] == 0 and p["overflow"] is None


def test_chat_pending_options_passed_through(api):
    from linis.core import agent as agent_mod

    @dataclass
    class P:
        kind: str = "temp_clean"
        app: str | None = None
        target: str | None = None
        summary: str = "Delete old temp files"
        options: dict = field(default_factory=lambda: {"days": 3, "destination": "recycle"})

    class R:
        text, tables, pending_overrides, model, pending_clean, pending_undo = "ok", [], [], "m", False, None
        pending_action = P()

    class FakeAgent:
        def __init__(self, *a, **k):
            pass

        def ask(self, text):
            return R()

        def clear_pending(self):
            pass

    orig = agent_mod.Agent
    agent_mod.Agent = FakeAgent
    try:
        out = api.chat("clear temp files older than 3 days to recycle bin")
    finally:
        agent_mod.Agent = orig
    assert out["pending_action"]["kind"] == "temp_clean"
    assert out["pending_action"]["options"] == {"days": 3, "destination": "recycle"}


# ------------------------------------------------------------------ caches with the real dev_caches (sandbox fakes)
def test_real_dev_caches_in_the_sandbox(ctx):
    """The real module: in sandbox mode it answers from a JSON file and never starts a program."""
    import json

    dc = pytest.importorskip("linis.core.dev_caches")
    npm_cache = ctx.home / "npm-cache"
    (npm_cache / "_cacache").mkdir(parents=True)
    (npm_cache / "_cacache" / "blob").write_bytes(b"x" * 5000)
    (ctx.home / dc.SANDBOX_FILE).write_text(json.dumps({
        "npm": {"cache": "npm-cache"},
        "ollama": {"models": [{"name": "llama3.1:8b", "size": 4_900_000_000}, {"name": "qwen2.5:3b", "size": 1_900_000_000}]},
    }), encoding="utf-8")
    a = Api(ctx, opener=lambda t: None)
    try:
        rows = {c["tool"]: c for c in a.caches_list()["caches"] if c["available"]}
        assert {"npm", "ollama"} <= set(rows) and rows["npm"]["size"] >= 5000
        assert [i["name"] for i in rows["ollama"]["items"]] == ["llama3.1:8b", "qwen2.5:3b"]
        assert "error" in a.caches_clear("ollama", None, ["llama3.1:8b; del C:\\"])
        assert "error" in a.caches_clear("gradle", None, None)
        assert a.caches_commands("ollama", None, ["qwen2.5:3b"])["commands"][0].endswith("rm qwen2.5:3b")
        assert a.caches_clear("npm", None, None)["started"]
        p = wait(a.caches_progress)
        assert p["result"]["ok"], p
        assert not (npm_cache / "_cacache" / "blob").exists()
        assert a.caches_clear("ollama", {}, ["qwen2.5:3b"])["started"]
        p = wait(a.caches_progress)
        assert p["result"]["ok"], p
        left = {c["tool"]: c for c in a.caches_list()["caches"]}["ollama"]["items"]
        assert [i["name"] for i in left] == ["llama3.1:8b"]
    finally:
        if a._cc_thread is not None:
            a._cc_thread.join(10)
        a.close()
