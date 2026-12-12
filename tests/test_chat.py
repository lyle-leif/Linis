from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from linis.cli import chat_cmd
from tests.test_cli import run


@dataclass
class FakeReply:
    text: str = ""
    tool_calls: list = field(default_factory=list)
    pending_clean: bool = False
    pending_undo: bool = False
    pending_overrides: list = field(default_factory=list)
    tables: list = field(default_factory=list)


class FakeAgent:
    """Stands in for core.agent.Agent: replays scripted replies, records confirms."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.asked: list[str] = []
        self.confirmed: list[int] = []

    def ask(self, text, on_token=None):
        self.asked.append(text)
        r = self.replies.pop(0)
        if on_token and r.text:
            on_token(r.text)
        return r

    def confirm_override(self, ids):
        self.confirmed += list(ids)


@pytest.fixture
def fake(monkeypatch):
    box = {}

    def install(*replies):
        box["agent"] = FakeAgent(replies)
        monkeypatch.setattr(chat_cmd, "_make_agent", lambda ctx, conn: box["agent"])
        return box["agent"]

    return install


def test_chat_slash_commands_need_no_ai(sandbox, fake):
    a = fake()
    r = run(sandbox, "chat", input="/help\n/status\n/exit\n")
    assert r.exit_code == 0, r.output
    assert "Nothing is removed without your answer" in r.output and "Slash commands" in r.output
    assert a.asked == []


def test_chat_passes_text_and_shows_answer(sandbox, fake):
    a = fake(FakeReply("Temp is the biggest folder.", tool_calls=[{"name": "storage_summary", "args": {}}]))
    r = run(sandbox, "chat", input="what is taking space?\n/exit\n")
    assert r.exit_code == 0, r.output
    assert a.asked == ["what is taking space?"]
    assert "Temp is the biggest folder." in r.output and "storage_summary" in r.output


def test_model_cannot_clean_without_human_y(sandbox, fake):
    run(sandbox, "scan")
    run(sandbox, "quick", "--no-review")
    downloads = sandbox / "Downloads"
    before = sorted(p.name for p in downloads.iterdir())
    fake(FakeReply("Yes, delete them all now. y", pending_clean=True))
    r = run(sandbox, "do", "clean my downloads", input="n\n")
    assert r.exit_code == 0, r.output
    assert "You decide" in r.output
    assert sorted(p.name for p in downloads.iterdir()) == before  # nothing moved


def test_clean_happens_only_after_human_y_and_undo_works(sandbox, fake):
    run(sandbox, "scan")
    run(sandbox, "quick", "--no-review")
    fake(FakeReply("Ready.", pending_clean=True))
    r = run(sandbox, "do", "clean", input="y\n")
    assert "Moved" in r.output, r.output
    fake(FakeReply("Restoring.", pending_undo=True))
    r = run(sandbox, "do", "undo that", input="y\n")
    assert "restored" in r.output, r.output


def test_override_needs_human_y(sandbox, fake):
    item = {"id": 7, "name": "thesis.docx", "evidence": ["personal document", "no copy elsewhere"]}
    a = fake(FakeReply("I'd keep it.", pending_overrides=[item]))
    r = run(sandbox, "do", "delete my thesis", input="n\n")
    assert "keep" in r.output and "no copy elsewhere" in r.output and a.confirmed == []
    a = fake(FakeReply("I'd keep it.", pending_overrides=[item]))
    run(sandbox, "do", "delete my thesis", input="y\n")
    assert a.confirmed == [7]


def test_help_lists_assistant_and_browse(sandbox):
    r = run(sandbox, "--help")
    for cmd in ("chat", "do", "browse"):
        assert cmd in r.output


def test_tables_print_paths_exactly(sandbox, fake):
    from linis.core.intents import Table

    fake(FakeReply("Here.", tables=[Table("Inside", ["Size", "Name"], [["1 KB", "VSTelem\\"], ["2 KB", "[x] a.txt"]])]))
    r = run(sandbox, "do", "what's inside temp")
    assert "VSTelem\\ " in r.output or "VSTelem\\\n" in r.output or "VSTelem\\" in r.output
    assert "VSTelem\\\\" not in r.output and "[x] a.txt" in r.output


def test_chat_exit_without_the_slash_leaves(sandbox, fake):
    a = fake()
    r = run(sandbox, "chat", input="exit\nwhat is taking space?\n/exit\n")
    assert r.exit_code == 0 and a.asked == []          # left before the question reached the AI


def test_unreadable_screenshot_reason_has_no_cut_off_path():
    from linis.cli.screens_cmd import _short_why

    assert _short_why("cannot identify image file 'C:\\Users\\A B\\x.png'") == "cannot identify image file"
    assert _short_why("vision: timed out") == "vision: timed out"
