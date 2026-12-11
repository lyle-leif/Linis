"""Screenshot Analyzer: the ``linis screens`` command and the chat routes (fake PNGs, fake OCR and vision)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from linis.core import actions, scanner, screens
from linis.core.agent import Agent
from linis.devtools.sandbox import set_times
from tests.test_actions import NoModel
from tests.test_cli import run

DAY = 86400
BLANK = "Screenshot 2025-03-01 080000.png"
DUP_OLD = "Screenshot 2025-03-02 080000.png"
DUP_NEW = "Screenshot 2025-03-03 080000.png"
RECEIPT = "Screenshot 2025-03-04 080000.png"
ERROR = "Screenshot 2025-03-05 080000.png"
TEXTS = {
    BLANK: "",
    DUP_OLD: "when the code works on the first try",
    DUP_NEW: "when the code works on the first try",
    RECEIPT: "GCash Sent to Juan Ref No. 5551234 Amount Paid PHP 500.00",
    ERROR: "Error 404 page not found",
}
CAPTIONS = {
    BLANK: ("an empty white screen", []),
    DUP_OLD: ("a funny meme about programming", ["meme"]),
    DUP_NEW: ("a funny meme about programming", ["meme"]),
    RECEIPT: ("a payment confirmation screen", ["receipt"]),
    ERROR: ("a browser page with an error", ["other"]),
}
PRIVATE = "5551234"           # part of the receipt's OCR text: must never show in lists or chat


def _png(path: Path, kind: str, tweak: int = 0) -> None:
    from PIL import Image, ImageDraw

    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (400, 300), "white")
    if kind != "blank":
        d = ImageDraw.Draw(im)
        for i in range(0, 400, 40):
            d.rectangle([i, 0, i + 19, 300], fill=(i % 256, 40, 200 - i % 200))
        d.rectangle([20, 20, 200, 120], fill="black")
        if tweak:
            im.putpixel((399, 299), (tweak, tweak, tweak))      # different bytes, same picture
        if kind == "receipt":
            d.rectangle([220, 160, 380, 280], fill=(0, 90, 220))
        if kind == "error":
            d.ellipse([220, 160, 380, 280], fill=(200, 0, 0))
    im.save(path, "PNG")


@pytest.fixture
def shots(sandbox: Path, ctx) -> Path:
    folder = ctx.folders["Screenshots"]
    now = time.time()
    for name, kind, tweak, age in [(BLANK, "blank", 0, 90), (DUP_OLD, "pic", 0, 80), (DUP_NEW, "pic", 7, 70),
                                   (RECEIPT, "receipt", 0, 60), (ERROR, "error", 0, 50)]:
        p = folder / name
        _png(p, kind, tweak)
        set_times(p, created=now - age * DAY, modified=now - age * DAY)
    return folder


@pytest.fixture
def fake_ai(monkeypatch):
    def fake_ocr(path):
        return TEXTS.get(Path(path).name, "")

    def fake_describe(conn, path, text, model, **k):
        cap, tags = CAPTIONS.get(Path(path).name, ("", []))
        return {"caption": cap, "tags": list(tags), "personal": False}

    monkeypatch.setattr(screens, "ocr_available", lambda: True)
    monkeypatch.setattr(screens, "ocr", fake_ocr)
    monkeypatch.setattr(screens, "describe", fake_describe)
    monkeypatch.setattr(screens, "vision_model", lambda conn, **k: "qwen2.5vl:3b")
    return monkeypatch


@pytest.fixture
def scanned(ctx, conn, shots, fake_ai):
    scanner.scan(ctx, conn)
    return conn


def _analyze(ctx, conn):
    return screens.analyze(ctx, conn)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def test_cli_analyze_shows_table_and_suggestions(sandbox, scanned):
    r = run(sandbox, "screens")
    assert r.exit_code == 0, r.output
    assert "Screenshots by tag" in r.output
    for tag in ("blank", "meme", "receipt", "error"):
        assert tag in r.output
    assert "suggested" in r.output and "linis review / linis browse / the desktop app" in r.output
    assert "Vision model: qwen2.5vl:3b" in r.output and "Analyzed 5 screenshot(s)" in r.output
    assert PRIVATE not in r.output
    sugs = {s["name"]: s for s in actions.screen_suggestions(scanned)}
    assert sugs[BLANK]["confidence"] == "medium" and sugs[DUP_OLD]["confidence"] == "medium"
    assert sugs[DUP_OLD]["keeper_id"] is not None                                  # the newest copy stays
    assert RECEIPT not in sugs and ERROR not in sugs
    assert DUP_NEW not in sugs or sugs[DUP_NEW]["confidence"] == "low"             # only "old meme"
    assert not scanned.execute("SELECT COUNT(*) FROM marks").fetchone()[0]        # nothing ticked for you
    r = run(sandbox, "screens")                                                     # unchanged: skipped
    assert "unchanged" in r.output


def test_cli_text_only_and_missing_vision_model(sandbox, scanned, fake_ai):
    r = run(sandbox, "screens", "--text-only", "--limit", "2")
    assert r.exit_code == 0 and "Analyzed 2 screenshot(s)" in r.output and "none (text only)" in r.output
    assert "ollama pull" not in r.output
    fake_ai.setattr(screens, "vision_model", lambda conn, **k: None)
    r = run(sandbox, "screens")
    assert "ollama pull qwen2.5vl:3b" in r.output


def test_cli_needs_scan_first(sandbox, shots, fake_ai):
    r = run(sandbox, "screens")
    assert "No scan yet" in r.output


def test_cli_show_with_and_without_text(sandbox, ctx, scanned):
    _analyze(ctx, scanned)
    r = run(sandbox, "screens", "show", RECEIPT)
    assert r.exit_code == 0, r.output
    assert "payment confirmation" in r.output and "receipt" in r.output and "Kept:" in r.output
    assert PRIVATE not in r.output and "--text" in r.output
    r = run(sandbox, "screens", "show", RECEIPT, "--text")
    assert PRIVATE in r.output
    r = run(sandbox, "screens", "show", BLANK)
    assert "Suggested" in r.output and "Blank" in r.output
    r = run(sandbox, "screens", "show", "Screenshot 2025")
    assert r.exit_code == 1 and "be more specific" in r.output
    r = run(sandbox, "screens", "show", "nothing-like-this")
    assert r.exit_code == 1 and "No analyzed screenshot" in r.output


def test_cli_find(sandbox, ctx, scanned):
    _analyze(ctx, scanned)
    r = run(sandbox, "screens", "find", "gcash")
    assert r.exit_code == 0 and RECEIPT in r.output and ERROR not in r.output
    assert PRIVATE not in r.output and "PHP" not in r.output
    r = run(sandbox, "screens", "find", "error", "404")
    assert ERROR in r.output and RECEIPT not in r.output
    r = run(sandbox, "screens", "find", "zzzz")
    assert r.exit_code == 1 and "No screenshot matches" in r.output


def test_cli_forget_needs_the_typed_word(sandbox, ctx, scanned):
    _analyze(ctx, scanned)
    r = run(sandbox, "screens", "forget", input="yes\n")
    assert "Cancelled" in r.output and len(screens.listing(scanned)) == 5
    r = run(sandbox, "screens", "forget", input="forget\n")
    assert r.exit_code == 0 and "Erased" in r.output
    assert screens.listing(scanned) == [] and actions.screen_suggestions(scanned) == []
    assert (ctx.folders["Screenshots"] / BLANK).exists()                          # files untouched


def test_help_is_listed(sandbox):
    r = run(sandbox, "--help")
    assert "screens" in r.output
    r = run(sandbox, "screens", "--help")
    assert "--text-only" in r.output and "forget" in r.output


# --------------------------------------------------------------------------- #
# Chat
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("text", ["analyze my screenshots", "check my screenshots", "suriin screenshots",
                                  "can you analyze my screenshots please"])
def test_chat_analyze_asks_first(ctx, scanned, text):
    a = Agent(ctx, scanned, llm=NoModel())
    r = a.ask(text)
    assert r.pending_action is not None and r.pending_action.kind == "screens_analyze"
    assert "y" in r.text and r.model is None
    assert screens.listing(scanned) == []                                          # nothing ran yet


def test_chat_which_to_delete_offers_analyze_first(ctx, scanned):
    a = Agent(ctx, scanned, llm=NoModel())
    r = a.ask("which screenshots can I delete?")
    assert r.pending_action is None and "haven't looked" in r.text and "say 'yes'" in r.text
    r = a.ask("yes")
    assert r.pending_action.kind == "screens_analyze"


@pytest.mark.parametrize("text", ["which screenshots can I delete", "screenshots to clean",
                                  "what screenshots are safe to remove?"])
def test_chat_suggestion_table(ctx, scanned, text):
    _analyze(ctx, scanned)
    a = Agent(ctx, scanned, llm=NoModel())
    r = a.ask(text)
    assert r.pending_action is None and r.tables
    names = [row[1] for row in r.tables[0].rows]
    assert BLANK in names and DUP_OLD in names and RECEIPT not in names and ERROR not in names
    assert "linis browse" in r.text and "in the app" in r.text
    assert PRIVATE not in str(r.tables) + r.text
    r = a.ask("why?")
    assert "personal" in r.text


def test_chat_all_recent_says_so(ctx, scanned):
    now = time.time()
    for p in ctx.folders["Screenshots"].glob("*.png"):
        set_times(p, created=now - 3600, modified=now - 3600)
    scanner.scan(ctx, scanned)
    _analyze(ctx, scanned)
    assert actions.screen_suggestions(scanned) == []
    a = Agent(ctx, scanned, llm=NoModel())
    r = a.ask("which screenshots can I delete")
    assert "newer than 14 days" in r.text and r.pending_action is None


@pytest.mark.parametrize("text,want,not_want", [("find my gcash screenshot", RECEIPT, ERROR),
                                                ("screenshot with error 404", ERROR, RECEIPT)])
def test_chat_find(ctx, scanned, text, want, not_want):
    _analyze(ctx, scanned)
    a = Agent(ctx, scanned, llm=NoModel())
    r = a.ask(text)
    assert r.tables and r.pending_action is None
    names = [row[1] for row in r.tables[0].rows]
    assert want in names and not_want not in names
    everything = str(r.tables) + r.text
    assert PRIVATE not in everything and "Amount Paid" not in everything and "page not found" not in everything


def test_chat_find_no_hits_is_not_silent(ctx, scanned):
    _analyze(ctx, scanned)
    r = Agent(ctx, scanned, llm=NoModel()).ask("find my screenshot of zzzz")
    assert "can't find" in r.text and "What I can do instead" in r.text


@pytest.mark.parametrize("text", ["delete all screenshots", "delete my screenshots", "remove all my screenshots",
                                  "burahin mo lahat ng screenshots"])
def test_chat_delete_all_never_creates_a_delete(ctx, scanned, text):
    _analyze(ctx, scanned)
    a = Agent(ctx, scanned, llm=NoModel())
    r = a.ask(text)
    assert r.pending_action is None
    assert "won't delete all your screenshots" in r.text and r.tables
    assert a.memory.offer is not None and a.memory.offer.kind == "screens_browse"
    assert not scanned.execute("SELECT COUNT(*) FROM marks").fetchone()[0]
    r = a.ask("yes")
    assert r.pending_action.kind == "screens_browse"                              # browse: you tick, nothing deleted


def test_chat_delete_before_analysis_offers_analyze(ctx, scanned):
    r = Agent(ctx, scanned, llm=NoModel()).ask("delete all screenshots")
    assert r.pending_action is None and "won't delete" in r.text and "analyze" in r.text


def test_chat_negated_and_named_file_routes(ctx, scanned):
    r = actions.route(ctx, scanned, "don't delete my screenshots", None)
    assert r is not None and r.pending is None and "won't touch" in r.text
    r = actions.route(ctx, scanned, f"delete {BLANK}", None)
    assert r is None or r.name != "screens_delete_feedback"


def test_chat_do_runs_the_cli_flow_after_y(sandbox, scanned):
    r = run(sandbox, "do", "analyze my screenshots", input="y\n")
    assert r.exit_code == 0, r.output
    assert "Screenshots by tag" in r.output and len(screens.listing(scanned)) == 5
    r = run(sandbox, "do", "analyze my screenshots", input="n\n")
    assert "Cancelled" in r.output
