"""The code router answers common questions with real data (no model guesswork)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from linis.core import agent as agent_mod
from linis.core import evidence, intents, llm, scanner, storage


@pytest.fixture
def ready(ctx, conn):
    scanner.scan(ctx, conn)
    evidence.refresh(ctx, conn)
    storage.save(ctx, storage.build_report(ctx))
    return conn


class NoModel:
    """Fails the test if the model is asked anything."""

    def chat(self, *a, **k):
        raise AssertionError("the model should not be called for this question")


# The user's real first chat, which went wrong in v0.3.
TURN1 = "whats the biggest file that eats up my storage?"
TURN2 = "what inside of that file? is it safe to delete it? or not? explain why it should not be deleted"
TURN3 = "show me in table the folders that has the biggest storage in my laptop"
TURN4 = "no, show me all not the download only"


def test_users_four_failed_turns_are_answered_by_code(ctx, ready):
    mem = intents.Memory()
    r1 = intents.route(ctx, ready, TURN1, mem)
    assert r1.name == "biggest_files" and r1.tables and r1.tables[0].rows
    assert r1.topic and Path(r1.topic).is_dir()          # points at the biggest FOLDER
    assert "folder" in r1.text

    r2 = intents.route(ctx, ready, TURN2, mem)
    assert r2.name == "folder_contents" and r2.topic == r1.topic   # "that" = the folder from turn 1
    assert r2.tables and r2.tables[0].rows

    r3 = intents.route(ctx, ready, TURN3, mem)
    assert r3.name == "biggest_folders" and len(r3.tables) >= 2
    assert sum(len(t.rows) for t in r3.tables) > 1
    assert not r3.show_all

    r4 = intents.route(ctx, ready, TURN4, mem)
    assert r4.name == "biggest_folders" and r4.show_all
    assert len(r4.tables) == len(storage.load(ctx).sections)   # every section, not Downloads only


def test_tables_use_real_numbers(ctx, ready):
    rep = storage.load(ctx)
    r = intents.biggest_folders(ctx, rep, show_all=True)
    shown = {row[1]: row[0] for t in r.tables for row in t.rows}
    for sec in rep.sections:
        for e in sec.entries:
            assert shown[e.path] == intents._size(e.size)


def test_temp_safety_explained(ctx, ready, sandbox):
    temp = str(sandbox / "AppData" / "Local" / "Temp")
    r = intents.route(ctx, ready, f"is it safe to delete {temp}?", intents.Memory())
    assert r is not None and "Settings > System > Storage > Temporary files" in r.text
    assert "Don't delete the Temp folder itself" in r.text


def test_named_folder_and_show_all_follow_up(ctx, ready, sandbox):
    mem = intents.Memory()
    r = intents.route(ctx, ready, "what's inside downloads", mem)
    assert r.name == "folder_contents" and Path(r.topic) == sandbox / "Downloads"
    names = {row[1] for row in r.tables[0].rows}
    assert "project.zip" in names and "project\\" in names        # files AND folders
    r = intents.route(ctx, ready, "show all", mem)
    assert r.name == "folder_contents" and r.show_all


def test_marking_and_free_questions_go_to_the_model(ctx, ready):
    mem = intents.Memory()
    for q in ("tick my thesis.docx for deletion", "mark it anyway", "hello, who are you?",
              "why is hello-repo protected?"):
        assert intents.route(ctx, ready, q, mem) is None, q


def test_generic_words_are_not_folder_names(ctx, ready):
    assert intents.find_target(ctx, "the folders that has the biggest storage in my laptop",
                               storage.load(ctx)) is None


def test_no_report_yet(ctx, conn):
    r = intents.route(ctx, conn, "what eats my storage?", intents.Memory())
    assert "linis storage" in r.text


def test_agent_answers_routed_questions_without_the_model(ctx, ready):
    a = agent_mod.Agent(ctx, ready, llm=NoModel())
    r = a.ask(TURN3)
    assert r.tables and r.model is None
    r = a.ask(TURN4)
    assert len(r.tables) == len(storage.load(ctx).sections)
    # The conversation remembers what was shown, for the model's later turns.
    assert "table shown" in a.history[-1]["content"]


def test_no_internal_memo_in_answers_or_history(ctx, ready):
    from tests.test_agent import ScriptedLLM, call, tools_then

    llm_ = ScriptedLLM(*tools_then(call("search_files", query="thesis"), answer="Found it."),
                       {"content": "ok"})
    a = agent_mod.Agent(ctx, ready, llm=llm_)
    r = a.ask("find my thesis please")
    assert "File IDs" not in r.text
    assert all("File IDs from tools" not in m["content"] for m in a.history)
    a.ask("thanks, and the other one?")
    tid = ready.execute("SELECT id FROM files WHERE name = 'thesis.docx'").fetchone()[0]
    grounding = [m["content"] for m in llm_.sent[-1] if m["role"] == "system"][1]
    assert f"thesis.docx = {tid}" in grounding


def test_clean_text_fixes_paths(ctx):
    t = agent_mod.clean_text("Temp is in C:\\\\Users\\\\<YourUsername>\\\\AppData\n(File IDs from tools: a = id 1)", ctx)
    assert t == f"Temp is in C:\\Users\\{ctx.home.name}\\AppData"


def test_best_model_is_picked(monkeypatch):
    monkeypatch.setattr(llm, "installed_models", lambda url, timeout=3.0: ["qwen2.5:3b", "llama3.1:8b"])
    assert llm.resolve_model("http://localhost:11434", "auto") == "llama3.1:8b"
    monkeypatch.setattr(llm, "installed_models", lambda url, timeout=3.0: ["qwen2.5:7b", "qwen2.5:3b"])
    assert llm.resolve_model("http://localhost:11434", "auto") == "qwen2.5:7b"
    assert llm.resolve_model("http://localhost:11434", "mistral") == "mistral"   # user's choice wins
    monkeypatch.setattr(llm, "installed_models", lambda url, timeout=3.0: [])
    assert llm.resolve_model("http://localhost:11434", "auto") == llm.FALLBACK_MODEL


def test_new_tools_are_read_only(ctx, ready, sandbox):
    a = agent_mod.Agent(ctx, ready, llm=NoModel())
    def snapshot():  # user files only (not Linis's own data/audit log, not git internals)
        return sorted((str(p), p.stat().st_mtime_ns) for p in sandbox.rglob("*")
                      if p.is_file() and not {".linis", ".git", "remotes"} & set(p.parts))

    before = snapshot()
    out = a.run_tool("folder_contents", {"path": "Downloads"})
    assert out["items"] and a.memory.topic == str(sandbox / "Downloads")
    out = a.run_tool("biggest_folders", {"section": "all"})
    assert out["sections"]
    assert snapshot() == before
    assert agent_mod.TOOLS["folder_contents"].kind == "read"
    assert agent_mod.TOOLS["biggest_folders"].kind == "read"
    json.dumps(out)
