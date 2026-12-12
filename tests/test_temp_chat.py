"""Chat: "clean my temp files", "clear npm cache", "remove ollama model X" — always a Pending, never an action."""

from __future__ import annotations

import json
import time

import pytest

from linis.core import actions, audit, dev_caches, temp_clean
from linis.core.agent import Agent
from linis.devtools.sandbox import set_times


class NoModel:
    def chat(self, *a, **k):
        raise AssertionError("the model should not be called")


@pytest.fixture
def home(ctx):
    t = temp_clean.user_temp(ctx)
    old = t / "oldjunk" / "a.bin"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_bytes(b"x" * 4000)
    tt = time.time() - 40 * 86400
    for p in (old, old.parent):
        set_times(p, created=tt, modified=tt)
    cache = ctx.home / "npm-cache"
    cache.mkdir()
    (cache / "blob").write_bytes(b"x" * 100)
    data = {"npm": {"cache": "npm-cache"}, "py": {"cache": "npm-cache", "version": "3.14.0"},
            "docker": {"images": 10},
            "ollama": {"models": [{"name": "llama3.1:8b", "size": 4_900_000_000},
                                  {"name": "qwen2.5:3b", "size": 1_900_000_000}]}}
    (ctx.home / dev_caches.SANDBOX_FILE).write_text(json.dumps(data))
    return ctx.home


def route(ctx, conn, text):
    return actions.route(ctx, conn, text)


@pytest.mark.parametrize("text,days,dest", [
    ("clean my temp files", None, None),
    ("delete temp files older than 3 days", 3, None),
    ("clear temp not in use", 0, None),
    ("clean temp to recycle bin", None, "recycle"),
    ("delete temp files older than a week permanently", 7, "permanent"),
    ("please remove temporary files older than 2 days", 3, None),
    ("delete temp older than 1 month", 30, None),
    ("linisin ang temp", None, None),
    ("burahin mo ang temp files sa recycle bin", None, "recycle"),
])
def test_temp_phrases(ctx, conn, home, text, days, dest):
    r = route(ctx, conn, text)
    assert r is not None and r.pending is not None and r.pending.kind == "temp_clean", text
    assert r.pending.options == {"days": days, "destination": dest, "tools": [], "models": [], "docker_all": False}
    assert "I'll show you the list and ask first" in r.text


def test_temp_reply_states_options(ctx, conn, home):
    r = route(ctx, conn, "delete temp files older than 3 days")
    assert r.text.startswith("I'll look for temp files older than 3 days and delete them permanently — "
                             "I'll show you the list and ask first.")
    r = route(ctx, conn, "clear temp not in use to the recycle bin")
    assert "that aren't in use (any age) and move them to the Recycle Bin" in r.text
    temp_clean.set_setting(conn, "older_days", 30)
    r = route(ctx, conn, "clean my temp files")
    assert "older than 30 days" in r.text and "saved settings" in r.text and r.pending.options["days"] is None


def test_temp_too_long_and_not_imperative(ctx, conn, home):
    r = route(ctx, conn, "delete temp files older than 90 days")
    assert r.pending is None and "1, 3, 7 or 30" in r.text
    assert route(ctx, conn, "don't delete my temp files") is None or route(ctx, conn, "don't delete my temp files").pending is None
    r = route(ctx, conn, "what's inside temp")
    assert r is None or r.pending is None


@pytest.mark.parametrize("text,tools,models,docker_all", [
    ("clear npm cache", ["npm"], [], False),
    ("clear npm and pip cache", ["npm", "pip"], [], False),
    ("please clean the pip cache", ["pip"], [], False),
    ("remove ollama model llama3.1:8b", ["ollama"], ["llama3.1:8b"], False),
    ("delete ollama models llama3.1:8b and qwen2.5:3b", ["ollama"], ["llama3.1:8b", "qwen2.5:3b"], False),
    ("prune docker", ["docker"], [], False),
    ("prune docker all", ["docker"], [], True),
    ("clear docker cache and npm cache", ["docker", "npm"], [], False),
    ("linisin ang npm cache", ["npm"], [], False),
    ("clear nuget cache", ["nuget"], [], False),
    ("clear dotnet cache", ["nuget"], [], False),
])
def test_cache_phrases(ctx, conn, home, text, tools, models, docker_all):
    r = route(ctx, conn, text)
    assert r is not None and r.pending is not None and r.pending.kind == "cache_clear", text
    o = r.pending.options
    assert o["tools"] == tools and o["models"] == models and o["docker_all"] == docker_all
    assert "ask first" in r.text


