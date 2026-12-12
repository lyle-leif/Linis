"""Weekly auto-clean: a fake Task Scheduler, fake files only (PRD S18/S24)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from linis.core import autoclean, db, temp_clean
from linis.core.inuse import InUse
from linis.devtools.sandbox import set_times

DAY = 86400


def nobody() -> InUse:
    return InUse(procs=[], rm=lambda paths: [])


def old(root: Path, rel: str, days: float, size: int = 100) -> Path:
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"x" * size)
    t = time.time() - days * DAY
    for x in (f, f.parent):
        set_times(x, created=t, modified=t)
    return f


class FakeSchtasks:
    def __init__(self, fail=False):
        self.calls, self.tasks, self.fail = [], set(), fail

    def __call__(self, argv):
        self.calls.append(argv)
        if self.fail:
            return 1, "ERROR: Access is denied."
        verb, name = argv[1], argv[argv.index("/TN") + 1]
        if verb == "/Create":
            self.tasks.add(name)
            return 0, "SUCCESS"
        if verb == "/Delete":
            if name not in self.tasks:
                return 1, "ERROR: The system cannot find the file specified."
            self.tasks.discard(name)
            return 0, "SUCCESS"
        return (0, "TaskName: " + name) if name in self.tasks else (1, "ERROR: cannot find")


def test_on_creates_one_weekly_task_off_removes_it(ctx, conn):
    fake = FakeSchtasks()
    r = autoclean.set_auto(ctx, conn, "weekly", runner=fake)
    assert r["enabled"] and fake.tasks == {autoclean.TASK}
    create = fake.calls[0]
    assert create[:2] == ["schtasks", "/Create"] and "WEEKLY" in create and "LIMITED" in create
    assert "--auto-clean" in create[create.index("/TR") + 1]
    assert "HIGHEST" not in create                            # never asks for admin
    assert temp_clean.settings(conn)["auto"] == "weekly"
    r = autoclean.set_auto(ctx, conn, "off", runner=fake)
    assert not r["enabled"] and fake.tasks == set()
    assert temp_clean.settings(conn)["auto"] == "off"
    autoclean.set_auto(ctx, conn, "off", runner=fake)         # already gone: fine


def test_scheduler_failure_keeps_the_setting(ctx, conn):
    with pytest.raises(RuntimeError):
        autoclean.set_auto(ctx, conn, "weekly", runner=FakeSchtasks(fail=True))
    assert temp_clean.settings(conn)["auto"] == "off"
    with pytest.raises(ValueError):
        autoclean.set_auto(ctx, conn, "daily", runner=FakeSchtasks())


def test_sandbox_never_touches_task_scheduler(ctx, conn, monkeypatch):
    monkeypatch.setattr(autoclean, "_run", lambda argv: pytest.fail("ran a real command"))
    assert autoclean.set_auto(ctx, conn, "weekly")["enabled"]
    assert autoclean.status(ctx)["enabled"]
    assert not autoclean.set_auto(ctx, conn, "off")["enabled"]


def test_run_uses_saved_settings_and_records_automatic_batch(ctx, conn):
    t = temp_clean.user_temp(ctx)
    old(t, "a40/f.bin", 40)
    old(t, "a10/f.bin", 10)
    old(t, "keep/f.bin", 40)
    temp_clean.set_setting(conn, "older_days", 30)
    temp_clean.add_never(conn, str(t / "keep"))
    temp_clean.set_setting(conn, "windows", True)
    wt = temp_clean.windows_temp(ctx)
    old(wt, "w/f.bin", 40)
    autoclean.set_auto(ctx, conn, "weekly")
    notes = []
    assert autoclean.run_auto(ctx, notify=notes.append, free_fn=lambda: 50 * 1024**3, inuse=nobody()) == 0
    assert not (t / "a40").exists()
    assert (t / "a10" / "f.bin").exists() and (t / "keep" / "f.bin").exists()
    assert (wt / "w" / "f.bin").exists()                      # never Windows\Temp
    b = conn.execute("SELECT label FROM batches ORDER BY id DESC").fetchone()
    assert b["label"] == "Old temporary files (automatic)"
    assert notes and notes[0].startswith("Weekly temp clean:")


def test_run_never_uses_everything_not_in_use(ctx, conn):
    t = temp_clean.user_temp(ctx)
    old(t, "fresh/f.bin", 2)
    temp_clean.set_setting(conn, "older_days", 0)
    temp_clean.set_setting(conn, "auto", "weekly")
    autoclean.run_auto(ctx, notify=lambda m: None, free_fn=lambda: 50 * 1024**3, inuse=nobody())
    assert (t / "fresh" / "f.bin").exists()


def test_run_skips_when_low_on_space_busy_or_off(ctx, conn):
    t = temp_clean.user_temp(ctx)
    old(t, "a/f.bin", 40)
    notes = []
    autoclean.run_auto(ctx, notify=notes.append, free_fn=lambda: 50 * 1024**3, inuse=nobody())   # off
    temp_clean.set_setting(conn, "auto", "weekly")
    autoclean.run_auto(ctx, notify=notes.append, free_fn=lambda: 1 * 1024**3, inuse=nobody())    # < 2 GB
    assert autoclean.acquire(ctx)
    try:
        autoclean.run_auto(ctx, notify=notes.append, free_fn=lambda: 50 * 1024**3, inuse=nobody())  # busy
    finally:
        autoclean.release(ctx)
    assert (t / "a" / "f.bin").exists() and notes == []
    autoclean.run_auto(ctx, notify=notes.append, free_fn=lambda: 50 * 1024**3, inuse=nobody())
    assert not (t / "a").exists() and notes


def test_gui_main_routes_auto_clean(monkeypatch, sandbox):
    from linis.gui import __main__ as gm

    seen = []
    monkeypatch.setattr(autoclean, "run_auto", lambda ctx: seen.append(ctx.home) or 0)
    assert gm.main(["--sandbox", str(sandbox), "--auto-clean"]) == 0
    assert seen == [sandbox]


def test_a_leftover_lock_file_does_not_block(ctx):
    ctx.data_dir.mkdir(parents=True, exist_ok=True)
    (ctx.data_dir / autoclean.LOCK).write_text("31384")        # left by a program that was closed
    assert autoclean.acquire(ctx)
    assert not autoclean.acquire(ctx)                           # held: one cleanup at a time
    autoclean.release(ctx)
    assert autoclean.acquire(ctx)
    autoclean.release(ctx)


def test_cut_off_cleanup_is_marked_interrupted(ctx):
    conn = db.open_db(ctx)
    bid = conn.execute("INSERT INTO batches(started_at, status, label) VALUES (1, 'running', ?)",
                       (temp_clean.LABEL,)).lastrowid
    conn.commit()
    status = lambda: conn.execute("SELECT status FROM batches WHERE id = ?", (bid,)).fetchone()[0]
    assert autoclean.acquire(ctx)
    assert autoclean.close_interrupted(ctx, conn) == 0 and status() == "running"   # still going
    autoclean.release(ctx)
    assert autoclean.close_interrupted(ctx, conn) == 1 and status() == "interrupted"


def test_checking_keeps_no_child_nodes_and_reports_progress(ctx, tmp_path):
    d = tmp_path / "big" / "sub"
    d.mkdir(parents=True)
    (d / "a.bin").write_bytes(b"12345")
    node = temp_clean._walk(str(tmp_path / "big"), cancel=None, tick=None, keep=False)
    assert node.children == [] and node.size == 5 and node.files == 1 and len(node.newest_files) == 1
