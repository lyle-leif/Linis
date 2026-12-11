"""Read-only scanner: walk the scan roots and index files into SQLite.

Read-only by design:

* Walking uses ``os.scandir`` — directory listings, no file is opened.
* The only file *reads* are for duplicate detection, and only for files that
  share a size with another file. Reading never changes the modified time.
  (Windows may update "last access" time on read; that's why Linis never uses
  last-access as the only reason to suggest anything.)
* Cloud-only OneDrive placeholders and secret-looking files are never opened.

Incremental: a file whose path, size and modified time are unchanged keeps its
stored hashes, so a rescan only reads new or changed files.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import safety
from .config import Context, canonical, is_foreign_sandbox, is_within

PARTIAL_BYTES = 64 * 1024
CHUNK = 1024 * 1024

# Regenerable dependency/build folders: never indexed, never walked into.
SKIP_DIRS = {"node_modules", "__pycache__", "venv", "site-packages", "bower_components"}

Progress = Callable[[str, int, str], None]  # (phase, count, detail)


@dataclass
class ScanResult:
    scan_id: int
    roots: list[Path]
    files_seen: int = 0
    files_new: int = 0
    files_changed: int = 0
    files_removed: int = 0
    files_read: int = 0
    repos_skipped: list[Path] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    seconds: float = 0.0


def _blake(data_iter) -> str:
    h = hashlib.blake2b(digest_size=20)
    for chunk in data_iter:
        h.update(chunk)
    return h.hexdigest()


def _read_chunks(path: str, limit: int | None = None):
    """The ONLY place the scanner opens files (tests patch this)."""
    with open(path, "rb") as f:
        remaining = limit
        while True:
            n = CHUNK if remaining is None else min(CHUNK, remaining)
            if n <= 0:
                break
            chunk = f.read(n)
            if not chunk:
                break
            if remaining is not None:
                remaining -= len(chunk)
            yield chunk


def partial_hash(path: str) -> str:
    return _blake(_read_chunks(path, PARTIAL_BYTES))


def full_hash(path: str) -> str:
    return _blake(_read_chunks(path))


# --------------------------------------------------------------------------- #
# Walk
# --------------------------------------------------------------------------- #
def _walk(root: Path, ctx: Context, result: ScanResult, progress: Progress | None):
    """Yield (path, stat) for every indexable file below ``root``."""
    blocked_dirs = [canonical(d) for d in safety.system_dirs(ctx)]
    stack = [str(root)]
    while stack:
        current = stack.pop()
        try:
            it = os.scandir(current)
        except OSError as e:
            result.errors.append(f"{current}: {e.strerror}")
            continue
        with it:
            for entry in it:
                name = entry.name
                try:
                    if entry.is_symlink() or entry.is_junction():
                        continue  # never follow links
                    if entry.is_dir(follow_symlinks=False):
                        if name.startswith(".") or name.lower() in SKIP_DIRS:
                            continue
                        p = Path(entry.path)
                        if any(is_within(p, d) for d in blocked_dirs) or is_foreign_sandbox(p, ctx.home):
                            continue
                        if safety.has_git(p):
                            result.repos_skipped.append(p)  # protected: not indexed
                            continue
                        stack.append(entry.path)
                    elif entry.is_file(follow_symlinks=False):
                        st = entry.stat(follow_symlinks=False)
                        yield entry.path, st
                except OSError as e:
                    result.errors.append(f"{entry.path}: {e.strerror}")


# --------------------------------------------------------------------------- #
# Scan
# --------------------------------------------------------------------------- #
def scan(
    ctx: Context,
    conn: sqlite3.Connection,
    roots: list[Path] | None = None,
    progress: Progress | None = None,
) -> ScanResult:
    t0 = time.time()
    all_roots = safety.scan_roots(ctx, conn)
    if roots:
        roots = [canonical(r) for r in roots]
        for r in roots:
            if not any(is_within(r, a) for a in all_roots):
                raise ValueError(f"{r} is not inside a configured scan folder")
    else:
        roots = all_roots

    cur = conn.execute(
        "INSERT INTO scans(started_at, roots, status) VALUES (?, ?, 'running')",
        (t0, json.dumps([str(r) for r in roots])),
    )
    scan_id = cur.lastrowid
    result = ScanResult(scan_id=scan_id, roots=roots)

    existing: dict[str, sqlite3.Row] = {}
    for row in conn.execute("SELECT id, path, size, mtime_ns FROM files"):
        existing[os.path.normcase(row["path"])] = row

    onedrive = ctx.onedrive_root
    batch: list[tuple] = []

    def flush() -> None:
        conn.executemany(
            """
            INSERT INTO files(path, root, name, ext, size, mtime_ns, ctime_ns, atime_ns, attrs,
                              cloud_only, onedrive, partial_hash, full_hash, label, last_scan_id)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL,?)
            ON CONFLICT(path) DO UPDATE SET
                root = excluded.root, name = excluded.name, ext = excluded.ext,
                ctime_ns = excluded.ctime_ns, atime_ns = excluded.atime_ns, attrs = excluded.attrs,
                cloud_only = excluded.cloud_only, onedrive = excluded.onedrive,
                last_scan_id = excluded.last_scan_id,
                -- changed content -> forget hashes and label
                partial_hash = CASE WHEN files.size = excluded.size AND files.mtime_ns = excluded.mtime_ns
                                    THEN files.partial_hash END,
                full_hash    = CASE WHEN files.size = excluded.size AND files.mtime_ns = excluded.mtime_ns
                                    THEN files.full_hash END,
                label        = CASE WHEN files.size = excluded.size AND files.mtime_ns = excluded.mtime_ns
                                    THEN files.label END,
                size = excluded.size, mtime_ns = excluded.mtime_ns
            """,
            batch,
        )
        batch.clear()

    for root in roots:
        owner = next(a for a in all_roots if is_within(root, a))  # the configured root
        for path, st in _walk(root, ctx, result, progress):
            result.files_seen += 1
            prev = existing.get(os.path.normcase(path))
            if prev is None:
                result.files_new += 1
            elif prev["size"] != st.st_size or prev["mtime_ns"] != st.st_mtime_ns:
                result.files_changed += 1
            attrs = getattr(st, "st_file_attributes", 0)
            name = os.path.basename(path)
            batch.append((
                path, str(owner), name, os.path.splitext(name)[1].lower(), st.st_size,
                st.st_mtime_ns, getattr(st, "st_birthtime_ns", st.st_ctime_ns), st.st_atime_ns,
                attrs, int(safety.is_cloud_only(attrs)),
                int(onedrive is not None and is_within(Path(path), onedrive)),
                scan_id,
            ))
            if len(batch) >= 2000:
                flush()
                if progress:
                    progress("walk", result.files_seen, path)
    flush()

    # Forget files that disappeared from the scanned folders, and roots no longer configured.
    stale = [
        (row["id"],)
        for row in conn.execute("SELECT id, path FROM files WHERE last_scan_id IS NOT ? ", (scan_id,))
        if any(is_within(Path(row["path"]), r) for r in roots)
    ]
    conn.executemany("DELETE FROM files WHERE id = ?", stale)
    removed = len(stale)
    configured = [str(r) for r in all_roots]
    removed += conn.execute(
        f"DELETE FROM files WHERE root NOT IN ({','.join('?' * len(configured))})", configured
    ).rowcount
    result.files_removed = removed
    conn.commit()

    hash_duplicates(conn, result, progress)

    result.seconds = time.time() - t0
    conn.execute(
        "UPDATE scans SET finished_at = ?, files_seen = ?, files_read = ?, status = 'done' WHERE id = ?",
        (time.time(), result.files_seen, result.files_read, scan_id),
    )
    conn.commit()
    return result


def hash_duplicates(conn: sqlite3.Connection, result: ScanResult, progress: Progress | None = None) -> None:
    """Size -> first 64 KB -> full hash, only where files could be duplicates."""
    rows = conn.execute(
        """
        SELECT id, path, name, size, partial_hash, full_hash FROM files
        WHERE cloud_only = 0 AND size > 0
          AND size IN (SELECT size FROM files WHERE cloud_only = 0 AND size > 0
                       GROUP BY size HAVING COUNT(*) > 1)
        """
    ).fetchall()
    by_size: dict[int, list[sqlite3.Row]] = defaultdict(list)
    for r in rows:
        if safety.is_secret_name(r["name"]):
            continue  # never read secrets
        by_size[r["size"]].append(r)

    partial: dict[int, str] = {}
    for size, group in by_size.items():
        if len(group) < 2:
            continue
        for r in group:
            if r["partial_hash"]:
                partial[r["id"]] = r["partial_hash"]
                continue
            try:
                partial[r["id"]] = partial_hash(r["path"])
                result.files_read += 1
            except OSError as e:
                result.errors.append(f"{r['path']}: {e.strerror}")
            if progress:
                progress("hash", result.files_read, r["path"])
    conn.executemany(
        "UPDATE files SET partial_hash = ? WHERE id = ?", [(h, i) for i, h in partial.items()]
    )

    full: dict[int, str] = {}
    for size, group in by_size.items():
        buckets: dict[str, list[sqlite3.Row]] = defaultdict(list)
        for r in group:
            if r["id"] in partial:
                buckets[partial[r["id"]]].append(r)
        for ph, same in buckets.items():
            if len(same) < 2:
                continue
            for r in same:
                if r["full_hash"]:
                    continue
                if size <= PARTIAL_BYTES:
                    full[r["id"]] = ph  # the partial hash already covered the whole file
                    continue
                try:
                    full[r["id"]] = full_hash(r["path"])
                    result.files_read += 1
                except OSError as e:
                    result.errors.append(f"{r['path']}: {e.strerror}")
                if progress:
                    progress("hash", result.files_read, r["path"])
    conn.executemany("UPDATE files SET full_hash = ? WHERE id = ?", [(h, i) for i, h in full.items()])
    conn.commit()
