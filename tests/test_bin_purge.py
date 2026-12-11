"""recycle_paths (labelled leftover batches), purging ONLY Linis's own items from
the Recycle Bin, and ``linis bin``.

These use the REAL Recycle Bin, but only with throw-away files created in
pytest's temp folder. Anything a test recycles is either purged by the test
itself (its own fake files) or restored (conftest's safety net), so nothing is
left in the bin. The user's own bin items are never touched.
"""

from __future__ import annotations

import _winapi
import os
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from linis.cli import bin_cmd
from linis.core import audit, cleanup, db, recyclebin
from linis.core.config import is_within, make_context


@pytest.fixture
def ctx(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    return make_context(home)


@pytest.fixture
def conn(ctx):
    c = db.open_db(ctx)
    yield c
    c.close()


@pytest.fixture
def work(tmp_path) -> Path:
    d = tmp_path / "leftovers"
    d.mkdir()
    return d


def make_folder(root: Path, name: str, files: int = 3, size: int = 1000) -> Path:
    d = root / name
    (d / "sub").mkdir(parents=True)
    for i in range(files):
        (d / ("sub" if i % 2 else ".") / f"f{i}.dat").write_bytes(os.urandom(size))
    return d


def snapshot(p: Path) -> dict[str, bytes]:
    if p.is_file():
        return {"": p.read_bytes()}
    return {str(f.relative_to(p)): f.read_bytes() for f in p.rglob("*") if f.is_file()}


def tiny_bin(monkeypatch, max_bytes: int, nuke: bool = False) -> None:
    monkeypatch.setattr(recyclebin, "capacity",
                        lambda drive="C:": recyclebin.BinCapacity(max_bytes, 0, nuke, "test"))


def in_bin(path: Path) -> bool:
    return recyclebin.find_entry(path) is not None


def bin_items_under(tmp_path: Path) -> list:
    return [e for e in recyclebin.list_entries("C:") if is_within(e.original, tmp_path)]


# --------------------------------------------------------------------------- #
# recycle_paths + undo
# --------------------------------------------------------------------------- #
def test_recycle_folder_and_file_then_undo(ctx, conn, work):
    folder = make_folder(work, "CapCut")
    f = work / "capcut.log"
    f.write_bytes(b"log" * 100)
    before = {folder: snapshot(folder), f: snapshot(f)}

    res = cleanup.recycle_paths(ctx, conn, [(str(folder), 3000), (str(f), 300)], label="CapCut leftovers")
    assert {Path(p) for p, _ in res.moved} == {folder, f}
    assert not res.permanent and not res.skipped
    assert not folder.exists() and not f.exists()
    assert in_bin(folder) and in_bin(f)
    b = conn.execute("SELECT * FROM batches WHERE id = ?", (res.batch_id,)).fetchone()
    assert b["label"] == "CapCut leftovers" and b["status"] == "done" and b["file_count"] == 2

    u = cleanup.undo(ctx, conn)
    assert u.batch_id == res.batch_id and len(u.restored) == 2 and not u.failed
    assert snapshot(folder) == before[folder] and snapshot(f) == before[f]
    actions = {e["action"] for e in audit.read(ctx)}
    assert {"recycle_paths_start", "recycle", "recycle_paths_done", "restore"} <= actions


def test_label_column_added_to_old_database(tmp_path):
    import sqlite3

    p = tmp_path / "old.db"
    old = sqlite3.connect(p)
    old.executescript("""CREATE TABLE batches (id INTEGER PRIMARY KEY, started_at REAL NOT NULL, finished_at REAL,
                          status TEXT NOT NULL, file_count INTEGER DEFAULT 0, total_bytes INTEGER DEFAULT 0);
                         CREATE TABLE batch_items (id INTEGER PRIMARY KEY, batch_id INTEGER NOT NULL, path TEXT NOT NULL,
                          size INTEGER NOT NULL, deleted_at REAL, status TEXT NOT NULL, note TEXT);
                         INSERT INTO batches(started_at, status) VALUES (1, 'done');""")
    old.commit()
    old.close()
    c = db.connect(p)
    assert {r["name"] for r in c.execute("PRAGMA table_info(batches)")} >= {"label"}
    assert {r["name"] for r in c.execute("PRAGMA table_info(batch_items)")} >= {"purged_at"}
    assert c.execute("SELECT status, label FROM batches").fetchone()["label"] is None
    c.close()


# --------------------------------------------------------------------------- #
# Too big for the bin: never handed to send2trash
# --------------------------------------------------------------------------- #
@pytest.fixture
def spy(monkeypatch):
    calls: list[str] = []
    real = recyclebin.send2trash

    def fake(p):
        calls.append(os.path.normcase(str(p)))
        return real(p)

    monkeypatch.setattr(recyclebin, "send2trash", fake)
    return calls


def test_too_big_is_skipped_without_permission(ctx, conn, work, monkeypatch, spy):
    big = make_folder(work, "Big", files=4, size=10_000)
    small = work / "small.txt"
    small.write_bytes(b"x" * 100)
    tiny_bin(monkeypatch, max_bytes=5_000)
    res = cleanup.recycle_paths(ctx, conn, [(str(big), 40_000), (str(small), 100)], label="Big leftovers")
    assert big.exists() and len(snapshot(big)) == 4  # untouched
    assert [Path(p) for p, _ in res.skipped] == [big] and "too big" in res.skipped[0][1]
    assert [Path(p) for p, _ in res.moved] == [small]
    assert os.path.normcase(str(big)) not in spy and len(spy) == 1
    assert cleanup.history(conn)[0]["status"] == "partial"


def test_size_is_never_under_counted(ctx, conn, work, monkeypatch, spy):
    """A caller passing size 0 for a big folder must not get it past the check."""
    big = make_folder(work, "Big", files=4, size=10_000)
    tiny_bin(monkeypatch, max_bytes=5_000)
    res = cleanup.recycle_paths(ctx, conn, [(str(big), 0)], label="x")
    assert res.skipped and big.exists() and not spy


def test_too_big_deleted_permanently_when_allowed(ctx, conn, work, monkeypatch, spy):
    big = make_folder(work, "Big", files=4, size=10_000)
    tiny_bin(monkeypatch, max_bytes=5_000)
    res = cleanup.recycle_paths(ctx, conn, [(str(big), 40_000)], label="Big leftovers",
                                allow_permanent={str(big)})
    assert not big.exists()
    assert [Path(p) for p, _ in res.permanent] == [big] and res.permanent[0][1] >= 40_000
    assert not spy  # send2trash never called for it
    assert not in_bin(big)
    item = conn.execute("SELECT * FROM batch_items WHERE batch_id = ?", (res.batch_id,)).fetchone()
    assert item["status"] == "deleted_permanently" and item["purged_at"]
    assert audit.read(ctx, "delete_permanently")
    u = cleanup.undo(ctx, conn, res.batch_id)
    assert not u.restored and "permanently deleted" in u.failed[0][1] and "can't undo" in u.failed[0][1]


def test_nuke_on_delete_is_treated_as_too_big(ctx, conn, work, monkeypatch, spy):
    f = work / "a.txt"
    f.write_text("hi")
    tiny_bin(monkeypatch, max_bytes=10**12, nuke=True)
    res = cleanup.recycle_paths(ctx, conn, [(str(f), 2)], label="x")
    assert f.exists() and "turned off" in res.skipped[0][1] and not spy


def test_eviction_bytes(monkeypatch):
    monkeypatch.setattr(recyclebin, "capacity",
                        lambda drive="C:": recyclebin.BinCapacity(1000, 700, False, "test"))
    assert recyclebin.eviction_bytes("C:", 200) == 0      # fits the free 300
    assert recyclebin.eviction_bytes("C:", 500) == 200    # older items pushed out
    assert recyclebin.eviction_bytes("C:", 5000) == 0     # too big: not an eviction case


# --------------------------------------------------------------------------- #
# Links, locked, missing
# --------------------------------------------------------------------------- #
def test_junction_is_refused_and_target_untouched(ctx, conn, work, tmp_path, spy):
    target = make_folder(tmp_path, "precious")
    link = work / "LinkToPrecious"
    _winapi.CreateJunction(str(target), str(link))
    res = cleanup.recycle_paths(ctx, conn, [(str(link), 0)], label="x")
    assert res.skipped and "link" in res.skipped[0][1]
    assert link.exists() and len(snapshot(target)) == 3 and not spy
    os.rmdir(link)


def test_permanent_delete_never_follows_a_junction_inside(ctx, conn, work, tmp_path, monkeypatch):
    target = make_folder(tmp_path, "precious")
    big = make_folder(work, "Big", files=4, size=10_000)
    _winapi.CreateJunction(str(target), str(big / "sub" / "link"))
    tiny_bin(monkeypatch, max_bytes=5_000)
    res = cleanup.recycle_paths(ctx, conn, [(str(big), 0)], label="x", allow_permanent={str(big)})
    assert res.permanent and not big.exists()
    assert len(snapshot(target)) == 3  # the junction's target survived


def test_one_locked_and_one_missing_item_do_not_stop_the_others(ctx, conn, work, monkeypatch):
    a, locked, c = (work / "a.txt", work / "locked.txt", work / "c.txt")
    for p in (a, locked, c):
        p.write_text(p.name)
    real = recyclebin.recycle

    def fake(path):
        if Path(path).name == "locked.txt":
            raise PermissionError(13, "The process cannot access the file", str(path))
        return real(path)

    monkeypatch.setattr(recyclebin, "recycle", fake)
    res = cleanup.recycle_paths(ctx, conn, [(str(a), 5), (str(work / "missing.txt"), 1), (str(locked), 10),
                                            (str(c), 5)], label="x")
    assert {Path(p).name for p, _ in res.moved} == {"a.txt", "c.txt"}
    reasons = dict((Path(p).name, r) for p, r in res.skipped)
    assert "no longer exists" in reasons["missing.txt"]
    assert "locked or access denied" in reasons["locked.txt"]
    assert locked.exists()


def test_whole_appdata_or_home_is_refused(ctx, conn, spy):
    (ctx.appdata / "Local").mkdir(parents=True)
    res = cleanup.recycle_paths(ctx, conn, [(str(ctx.appdata / "Local"), 0), (str(ctx.home), 0)], label="x")
    assert len(res.skipped) == 2 and not res.moved and not spy
    assert ctx.home.exists()


# --------------------------------------------------------------------------- #
# purge_batch: only this batch's items, never anything else in the bin
# --------------------------------------------------------------------------- #
def test_purge_batch_removes_only_its_own_items(ctx, conn, work, tmp_path):
    folder = make_folder(work, "CapCut")
    f = work / "capcut.log"
    f.write_bytes(b"z" * 500)
    # An unrelated item recycled outside any Linis batch, with the SAME name as a batch item
    # recycled a moment later from the same path — must survive.
    other_dir = tmp_path / "user"
    other_dir.mkdir()
    unrelated = other_dir / "mine.txt"
    unrelated.write_text("the user's own file")
    unrelated_entry = recyclebin.recycle(unrelated)

    res = cleanup.recycle_paths(ctx, conn, [(str(folder), 0), (str(f), 0)], label="CapCut leftovers")
    assert len(res.moved) == 2
    # A file the user recycles LATER from the same path as a batch item: not part of the batch.
    time.sleep(8)  # outside the batch item's +-5 s matching window
    f.write_text("new file at the same path, recycled later by the user")
    later_entry = recyclebin.recycle(f)

    p = cleanup.purge_batch(ctx, conn, res.batch_id)
    assert {Path(x) for x, _ in p.purged} == {folder, f} and not p.failed and not p.missing
    assert p.bytes_freed >= 3000 + 500
    assert not in_bin(folder)
    assert os.path.lexists(unrelated_entry.data_path) and os.path.lexists(later_entry.data_path)
    assert conn.execute("SELECT status FROM batches WHERE id = ?", (res.batch_id,)).fetchone()[0] == "purged"
    assert {i["status"] for i in conn.execute("SELECT status FROM batch_items WHERE batch_id = ?",
                                               (res.batch_id,))} == {"purged"}
    logged = audit.read(ctx, "purge")
    assert {Path(e["path"]) for e in logged} == {folder, f} and all("size" in e for e in logged)

    # Leave the bin clean: restore the test's own unrelated items, then delete them.
    for e in (unrelated_entry, later_entry):
        os.remove(recyclebin.restore(e))
    assert not bin_items_under(tmp_path)


def test_purge_reports_item_already_gone(ctx, conn, work):
    a, b = work / "a.txt", work / "b.txt"
    a.write_text("a")
    b.write_text("b")
    res = cleanup.recycle_paths(ctx, conn, [(str(a), 1), (str(b), 1)], label="x")
    gone = recyclebin.find_entry(a)
    os.remove(gone.data_path)  # as if the user emptied this one item themselves
    os.remove(gone.info_path)
    p = cleanup.purge_batch(ctx, conn, res.batch_id)
    assert [Path(x) for x in p.missing] == [a]
    assert [Path(x) for x, _ in p.purged] == [b]


def test_purge_refuses_entries_outside_the_bin(tmp_path):
    fake_info = tmp_path / "$IABC.txt"
    fake_data = tmp_path / "$RABC.txt"
    fake_info.write_bytes(b"x")
    fake_data.write_text("not a bin item")
    e = recyclebin.RecycleEntry(fake_info, fake_data, tmp_path / "orig.txt", 1, time.time())
    [(_, ok, why)] = recyclebin.purge([e])
    assert not ok and "refused" in why and fake_data.exists()


def test_undo_after_purge_says_permanent(ctx, conn, work):
    a = work / "a.txt"
    a.write_text("a")
    res = cleanup.recycle_paths(ctx, conn, [(str(a), 1)], label="x")
    cleanup.purge_batch(ctx, conn, res.batch_id)
    u = cleanup.undo(ctx, conn)  # the purged batch is the "last" one: explained, not skipped
    assert u.batch_id == res.batch_id and not u.restored
    assert "emptied from the Recycle Bin by Linis on" in u.failed[0][1] and "can't undo" in u.failed[0][1]
    h = cleanup.history(conn)[0]
    assert h["status"] == "purged" and h["purged"] == 1


def test_kept_in_bin_finds_labelled_batches(ctx, conn, work):
    a, b = work / "a.txt", work / "b.txt"
    a.write_text("a" * 10)
    b.write_text("b" * 20)
    r1 = cleanup.recycle_paths(ctx, conn, [(str(a), 10)], label="CapCut leftovers")
    r2 = cleanup.recycle_paths(ctx, conn, [(str(b), 20)], label="Zoom leftovers")
    kept = cleanup.kept_in_bin(conn, "capcut")
    assert [k["id"] for k in kept] == [r1.batch_id] and kept[0]["items"] == 1
    assert {k["id"] for k in cleanup.kept_in_bin(conn)} == {r1.batch_id, r2.batch_id}
    cleanup.purge_batch(ctx, conn, r1.batch_id)
    assert [k["id"] for k in cleanup.kept_in_bin(conn)] == [r2.batch_id]
    cleanup.undo(ctx, conn, r2.batch_id)
    assert cleanup.kept_in_bin(conn) == []


# --------------------------------------------------------------------------- #
# CLI: linis bin / linis bin empty --linis-only
# --------------------------------------------------------------------------- #
runner = CliRunner()


@pytest.fixture
def cli(ctx, monkeypatch):
    monkeypatch.setattr(bin_cmd, "_ctx", lambda: ctx)
    return bin_cmd.bin_app


def test_cli_list_and_empty_requires_typed_delete(ctx, conn, work, cli):
    a = work / "a.txt"
    a.write_text("a" * 50)
    res = cleanup.recycle_paths(ctx, conn, [(str(a), 50)], label="CapCut leftovers")

    out = runner.invoke(cli, [])
    assert out.exit_code == 0 and "CapCut leftovers" in out.output

    out = runner.invoke(cli, ["empty", "--linis-only"], input="y\n")
    assert out.exit_code == 0 and "Kept in the Recycle Bin" in out.output
    assert in_bin(a)
    out = runner.invoke(cli, ["empty", "--linis-only"], input="\n")
    assert "Kept in the Recycle Bin" in out.output and in_bin(a)

    out = runner.invoke(cli, ["empty", "--linis-only", "--label", "zoom"], input="delete\n")
    assert "Nothing matching" in out.output and in_bin(a)

    out = runner.invoke(cli, ["empty", "--linis-only", "--batch", str(res.batch_id)], input="delete\n")
    assert out.exit_code == 0, out.output
    assert "permanently deleted" in out.output and not in_bin(a)
    assert "Nothing Linis put" in runner.invoke(cli, []).output


def test_cli_empty_without_linis_only_refuses(ctx, conn, work, cli):
    a = work / "a.txt"
    a.write_text("a")
    cleanup.recycle_paths(ctx, conn, [(str(a), 1)], label="x")
    out = runner.invoke(cli, ["empty"], input="delete\n")
    assert out.exit_code == 1
    assert "never empties the whole Recycle Bin" in out.output
    assert in_bin(a)
