"""Chat action requests: done (pending for the terminal) or clear feedback, decided by code."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from linis.core import actions, intents
from linis.core.agent import Agent
from tests.test_agent import ScriptedLLM, call, tools_then


def _write(p: Path, n: int) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * n)


class NoModel:
    def chat(self, *a, **k):
        raise AssertionError("the model should not be called")


@pytest.fixture
def home(sandbox: Path) -> Path:
    fake = [
        {"name": "Zeta Video Editor", "publisher": "Zeta Inc.", "install_location": "Programs/ZetaVideo",
         "uninstall": '"C:\\fake\\zeta-uninstall.exe"'},
        {"name": "Orbit Player", "publisher": "Orbit", "uninstall": "orbit-player-uninstall.exe"},
        {"name": "Orbit Studio", "publisher": "Orbit", "uninstall": "orbit-studio-uninstall.exe"},
        {"name": "Tempo Music", "publisher": "Tempo", "uninstall": "tempo-uninstall.exe"},
        {"name": "Python 3.14.3 (64-bit)", "publisher": "Python Software Foundation",
         "install_location": "Programs/Python", "uninstall": "MsiExec.exe /I{11111111-2222-3333-4444-555555555555}"},
        {"name": "Microsoft Visual C++ 2015-2022 Redistributable (x64)", "publisher": "Microsoft Corporation",
         "uninstall": "vc-uninstall.exe"},
    ]
    (sandbox / ".sandbox_installed_apps.json").write_text(json.dumps(fake))
    _write(sandbox / "Programs" / "ZetaVideo" / "zeta.exe", 300_000)
    _write(sandbox / "AppData" / "Local" / "ZetaVideo" / "cache" / "c1.bin", 900_000)
    _write(sandbox / "AppData" / "Local" / "ZetaVideo" / "User Data" / "Projects" / "p1.mp4", 2_000_000)
    _write(sandbox / "Programs" / "Python" / "python.exe", 100_000)
    return sandbox


@pytest.fixture
def agent(ctx, conn, home):
    return Agent(ctx, conn, llm=NoModel())


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("text,verb,imperative,negated", [
    ("delete capcut to free up my space", "delete", True, False),
    ("can you delete zeta", "delete", True, False),
    ("pakidelete zeta", "delete", True, False),
    ("hey linis, please remove zeta", "remove", True, False),
    ("burahin mo zeta", "delete", True, False),
    ("don't delete zeta", "delete", False, True),
    ("huwag burahin zeta", "delete", False, True),
    ("how do I free space?", "free", False, False),
    ("feel free to answer", "free", False, False),
    ("can i delete zeta?", "delete", False, False),
    ("delete zeta, not discord", "delete", True, False),
])
def test_parse(text, verb, imperative, negated):
    p = actions.parse(text)
    assert (p.verb, p.imperative, p.negated) == (verb, imperative, negated)


def test_object_cleaning():
    assert actions.clean_obj("capcut to free up my space", "delete").words == ["capcut"]
    assert actions.clean_obj("zeta, not discord", "delete").words == ["zeta"]
    o = actions.clean_obj("the cache of capcut", "clear")
    assert o.words == ["capcut"] and o.cache_only
    assert actions.clean_obj("report.pdf", "delete").has_ext


# --------------------------------------------------------------------------- #
# Apps
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("text", ["delete zeta video editor to free up my space", "remove zeta",
                                  "can you delete zeta", "burahin mo zeta", "delete zeta, not discord",
                                  "uninstall zeta video editor"])
def test_remove_app_sets_pending_plan(agent, text):
    r = agent.ask(text)
    assert r.pending_action is not None and r.pending_action.kind == "remove_app"
    assert r.pending_action.app == "Zeta Video Editor"
    assert r.pending_action.summary == "Removing Zeta Video Editor…"
    assert "Projects" in r.text and "YOUR" in r.text and "linis undo" in r.text
    assert r.model is None


@pytest.mark.parametrize("text", ["don't delete zeta", "huwag burahin zeta"])
def test_negated_sets_nothing(ctx, conn, home, text):
    a = Agent(ctx, conn, llm=ScriptedLLM({"content": "OK, I won't."}))
    r = a.ask(text)
    assert r.pending_action is None and "didn't change anything" not in r.text


def test_ambiguous_app_asks_to_pick(agent):
    r = agent.ask("delete orbit")
    assert r.pending_action is None and "Orbit Player" in r.text and "Orbit Studio" in r.text
    assert agent.memory.offer is None


def test_temp_is_a_temp_clean_not_tempo(agent):
    r = agent.ask("remove temp files")             # v1.1: Linis cleans old temp files itself (asks first)
    assert r.pending_action.kind == "temp_clean" and r.pending_action.options["days"] is None
    assert "Tempo Music" not in r.text and r.pending_action.app is None


def test_protected_app_feedback_offer_and_yes(agent):
    r = agent.ask("delete python")              # programming tool: asks for the typed name, never runs on its own
    assert r.pending_action.kind == "remove_app" and r.pending_action.needs_typed_name
    agent.clear_pending()
    r = agent.ask("delete visual c++")          # shared runtime: hard block, feedback + safe offer
    assert r.pending_action is None and "can't" in r.text and "say 'yes'" in r.text
    r = agent.ask("yes")
    assert r.pending_action.kind == "open" and r.pending_action.target == "ms-settings:appsfeatures"
    assert r.text.startswith("OK")


def test_offer_dropped_by_unrelated_message(ctx, conn, home):
    a = Agent(ctx, conn, llm=ScriptedLLM({"content": "Hello!"}, {"content": "Yes to what?"}))
    a.ask("delete python")
    a.ask("hello there")
    r = a.ask("yes")
    assert r.pending_action is None


def test_why_after_feedback_is_answered_from_memory(agent):
    agent.ask("delete python")
    r = agent.ask("why?")
    assert "programming" in r.text and r.pending_action is None
    r = agent.ask("remove temp files")
    r = agent.ask("bakit")
    assert "in use" in r.text and "asks you first" in r.text


def test_why_after_model_answer_goes_to_model(ctx, conn, home):
    fake = ScriptedLLM({"content": "Here you go."}, {"content": "Because the model says so."})
    a = Agent(ctx, conn, llm=fake)
    a.ask("delete python")                      # code feedback (turn 1)
    a.ask("tell me a joke")                     # model (turn 2)
    r = a.ask("why")                            # about turn 2: the model answers
    assert r.text == "Because the model says so." and len(fake.sent) == 2


def test_guard_after_model_does_nothing(ctx, conn, home):
    a = Agent(ctx, conn, llm=ScriptedLLM({"content": "Sure, your stuff is wiped!"}))
    r = a.ask("wipe my stuff")
    assert "I didn't change anything" in r.text and "Zeta Video Editor" in r.text and "undo" in r.text


def test_no_guard_for_questions_or_when_tools_acted(ctx, conn, home):
    a = Agent(ctx, conn, llm=ScriptedLLM({"content": "Use Storage Sense or remove apps."}))
    r = a.ask("how do I free space?")
    assert "didn't change anything" not in r.text
    a = Agent(ctx, conn, llm=ScriptedLLM(*tools_then(call("scan"), answer="Scanned.")))
    r = a.ask("wipe my stuff")
    assert "didn't change anything" not in r.text


def test_clear_cache(agent):
    r = agent.ask("clear zeta cache")
    assert r.pending_action.kind == "clear_cache" and r.pending_action.app == "Zeta Video Editor"
    assert "close" in r.text
    r = agent.ask("delete zeta's cache")
    assert r.pending_action.kind == "clear_cache"


def test_empty_leftovers(agent):
    r = agent.ask("empty zeta leftovers")
    assert r.pending_action.kind == "empty_leftovers" and r.pending_action.app == "Zeta Video Editor"
    r = agent.ask("delete capcut leftovers from the recycle bin")
    assert r.pending_action.kind == "empty_leftovers" and r.pending_action.app == "Capcut"


@pytest.mark.parametrize("text,kind", [("scan", "scan"), ("undo", "undo"), ("undo the last clean", "undo"),
                                       ("clean the junk", "quick"), ("clean now", "clean"),
                                       ("clean the ticked files", "clean"), ("please restore", "undo")])
def test_short_commands(agent, text, kind):
    assert agent.ask(text).pending_action.kind == kind


def test_pending_never_carries_over(agent):
    assert agent.ask("scan").pending_action is not None
    agent.ask("delete orbit")
    assert agent.pending_action is None
    agent.ask("scan")
    agent.clear_pending()
    assert agent.pending_action is None


def test_impossible_requests_get_feedback(agent, home):
    r = agent.ask("move my photos to D:")
    assert r.pending_action is None and "I can't move" in r.text and "What I can do instead" in r.text
    r = agent.ask("move my downloads to D:")
    assert agent.memory.offer is not None and agent.memory.offer.target == str(home / "Downloads")
    r = agent.ask("delete everything in windows")
    assert r.pending_action is None and "I can't delete" in r.text
    r = agent.ask("uninstall photoshop")
    assert "can't find" in r.text and r.pending_action is None


def test_file_names_still_go_to_direct_mark(ctx, conn, home):
    from linis.core import evidence, scanner

    scanner.scan(ctx, conn)
    evidence.refresh(ctx, conn)
    a = Agent(ctx, conn, llm=NoModel())
    r = a.ask("delete report.pdf")
    assert r.pending_action is None
    assert any(c["name"] == "mark" for c in r.tool_calls) or "report.pdf" in r.text


def test_verdict_names_the_owning_app(ctx, conn, home):
    from linis.core import apps, intents

    apps.save(ctx, apps.build_report(ctx))
    lines = intents._verdict(ctx, conn, str(home / "AppData" / "Local" / "ZetaVideo"))
    assert any("This is Zeta Video Editor's data" in l and "clear Zeta Video Editor cache" in l for l in lines)


def test_empty_recycle_bin_gives_feedback_and_safe_offer(ctx, conn, home):
    from linis.core import actions

    r = actions.route(ctx, conn, "empty my recycle bin", intents.Memory())
    assert r is not None and r.pending is None and "can't empty your whole Recycle Bin" in r.text
    assert r.offer is not None and r.offer.kind in ("open", "empty_leftovers")


def test_negated_app_request_is_acknowledged(ctx, conn, home):
    r = actions.route(ctx, conn, "don't delete zeta video editor", intents.Memory())
    assert r is not None and r.pending is None and r.offer is None and "won't touch" in r.text
