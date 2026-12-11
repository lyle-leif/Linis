from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from linis.cli.checklist import ChecklistState, Item
from linis.core import audit, cleanup, evidence, scanner


@pytest.fixture
def scanned(ctx, conn):
    scanner.scan(ctx, conn)
    evidence.refresh(ctx, conn)
    return conn


def fid(conn, name: str, where: str | None = None) -> int:
    rows = conn.execute("SELECT id, path FROM files WHERE name = ?", (name,)).fetchall()
    if where:
        rows = [r for r in rows if where in r["path"]]
    assert len(rows) == 1, rows
    return rows[0]["id"]


# --------------------------------------------------------------------------- #
# mark / unmark
# --------------------------------------------------------------------------- #
def test_mark_and_unmark(ctx, scanned):
    i = fid(scanned, "DiscordSetup.exe")
    res = cleanup.mark(ctx, scanned, [i])
    assert res.marked == [i] and not res.refused
    m = cleanup.list_marks(scanned)[0]
    assert m["confidence"] == "high" and m["checked"] == 1
    assert cleanup.unmark(ctx, scanned, [i]) == 1
    assert cleanup.list_marks(scanned) == []


def test_secret_cannot_be_marked_even_by_hand(ctx, scanned):
    for name in (".env", "id_rsa"):
        res = cleanup.mark(ctx, scanned, [fid(scanned, name)])
        assert not res.marked
        assert any("secret" in r for r in next(iter(res.refused.values())))


def test_unknown_id_is_refused(ctx, scanned):
    res = cleanup.mark(ctx, scanned, [999999])
    assert 999999 in res.refused


def test_manual_mark_of_soft_warned_file_is_allowed_with_warning(ctx, scanned):
    for name, word in (("resume.pdf", "important"), ("thesis.docx", "Documents"), ("cache.tmp", "code folder")):
        i = fid(scanned, name)
        res = cleanup.mark(ctx, scanned, [i])
        assert res.marked == [i]
        assert any(word in w for w in res.warnings[i])


def test_file_inside_folder_that_became_a_repo_cannot_be_marked(ctx, scanned, sandbox):
    import subprocess

    i = fid(scanned, "util.py")
    subprocess.run(["git", "init", "-q"], cwd=sandbox / "Downloads" / "project", check=True)
    res = cleanup.mark(ctx, scanned, [i])
    assert i in res.refused and any("protected project" in r for r in res.refused[i])


# --------------------------------------------------------------------------- #
# Duplicate invariant
# --------------------------------------------------------------------------- #
def test_cannot_mark_every_copy_of_a_duplicate(ctx, scanned):
    ids = [r["id"] for r in scanned.execute("SELECT id FROM files WHERE name LIKE 'photo%' ORDER BY id")]
    assert len(ids) == 3
    res = cleanup.mark(ctx, scanned, ids)
    assert len(res.marked) == 2
    assert len(res.refused) == 1
    assert "last unmarked copy" in next(iter(res.refused.values()))[0]


def test_cannot_mark_last_copy_across_separate_calls(ctx, scanned):
    a = fid(scanned, "report.pdf", "Downloads")
    b = fid(scanned, "report.pdf", "Documents")
    assert cleanup.mark(ctx, scanned, [a]).marked == [a]
    res = cleanup.mark(ctx, scanned, [b])
    assert b in res.refused


def test_missing_other_copy_does_not_count(ctx, scanned, sandbox):
    a = fid(scanned, "report.pdf", "Downloads")
    (sandbox / "OneDrive" / "Documents" / "report.pdf").unlink()  # the other copy vanished
    res = cleanup.mark(ctx, scanned, [a])
    assert a in res.refused


# --------------------------------------------------------------------------- #
# keep
# --------------------------------------------------------------------------- #
def test_keep_removes_mark_and_suggestion_and_survives_rescan(ctx, scanned):
    i = fid(scanned, "ZetaToolSetup.exe")
    cleanup.mark(ctx, scanned, [i])
    assert cleanup.keep(ctx, scanned, [i]) == [i]
    assert cleanup.list_marks(scanned) == []
    scanner.scan(ctx, scanned)
    evidence.refresh(ctx, scanned)
    assert "ZetaToolSetup.exe" not in {Path(s["path"]).name for s in evidence.load(scanned, min_confidence="low")}


def test_kept_file_is_not_resuggested_after_moving(ctx, scanned, sandbox):
    i = fid(scanned, "ZetaToolSetup.exe")
    cleanup.keep(ctx, scanned, [i])
    src = sandbox / "Downloads" / "ZetaToolSetup.exe"
    dest_dir = sandbox / "Downloads" / "installers"
    dest_dir.mkdir()
    shutil.move(src, dest_dir / "ZetaToolSetup-renamed.exe")
    scanner.scan(ctx, scanned)
    evidence.refresh(ctx, scanned)
    names = {Path(s["path"]).name for s in evidence.load(scanned, min_confidence="low")}
    assert "ZetaToolSetup-renamed.exe" not in names  # matched by size + content hash


