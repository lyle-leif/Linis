"""Clean -> Undo, and every reason a file must be taken out of a batch.

These use the real Recycle Bin with the sandbox's fake files; every test that
recycles also restores (or the files are throw-away temp files anyway).
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from linis.core import audit, cleanup, evidence, recyclebin, scanner


@pytest.fixture
def scanned(ctx, conn):
    scanner.scan(ctx, conn)
    evidence.refresh(ctx, conn)
    return conn


def fid(conn, name: str, where: str | None = None) -> int:
    rows = conn.execute("SELECT id, path FROM files WHERE name = ?", (name,)).fetchall()
    if where:
        rows = [r for r in rows if where in r["path"]]
    assert len(rows) == 1
    return rows[0]["id"]


def names(items) -> set[str]:
    return {Path(i.path).name for i in items}


# --------------------------------------------------------------------------- #
# Round trip
# --------------------------------------------------------------------------- #
def test_clean_then_undo_restores_identical_bytes(ctx, scanned, sandbox):
    cleanup.quick(ctx, scanned)
    plan = cleanup.plan_clean(ctx, scanned)
    assert names(plan.items) == {"DiscordSetup.exe", "big_movie.mp4.crdownload", "project.zip", "Thumbs.db"}
    originals = {i.path: Path(i.path).read_bytes() for i in plan.items}

    res = cleanup.execute_clean(ctx, scanned, plan)
    assert len(res.recycled) == 4 and res.error is None
    for p in originals:
        assert not Path(p).exists()
    left = cleanup.list_marks(scanned)  # ticked marks are consumed; unticked ones stay listed
    assert [m["name"] for m in left] == ["ZetaToolSetup.exe"] and left[0]["checked"] == 0

    u = cleanup.undo(ctx, scanned)
    assert u.batch_id == res.batch_id
    assert len(u.restored) == 4 and not u.failed
    for p, data in originals.items():
        assert Path(p).read_bytes() == data
    hist = cleanup.history(scanned)
    assert hist[0]["status"] == "undone"
    assert {e["action"] for e in audit.read(ctx)} >= {"clean_start", "recycle", "clean_done", "restore"}


def test_clean_batch_is_listed_on_the_recycle_bin_page(ctx, scanned, sandbox):
    """A clean is labelled, so the Recycle Bin page (kept_in_bin) shows it and can delete it for good."""
    cleanup.quick(ctx, scanned)
    plan = cleanup.plan_clean(ctx, scanned)
    res = cleanup.execute_clean(ctx, scanned, plan)
    kept = cleanup.kept_in_bin(scanned)
    assert [(b["id"], b["label"], b["items"]) for b in kept] == [(res.batch_id, "Clean: 4 files", 4)]
    cleanup.undo(ctx, scanned)                      # undone batches leave the list
    assert cleanup.kept_in_bin(scanned) == []


def test_dry_run_plan_changes_nothing(ctx, scanned, sandbox):
    cleanup.quick(ctx, scanned)
    before = {p: p.stat().st_mtime_ns for p in (sandbox / "Downloads").iterdir() if p.is_file()}
    cleanup.plan_clean(ctx, scanned)
    after = {p: p.stat().st_mtime_ns for p in (sandbox / "Downloads").iterdir() if p.is_file()}
    assert before == after


def test_undo_with_name_taken_restores_beside_it(ctx, scanned, sandbox):
    i = fid(scanned, "Thumbs.db")
    cleanup.mark(ctx, scanned, [i])
    cleanup.execute_clean(ctx, scanned, cleanup.plan_clean(ctx, scanned))
    (sandbox / "Downloads" / "Thumbs.db").write_bytes(b"new one")
    u = cleanup.undo(ctx, scanned)
    assert len(u.restored) == 1
    orig, dest = u.restored[0]
    assert Path(dest).name == "Thumbs (restored).db"
    assert (sandbox / "Downloads" / "Thumbs.db").read_bytes() == b"new one"


def test_undo_after_bin_emptied_reports_failure(ctx, scanned):
    i = fid(scanned, "Thumbs.db")
    cleanup.mark(ctx, scanned, [i])
    res = cleanup.execute_clean(ctx, scanned, cleanup.plan_clean(ctx, scanned))
    entry = recyclebin.find_entry(res.recycled[0].path)
    os.remove(entry.data_path)
    os.remove(entry.info_path)
    u = cleanup.undo(ctx, scanned)
    assert not u.restored and len(u.failed) == 1
    assert cleanup.history(scanned)[0]["status"] == "partly_undone"


# --------------------------------------------------------------------------- #
# Re-checks at clean time
# --------------------------------------------------------------------------- #
def test_file_changed_after_scan_is_dropped(ctx, scanned, sandbox):
    i = fid(scanned, "ZetaToolSetup.exe")
    cleanup.mark(ctx, scanned, [i])
    with open(sandbox / "Downloads" / "ZetaToolSetup.exe", "ab") as f:
        f.write(b"more")
    plan = cleanup.plan_clean(ctx, scanned)
    assert not plan.items
    assert "changed since the last scan" in plan.dropped[0].reason


def test_file_in_new_repo_is_dropped_at_clean_time(ctx, scanned, sandbox):
    i = fid(scanned, "project.zip")
    cleanup.mark(ctx, scanned, [i])
    subprocess.run(["git", "init", "-q"], cwd=sandbox / "Downloads", check=True)
    plan = cleanup.plan_clean(ctx, scanned)
    assert not plan.items and "protected project" in plan.dropped[0].reason


def test_duplicate_dropped_if_keeper_deleted(ctx, scanned, sandbox):
    i = fid(scanned, "report.pdf", "Downloads")
    cleanup.mark(ctx, scanned, [i])
    (sandbox / "OneDrive" / "Documents" / "report.pdf").unlink()
    plan = cleanup.plan_clean(ctx, scanned)
    assert not plan.items
    assert "one copy must stay" in plan.dropped[0].reason or "no longer exists" in plan.dropped[0].reason


def test_duplicate_dropped_if_keeper_no_longer_identical(ctx, scanned, sandbox):
    i = fid(scanned, "photo (1).jpg")
    cleanup.mark(ctx, scanned, [i])
    keeper = sandbox / "OneDrive" / "Pictures" / "photo.jpg"
    data = bytearray(keeper.read_bytes())
    data[100] ^= 0xFF
    keeper.write_bytes(bytes(data))
    plan = cleanup.plan_clean(ctx, scanned)
    assert not plan.items and "identical" in plan.dropped[0].reason


def test_last_copy_never_deleted_even_if_marks_forced(ctx, scanned):
    """Even if both copies end up ticked (e.g. DB edited by hand), clean keeps one."""
    a = fid(scanned, "report.pdf", "Downloads")
    b = fid(scanned, "report.pdf", "Documents")
    import time

    for x in (a, b):
        scanned.execute("INSERT INTO marks(file_id, source, checked, created_at) VALUES (?, 'manual', 1, ?)", (x, time.time()))
    scanned.commit()
    plan = cleanup.plan_clean(ctx, scanned)
    survivors = [p for p in (a, b) if p not in {i.file_id for i in plan.items}]
    assert len(survivors) >= 1


def test_secret_forced_into_marks_is_dropped(ctx, scanned):
    import time

    e = fid(scanned, ".env")
    scanned.execute("INSERT INTO marks(file_id, source, checked, created_at) VALUES (?, 'manual', 1, ?)", (e, time.time()))
    scanned.commit()
    plan = cleanup.plan_clean(ctx, scanned)
    assert ".env" not in names(plan.items)
    assert any("secret" in (d.reason or "") for d in plan.dropped)


# --------------------------------------------------------------------------- #
# Recycle Bin capacity (S3)
# --------------------------------------------------------------------------- #
def test_files_too_big_for_bin_are_dropped(ctx, scanned, monkeypatch):
    cleanup.quick(ctx, scanned)
    monkeypatch.setattr(recyclebin, "capacity",
                        lambda drive="C:": recyclebin.BinCapacity(max_bytes=25_000, used_bytes=0,
                                                                  nuke_on_delete=False, source="test"))
    plan = cleanup.plan_clean(ctx, scanned)
    assert plan.total <= 25_000
    assert any("doesn't fit" in (d.reason or "") for d in plan.dropped)
    assert "big_movie.mp4.crdownload" in names(plan.dropped)  # 29 KB never fits


def test_bin_turned_off_drops_everything(ctx, scanned, monkeypatch):
    cleanup.quick(ctx, scanned)
    monkeypatch.setattr(recyclebin, "capacity",
                        lambda drive="C:": recyclebin.BinCapacity(10**12, 0, True, "test"))
    plan = cleanup.plan_clean(ctx, scanned)
    assert not plan.items and all("turned off" in d.reason for d in plan.dropped)


def test_recycle_error_stops_the_batch(ctx, scanned, monkeypatch):
    cleanup.quick(ctx, scanned)
    plan = cleanup.plan_clean(ctx, scanned)
    calls = []

    def boom(path):
        calls.append(path)
        raise recyclebin.RecycleError("not found in the Recycle Bin")

    monkeypatch.setattr(recyclebin, "recycle", boom)
    res = cleanup.execute_clean(ctx, scanned, plan)
    assert res.error and not res.recycled
    assert len(calls) == 1  # stopped after the first failure
    assert all(Path(i.path).exists() for i in plan.items)


def test_big_batch_flag(ctx, scanned):
    from linis.core import db

    db.set_setting(scanned, "big_batch_files", 3)
    cleanup.quick(ctx, scanned)
    assert cleanup.plan_clean(ctx, scanned).big_batch


# --------------------------------------------------------------------------- #
# Move
# --------------------------------------------------------------------------- #
def test_move_and_protected_destinations(ctx, scanned, sandbox):
    from linis.core.safety import ProtectedPathError

    i = fid(scanned, "ZetaToolSetup.exe")
    with pytest.raises(ProtectedPathError):
        cleanup.move(ctx, scanned, i, sandbox / "OneDrive" / "Desktop" / "hello-repo")
    keep_dir = sandbox / "Downloads" / "keep"
    keep_dir.mkdir()
    target = cleanup.move(ctx, scanned, i, keep_dir)
    assert target.exists() and not (sandbox / "Downloads" / "ZetaToolSetup.exe").exists()
    with pytest.raises(ProtectedPathError):
        cleanup.move(ctx, scanned, fid(scanned, ".env"), keep_dir)
    assert audit.read(ctx, "move")