def test_cache_reply_states_commands(ctx, conn, home):
    r = route(ctx, conn, "clear npm and pip cache")
    assert "npm cache clean --force" in r.text and "py -m pip cache purge" in r.text
    r = route(ctx, conn, "prune docker all")
    assert "-a --volumes" in r.text and "unused images and volumes" in r.text
    r = route(ctx, conn, "remove ollama model llama3.1:8b")
    assert "llama3.1:8b" in r.text and "ollama rm" in r.text


def test_unknown_model_lists_installed_no_pending(ctx, conn, home):
    r = route(ctx, conn, "remove ollama model mistral:7b")
    assert r.pending is None and "mistral:7b" in r.text and "llama3.1:8b" in r.text and "qwen2.5:3b" in r.text
    r = route(ctx, conn, "remove ollama models")
    assert r.pending is None and "Which Ollama model" in r.text and "llama3.1:8b" in r.text
    r = route(ctx, conn, "remove ollama model llama3.1")       # no such tag; not :latest either
    assert r.pending is None


def test_gradle_and_app_names_are_not_cache_clears(ctx, conn, home):
    r = route(ctx, conn, "clear gradle cache")
    assert r.pending is None and "gradle --stop" in r.text
    r = route(ctx, conn, "delete docker")        # an app removal request, not a prune
    assert r is None or r.pending is None or r.pending.kind != "cache_clear"
    r = route(ctx, conn, "don't clear npm cache")
    assert r is None or r.pending is None


def test_agent_never_acts_only_pending(ctx, conn, home):
    a = Agent(ctx, conn, llm=NoModel())
    for text in ("clean my temp files", "clear temp not in use", "clear npm cache", "prune docker all",
                 "remove ollama model llama3.1:8b"):
        r = a.ask(text)
        assert r.pending_action is not None and r.pending_action.kind in ("temp_clean", "cache_clear")
        a.clear_pending()
    assert (temp_clean.user_temp(ctx) / "oldjunk" / "a.bin").exists()
    assert (ctx.home / "npm-cache" / "blob").exists()
    assert not audit.read(ctx, "cache_clear") and not audit.read(ctx, "temp_clean_start")
    models = json.loads((ctx.home / dev_caches.SANDBOX_FILE).read_text())["ollama"]["models"]
    assert len(models) == 2


def test_chat_terminal_asks_before_acting(ctx, conn, home, monkeypatch):
    from linis.cli import chat_cmd, main, temp_cmd

    monkeypatch.setattr(main.state, "ctx", ctx)
    asked = []
    monkeypatch.setattr(temp_cmd, "_ask_yes", lambda q: asked.append(q) or False)

    class FakeAgent:
        def __init__(self):
            self.conn = conn

    chat_cmd._do_action(FakeAgent(), actions.Pending("temp_clean", options={"days": 7, "destination": None}))
    chat_cmd._do_action(FakeAgent(), actions.Pending("cache_clear", options={
        "tools": ["npm", "ollama", "docker"], "models": ["llama3.1:8b"], "docker_all": True}))
    assert any("permanently? This can't be undone." in q for q in asked)
    assert sum(q.startswith("Run ") for q in asked) == 3
    assert (temp_clean.user_temp(ctx) / "oldjunk" / "a.bin").exists() and (ctx.home / "npm-cache" / "blob").exists()
    assert not audit.read(ctx, "cache_clear")
    # yes: the sandbox fake tool clears the npm cache
    monkeypatch.setattr(temp_cmd, "_ask_yes", lambda q: True)
    chat_cmd._do_action(FakeAgent(), actions.Pending("cache_clear", options={"tools": ["npm"], "models": [],
                                                                             "docker_all": False}))
    assert not (ctx.home / "npm-cache" / "blob").exists()