def test_keep_pattern(ctx, scanned):
    cleanup.mark(ctx, scanned, [fid(scanned, "DiscordSetup.exe")])
    cleanup.keep_pattern(ctx, scanned, "*.exe")
    assert cleanup.list_marks(scanned) == []
    names = {Path(s["path"]).name for s in evidence.load(scanned, min_confidence="low")}
    assert not any(n.endswith(".exe") for n in names)
    rule = cleanup.list_keeps(scanned)[0]
    assert cleanup.remove_keep(ctx, scanned, rule["id"])
    evidence.refresh(ctx, scanned)
    names = {Path(s["path"]).name for s in evidence.load(scanned, min_confidence="low")}
    assert "DiscordSetup.exe" in names


# --------------------------------------------------------------------------- #
# Quick Clean
# --------------------------------------------------------------------------- #
def test_quick_ticks_high_lists_medium_skips_personal(ctx, scanned):
    res = cleanup.quick(ctx, scanned)
    marks = {m["name"]: m for m in cleanup.list_marks(scanned)}
    ticked = {n for n, m in marks.items() if m["checked"]}
    assert {"DiscordSetup.exe", "python-3.14.3-amd64.exe", "VSCodeUserSetup-x64-1.95.0.exe",
            "big_movie.mp4.crdownload", "project.zip", "Thumbs.db"} == ticked
    assert marks["ZetaToolSetup.exe"]["checked"] == 0          # medium -> listed, unticked
    # Personal files never pre-selected (duplicate photos / pdf are images/documents)
    assert "photo.jpg" not in marks and "photo (1).jpg" not in marks and "report.pdf" not in marks
    assert res.skipped_personal >= 3


def test_quick_never_selects_protected_or_sensitive(ctx, scanned):
    cleanup.quick(ctx, scanned)
    names = {m["name"] for m in cleanup.list_marks(scanned)}
    for bad in (".env", "id_rsa", "resume.pdf", "thesis.docx", "fresh.crdownload", "partial.zip",
                "cache.tmp", "notes.txt", "old_lecture.mp4"):
        assert bad not in names


def test_quick_twice_does_not_duplicate(ctx, scanned):
    cleanup.quick(ctx, scanned)
    n = len(cleanup.list_marks(scanned))
    cleanup.quick(ctx, scanned)
    assert len(cleanup.list_marks(scanned)) == n


# --------------------------------------------------------------------------- #
# Review ticks + audit
# --------------------------------------------------------------------------- #
def test_untick_of_prechecked_item_is_audited(ctx, scanned):
    cleanup.quick(ctx, scanned)
    i = fid(scanned, "Thumbs.db")
    cleanup.set_checked(ctx, scanned, i, False)
    unticks = audit.read(ctx, "untick")
    assert len(unticks) == 1
    e = unticks[0]
    assert e["file_id"] == i and e["source"] == "quick" and e["confidence"] == "high" and e["reasons"]
    cleanup.set_checked(ctx, scanned, i, False)  # no change -> no new entry
    assert len(audit.read(ctx, "untick")) == 1
    assert audit.read(ctx, "mark") and audit.read(ctx, "quick")


def _drive_checklist(keys: str):
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    from linis.cli.checklist import run_checklist

    items = [Item(1, "a.exe", 10, True), Item(2, "b.zip", 20, True), Item(3, "c.tmp", 30, False)]
    with create_pipe_input() as inp:
        inp.send_text(keys)
        with create_app_session(input=inp, output=DummyOutput()):
            return run_checklist(items, "test")


def test_checklist_screen_keys():
    # down, space (untick b), down, space (tick c), enter
    state = _drive_checklist("\x1b[B \x1b[B \r")
    assert state is not None
    assert state.changes() == {2: False, 3: True}
    assert state.total == 40


def test_checklist_screen_cancel():
    assert _drive_checklist(" q") is None


def test_checklist_state():
    s = ChecklistState([Item(1, "a", 10, True), Item(2, "b", 20, False), Item(3, "c", 30, True)])
    assert s.total == 40
    s.move(1)
    s.toggle()
    assert s.total == 60
    s.move(-5)
    assert s.cursor == 0
    s.toggle_all()  # everything ticked -> untick all
    assert s.total == 0
    s.toggle()      # tick just the first
    s.toggle_all()  # not all ticked -> tick all
    assert s.total == 60 and len(s.ticked) == 3
    s.move(99)
    assert s.cursor == 2
    s.toggle()
    assert s.changes() == {2: True, 3: False}
