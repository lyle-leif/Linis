from __future__ import annotations

import os
from pathlib import Path

import pytest

from linis.core import scanner


def paths(conn) -> set[str]:
    return {Path(r["path"]).as_posix().lower() for r in conn.execute("SELECT path FROM files")}


def rel(sandbox: Path, p: str) -> str:
    return (sandbox / p).as_posix().lower()


def test_scan_indexes_roots_and_skips_protected_places(ctx, conn, sandbox):
    res = scanner.scan(ctx, conn)
    got = paths(conn)
    assert rel(sandbox, "Downloads/DiscordSetup.exe") in got
    assert rel(sandbox, "OneDrive/Pictures/Screenshots/Screenshot 2026-01-01 101010.png") in got
    assert rel(sandbox, "OneDrive/Desktop/py-notes/cache.tmp") in got   # code folder: indexed, warned later
    # Never indexed:
    base = sandbox.as_posix().lower()
    got_rel = {p[len(base):] for p in got}
    assert not any("/hello-repo/" in p for p in got_rel)          # repos
    assert not any("/hello-repo-wt/" in p for p in got_rel)       # worktree (.git file)
    assert not any(p.startswith("/appdata/") for p in got_rel)
    assert not any("/.ssh/" in p or "/.linis/" in p for p in got_rel)
    assert not any(p.startswith("/remotes/") for p in got_rel)    # outside roots
    assert any(p.name == "hello-repo" for p in res.repos_skipped)
    assert any(p.name == "hello-repo-wt" for p in res.repos_skipped)


def test_scan_flags_onedrive(ctx, conn, sandbox):
    scanner.scan(ctx, conn)
    row = conn.execute("SELECT onedrive FROM files WHERE name = 'notes.txt'").fetchone()
    assert row["onedrive"] == 1
    row = conn.execute("SELECT onedrive FROM files WHERE name = 'DiscordSetup.exe'").fetchone()
    assert row["onedrive"] == 0


def test_duplicates_get_full_hashes(ctx, conn):
    scanner.scan(ctx, conn)
    rows = conn.execute("SELECT name, full_hash FROM files WHERE name LIKE 'photo%'").fetchall()
    assert len(rows) == 3
    assert len({r["full_hash"] for r in rows}) == 1 and rows[0]["full_hash"]
    reports = conn.execute("SELECT full_hash FROM files WHERE name = 'report.pdf'").fetchall()
    assert len(reports) == 2 and reports[0]["full_hash"] == reports[1]["full_hash"]
    # A unique-size file is never read.
    assert conn.execute("SELECT partial_hash FROM files WHERE name='thesis.docx'").fetchone()[0] is None


def test_scan_does_not_change_mtimes(ctx, conn, sandbox):
    before = {
        p: os.stat(p).st_mtime_ns
        for p in sandbox.rglob("*")
        if p.is_file() and ".git" not in p.parts and ".linis" not in p.parts  # Linis' own DB changes, of course
    }
    scanner.scan(ctx, conn)
    after = {p: os.stat(p).st_mtime_ns for p in before}
    assert before == after


def test_rescan_is_incremental(ctx, conn, sandbox, monkeypatch):
    first = scanner.scan(ctx, conn)
    assert first.files_read > 0

    opened: list[str] = []
    real = scanner._read_chunks
    monkeypatch.setattr(scanner, "_read_chunks", lambda p, limit=None: (opened.append(p), real(p, limit))[1])

    second = scanner.scan(ctx, conn)
    assert second.files_new == 0 and second.files_changed == 0
    assert opened == []  # nothing re-read

    # Change one duplicate -> only it gets re-read, and its hash changes.
    f = sandbox / "Downloads" / "photo (1).jpg"
    old = conn.execute("SELECT full_hash FROM files WHERE path = ?", (str(f),)).fetchone()[0]
    data = bytearray(f.read_bytes())
    data[-1] ^= 0xFF
    f.write_bytes(bytes(data))
    third = scanner.scan(ctx, conn)
    assert third.files_changed == 1
    assert {Path(p).name for p in opened} == {"photo (1).jpg"}
    new = conn.execute("SELECT partial_hash, full_hash FROM files WHERE path = ?", (str(f),)).fetchone()
    assert new["partial_hash"] and new["full_hash"] != old


def test_deleted_files_are_forgotten(ctx, conn, sandbox):
    scanner.scan(ctx, conn)
    (sandbox / "Downloads" / "Thumbs.db").unlink()
    res = scanner.scan(ctx, conn)
    assert res.files_removed == 1
    assert not conn.execute("SELECT 1 FROM files WHERE name = 'Thumbs.db'").fetchone()


def test_partial_scan_keeps_other_folders(ctx, conn, sandbox):
    scanner.scan(ctx, conn)
    total = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
    scanner.scan(ctx, conn, roots=[sandbox / "Downloads" / "project"])
    assert conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == total
    row = conn.execute("SELECT root FROM files WHERE name = 'util.py'").fetchone()
    assert Path(row["root"]) == sandbox / "Downloads"


def test_scan_outside_roots_is_refused(ctx, conn, sandbox):
    with pytest.raises(ValueError):
        scanner.scan(ctx, conn, roots=[sandbox / "remotes"])


def test_cloud_only_and_secrets_are_never_opened(ctx, conn, sandbox, monkeypatch):
    # Make the Documents copy of report.pdf look cloud-only, and give .env a twin of equal size.
    env = sandbox / "Downloads" / ".env"
    (sandbox / "Downloads" / "env-copy.txt").write_bytes(env.read_bytes())
    target = sandbox / "OneDrive" / "Documents" / "report.pdf"

    real_walk = scanner._walk

    class FakeStat:
        def __init__(self, st):
            self._st = st

        def __getattr__(self, k):
            if k == "st_file_attributes":
                return self._st.st_file_attributes | 0x400000
            return getattr(self._st, k)

    def walk(root, ctx_, result, progress):
        for p, st in real_walk(root, ctx_, result, progress):
            yield p, (FakeStat(st) if Path(p) == target else st)

    opened: list[str] = []
    real_read = scanner._read_chunks
    monkeypatch.setattr(scanner, "_walk", walk)
    monkeypatch.setattr(scanner, "_read_chunks", lambda p, limit=None: (opened.append(p), real_read(p, limit))[1])

    scanner.scan(ctx, conn)
    names = {Path(p).name for p in opened}
    assert ".env" not in names
    assert str(target) not in opened
    row = conn.execute("SELECT cloud_only, partial_hash FROM files WHERE path = ?", (str(target),)).fetchone()
    assert row["cloud_only"] == 1 and row["partial_hash"] is None
