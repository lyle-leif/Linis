"""Marks, keeps, Quick Clean — and (milestone 8) clean, undo, move.

This is the only module (with recyclebin.py) that changes anything, and every
change goes through ``safety`` first.

Marking rules:
* A hard-blocked file can't be marked at all.
* Soft warnings (Documents, recent, important name, code folder) are allowed
  for *manual* marks, and returned so the CLI can show them.
* Duplicate invariant: you can never mark every copy of a file. At least one
  copy must stay unmarked.
"""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import audit, classifier, db, safety, scanner
from .config import Context

# Labels Quick Clean never pre-selects (personal files).
PERSONAL = classifier.PERSONAL


@dataclass
class MarkResult:
    marked: list[int] = field(default_factory=list)
    refused: dict[int, list[str]] = field(default_factory=dict)
    warnings: dict[int, list[str]] = field(default_factory=dict)


def _file(conn: sqlite3.Connection, file_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()


def _check(ctx: Context, conn: sqlite3.Connection, path: str) -> safety.SafetyVerdict:
    return safety.check_path(path, ctx, roots=safety.scan_roots(ctx, conn),
                             recent_days=db.get_setting(conn, "recent_days"))


def _copies_left(conn: sqlite3.Connection, row: sqlite3.Row, also_marking: set[int]) -> int:
    """How many OTHER copies of this file would remain unmarked."""
    if not row["full_hash"]:
        return 1  # not a known duplicate: nothing to protect
    others = conn.execute(
        """SELECT f.id, f.path FROM files f
           WHERE f.full_hash = ? AND f.id != ? AND f.cloud_only = 0
             AND f.id NOT IN (SELECT file_id FROM marks)""",
        (row["full_hash"], row["id"]),
    ).fetchall()
    return sum(1 for o in others if o["id"] not in also_marking and Path(o["path"]).exists())


def mark(ctx: Context, conn: sqlite3.Connection, ids: list[int], *, source: str = "manual",
         checked: bool = True) -> MarkResult:
    res = MarkResult()
    marking: set[int] = set()
    for fid in ids:
        row = _file(conn, fid)
        if row is None:
            res.refused[fid] = ["unknown ID — run linis files to see IDs"]
            continue
        v = _check(ctx, conn, row["path"])
        if v.blocked:
            res.refused[fid] = v.blocked
            continue
        if row["full_hash"] and conn.execute(
            "SELECT COUNT(*) FROM files WHERE full_hash = ?", (row["full_hash"],)
        ).fetchone()[0] > 1 and _copies_left(conn, row, marking) == 0:
            res.refused[fid] = ["this is the last unmarked copy of a duplicate — one copy must stay"]
            continue
        s = conn.execute("SELECT confidence, reasons FROM suggestions WHERE file_id = ?", (fid,)).fetchone()
        conn.execute(
            """INSERT INTO marks(file_id, source, checked, confidence, reasons, created_at)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(file_id) DO UPDATE SET checked = excluded.checked""",
            (fid, source, int(checked), s["confidence"] if s else None, s["reasons"] if s else None, time.time()),
        )
        marking.add(fid)
        res.marked.append(fid)
        if v.warnings:
            res.warnings[fid] = v.warnings
        audit.log(ctx, "mark", file_id=fid, path=row["path"], size=row["size"], source=source,
                  checked=checked, confidence=s["confidence"] if s else None,
                  reasons=json.loads(s["reasons"]) if s else None, warnings=v.warnings)
    conn.commit()
    return res


def unmark(ctx: Context, conn: sqlite3.Connection, ids: list[int]) -> int:
    n = 0
    for fid in ids:
        row = conn.execute(
            "SELECT m.*, f.path FROM marks m JOIN files f ON f.id = m.file_id WHERE m.file_id = ?", (fid,)
        ).fetchone()
        if row is None:
            continue
        conn.execute("DELETE FROM marks WHERE file_id = ?", (fid,))
        audit.log(ctx, "unmark", file_id=fid, path=row["path"])
        n += 1
    conn.commit()
    return n


def unmark_all(ctx: Context, conn: sqlite3.Connection) -> int:
    ids = [r[0] for r in conn.execute("SELECT file_id FROM marks")]
    return unmark(ctx, conn, ids)


def set_checked(ctx: Context, conn: sqlite3.Connection, fid: int, checked: bool) -> None:
    row = conn.execute(
        "SELECT m.*, f.path, f.size FROM marks m JOIN files f ON f.id = m.file_id WHERE m.file_id = ?", (fid,)
    ).fetchone()
    if row is None or bool(row["checked"]) == checked:
        return
    conn.execute("UPDATE marks SET checked = ? WHERE file_id = ?", (int(checked), fid))
    action = "tick" if checked else "untick"
    # Unticking something Linis pre-ticked = a wrong suggestion. Logged for precision stats.
    audit.log(ctx, action, file_id=fid, path=row["path"], size=row["size"], source=row["source"],
              confidence=row["confidence"], reasons=json.loads(row["reasons"]) if row["reasons"] else None)
    conn.commit()


def list_marks(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT m.*, f.path, f.name, f.size, f.label, f.mtime_ns, f.onedrive, f.cloud_only,
                  s.summary, s.kind
           FROM marks m JOIN files f ON f.id = m.file_id
           LEFT JOIN suggestions s ON s.file_id = m.file_id
           ORDER BY m.checked DESC, f.size DESC"""
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["reasons"] = json.loads(d["reasons"]) if d["reasons"] else []
        out.append(d)
    return out


# --------------------------------------------------------------------------- #
# Keep
# --------------------------------------------------------------------------- #
def keep(ctx: Context, conn: sqlite3.Connection, ids: list[int]) -> list[int]:
    """Remember these files: never suggest them again, even if they move."""
    kept = []
    for fid in ids:
        row = _file(conn, fid)
        if row is None:
            continue
        ph = row["partial_hash"]
        if ph is None and not row["cloud_only"] and not safety.is_secret_name(row["name"]):
            try:
                ph = scanner.partial_hash(row["path"])
            except OSError:
                ph = None
        conn.execute(
            "INSERT INTO keeps(path, size, partial_hash, created_at) VALUES (?,?,?,?)",
            (row["path"], row["size"], ph, time.time()),
        )
        conn.execute("DELETE FROM marks WHERE file_id = ?", (fid,))
        conn.execute("DELETE FROM suggestions WHERE file_id = ?", (fid,))
        audit.log(ctx, "keep", file_id=fid, path=row["path"], size=row["size"])
        kept.append(fid)
    conn.commit()
    return kept


def keep_pattern(ctx: Context, conn: sqlite3.Connection, pattern: str) -> int:
    conn.execute("INSERT INTO keeps(pattern, created_at) VALUES (?, ?)", (pattern, time.time()))
    audit.log(ctx, "keep_pattern", pattern=pattern)
    conn.commit()
    from . import evidence

    before = conn.execute("SELECT COUNT(*) FROM suggestions").fetchone()[0]
    evidence.refresh(ctx, conn)
    # Drop marks that the new rule now covers.
    keeps = conn.execute("SELECT * FROM keeps").fetchall()
    for m in conn.execute("SELECT m.file_id, f.* FROM marks m JOIN files f ON f.id = m.file_id").fetchall():
        if evidence.is_kept(m, keeps):
            conn.execute("DELETE FROM marks WHERE file_id = ?", (m["file_id"],))
    conn.commit()
    return before - conn.execute("SELECT COUNT(*) FROM suggestions").fetchone()[0]


def list_keeps(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM keeps ORDER BY id").fetchall()


def remove_keep(ctx: Context, conn: sqlite3.Connection, keep_id: int) -> bool:
    row = conn.execute("SELECT * FROM keeps WHERE id = ?", (keep_id,)).fetchone()
    if row is None:
        return False
    conn.execute("DELETE FROM keeps WHERE id = ?", (keep_id,))
    audit.log(ctx, "unkeep", keep_id=keep_id, path=row["path"], pattern=row["pattern"])
    conn.commit()
    return True


# --------------------------------------------------------------------------- #
# Quick Clean
# --------------------------------------------------------------------------- #
@dataclass
class QuickResult:
    ticked: list[int] = field(default_factory=list)     # high confidence, pre-ticked
    listed: list[int] = field(default_factory=list)     # medium, unticked
    skipped_personal: int = 0
    refused: dict[int, list[str]] = field(default_factory=dict)


def quick(ctx: Context, conn: sqlite3.Connection) -> QuickResult:
    """Pre-tick high-confidence junk; list medium ones unticked. Never deletes."""
    res = QuickResult()
    rows = conn.execute(
        """SELECT s.file_id, s.confidence, f.label FROM suggestions s JOIN files f ON f.id = s.file_id
           WHERE s.file_id NOT IN (SELECT file_id FROM marks)
           ORDER BY CASE s.confidence WHEN 'high' THEN 0 ELSE 1 END, f.size DESC"""
    ).fetchall()
    for r in rows:
        if r["label"] in PERSONAL:
            res.skipped_personal += 1
            continue
        if r["confidence"] not in ("high", "medium"):
            continue  # low confidence is never part of Quick Clean
        high = r["confidence"] == "high"
        m = mark(ctx, conn, [r["file_id"]], source="quick", checked=high)
        if m.marked:
            (res.ticked if high else res.listed).append(r["file_id"])
        else:
            res.refused.update(m.refused)
    audit.log(ctx, "quick", ticked=len(res.ticked), listed=len(res.listed), skipped_personal=res.skipped_personal)
    return res
