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

import filecmp
import os
import shutil

from . import audit, classifier, db, recyclebin, safety, scanner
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


# =========================================================================== #
# Clean: plan -> (user confirms) -> execute
# =========================================================================== #
@dataclass
class PlanItem:
    file_id: int
    path: str
    size: int
    onedrive: bool
    mtime_ns: int
    partial_hash: str | None
    keeper_path: str | None = None
    reason: str | None = None  # why it was dropped (None = will be recycled)


@dataclass
class CleanPlan:
    items: list[PlanItem] = field(default_factory=list)      # will be recycled
    dropped: list[PlanItem] = field(default_factory=list)    # failed a re-check
    capacity: recyclebin.BinCapacity | None = None
    storage_sense: recyclebin.StorageSense | None = None
    big_batch: bool = False

    @property
    def total(self) -> int:
        return sum(i.size for i in self.items)

    @property
    def onedrive_count(self) -> int:
        return sum(1 for i in self.items if i.onedrive)


def _recheck(ctx: Context, conn: sqlite3.Connection, it: PlanItem, batch_ids: set[int]) -> str | None:
    """Re-prove that this file may go. Returns a reason to drop it, or None."""
    try:
        st = os.stat(it.path)
    except FileNotFoundError:
        return "no longer exists"
    except OSError as e:
        return f"cannot read: {e.strerror}"
    if st.st_size != it.size or st.st_mtime_ns != it.mtime_ns:
        return "changed since the last scan — run linis scan again"
    v = _check(ctx, conn, it.path)
    if v.blocked:
        return "; ".join(v.blocked)
    if it.partial_hash:
        try:
            if scanner.partial_hash(it.path) != it.partial_hash:
                return "content changed since the last scan"
        except OSError as e:
            return f"cannot read: {e.strerror}"
    # Duplicates: one copy must survive, and it must really be identical.
    row = conn.execute("SELECT full_hash FROM files WHERE id = ?", (it.file_id,)).fetchone()
    if row is not None and row["full_hash"]:
        others = conn.execute(
            "SELECT id, path FROM files WHERE full_hash = ? AND id != ? AND cloud_only = 0",
            (row["full_hash"], it.file_id),
        ).fetchall()
        survivors = [o for o in others if o["id"] not in batch_ids and Path(o["path"]).is_file()]
        if others and not survivors:
            return "every copy of this file is in the batch — one copy must stay"
        if it.keeper_path:
            if not Path(it.keeper_path).is_file():
                return "the copy that should stay no longer exists"
            if not filecmp.cmp(it.keeper_path, it.path, shallow=False):
                return "no longer identical to the copy that stays"
    return None


def plan_clean(ctx: Context, conn: sqlite3.Connection) -> CleanPlan:
    rows = conn.execute(
        """SELECT m.file_id, f.path, f.size, f.onedrive, f.mtime_ns, f.partial_hash, k.path AS keeper_path
           FROM marks m JOIN files f ON f.id = m.file_id
           LEFT JOIN suggestions s ON s.file_id = m.file_id
           LEFT JOIN files k ON k.id = s.keeper_id
           WHERE m.checked = 1 ORDER BY f.size"""
    ).fetchall()
    plan = CleanPlan(storage_sense=recyclebin.storage_sense())
    batch_ids = {r["file_id"] for r in rows}
    candidates = []
    for r in rows:
        it = PlanItem(r["file_id"], r["path"], r["size"], bool(r["onedrive"]), r["mtime_ns"],
                      r["partial_hash"], r["keeper_path"])
        it.reason = _recheck(ctx, conn, it, batch_ids)
        (plan.dropped if it.reason else candidates).append(it)
        if it.reason:
            batch_ids.discard(it.file_id)

    # Recycle Bin capacity (S3): a file that doesn't fit would be deleted permanently.
    cap = recyclebin.capacity(ctx.system_drive)
    plan.capacity = cap
    free = cap.free_bytes
    for it in candidates:  # smallest first, so as many files as possible fit
        if cap.nuke_on_delete:
            it.reason = "the Recycle Bin is turned off for this drive — files would be deleted permanently"
        elif it.size > free:
            it.reason = f"doesn't fit in the Recycle Bin's free space ({free // (1024 * 1024)} MB left)"
        if it.reason:
            plan.dropped.append(it)
        else:
            free -= it.size
            plan.items.append(it)

    plan.big_batch = (plan.total >= db.get_setting(conn, "big_batch_bytes")
                      or len(plan.items) >= db.get_setting(conn, "big_batch_files"))
    return plan


@dataclass
class CleanResult:
    batch_id: int
    recycled: list[PlanItem] = field(default_factory=list)
    skipped: list[PlanItem] = field(default_factory=list)
    error: str | None = None

    @property
    def total(self) -> int:
        return sum(i.size for i in self.recycled)


def execute_clean(ctx: Context, conn: sqlite3.Connection, plan: CleanPlan, progress=None) -> CleanResult:
    started = time.time()
    batch_id = conn.execute(
        "INSERT INTO batches(started_at, status) VALUES (?, 'running')", (started,)
    ).lastrowid
    conn.commit()
    res = CleanResult(batch_id)
    batch_ids = {i.file_id for i in plan.items}
    audit.log(ctx, "clean_start", batch_id=batch_id, files=len(plan.items), bytes=plan.total)

    for n, it in enumerate(plan.items, 1):
        # Last-second re-check: time passed while the user read the confirmation.
        reason = _recheck(ctx, conn, it, batch_ids)
        if reason:
            it.reason = reason
            res.skipped.append(it)
            batch_ids.discard(it.file_id)
            conn.execute("INSERT INTO batch_items(batch_id, path, size, status, note) VALUES (?,?,?,?,?)",
                         (batch_id, it.path, it.size, "skipped", reason))
            audit.log(ctx, "clean_skip", batch_id=batch_id, path=it.path, reason=reason)
            continue
        try:
            entry = recyclebin.recycle(it.path)
        except (OSError, recyclebin.RecycleError) as e:
            res.error = str(e)
            conn.execute("INSERT INTO batch_items(batch_id, path, size, status, note) VALUES (?,?,?,?,?)",
                         (batch_id, it.path, it.size, "failed", str(e)))
            audit.log(ctx, "clean_error", batch_id=batch_id, path=it.path, error=str(e))
            break  # stop the whole batch: something is not as expected
        conn.execute("INSERT INTO batch_items(batch_id, path, size, deleted_at, status) VALUES (?,?,?,?,?)",
                     (batch_id, it.path, it.size, entry.deleted_at, "recycled"))
        conn.execute("DELETE FROM marks WHERE file_id = ?", (it.file_id,))
        conn.execute("DELETE FROM files WHERE id = ?", (it.file_id,))
        conn.commit()
        res.recycled.append(it)
        audit.log(ctx, "recycle", batch_id=batch_id, path=it.path, size=it.size)
        if progress:
            progress(n, it)

    status = "done" if res.error is None and not res.skipped else ("failed" if res.error else "partial")
    conn.execute(
        "UPDATE batches SET finished_at = ?, status = ?, file_count = ?, total_bytes = ? WHERE id = ?",
        (time.time(), status, len(res.recycled), res.total, batch_id),
    )
    conn.commit()
    audit.log(ctx, "clean_done", batch_id=batch_id, recycled=len(res.recycled), bytes=res.total,
              skipped=len(res.skipped), error=res.error)
    return res


# =========================================================================== #
# Undo / history
# =========================================================================== #
@dataclass
class UndoResult:
    batch_id: int | None
    restored: list[tuple[str, str]] = field(default_factory=list)   # (original, restored_to)
    failed: list[tuple[str, str]] = field(default_factory=list)     # (original, why)


def last_undoable_batch(conn: sqlite3.Connection) -> int | None:
    row = conn.execute(
        """SELECT b.id FROM batches b
           WHERE b.status IN ('done', 'partial', 'failed', 'partly_undone')
             AND EXISTS (SELECT 1 FROM batch_items i WHERE i.batch_id = b.id AND i.status = 'recycled')
           ORDER BY b.id DESC LIMIT 1"""
    ).fetchone()
    return row["id"] if row else None


def undo(ctx: Context, conn: sqlite3.Connection, batch_id: int | None = None) -> UndoResult:
    batch_id = batch_id or last_undoable_batch(conn)
    res = UndoResult(batch_id)
    if batch_id is None:
        return res
    batch = conn.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone()
    if batch is None:
        return res
    items = conn.execute(
        "SELECT * FROM batch_items WHERE batch_id = ? AND status = 'recycled'", (batch_id,)
    ).fetchall()
    for it in items:
        entry = recyclebin.find_entry(it["path"], since=(it["deleted_at"] or batch["started_at"]) - 5)
        if entry is None:
            res.failed.append((it["path"], "not in the Recycle Bin anymore (emptied?)"))
            conn.execute("UPDATE batch_items SET status = 'restore_failed', note = ? WHERE id = ?",
                         ("not in Recycle Bin", it["id"]))
            audit.log(ctx, "undo_failed", batch_id=batch_id, path=it["path"])
            continue
        try:
            dest = recyclebin.restore(entry)
        except (OSError, recyclebin.RecycleError) as e:
            res.failed.append((it["path"], str(e)))
            audit.log(ctx, "undo_failed", batch_id=batch_id, path=it["path"], error=str(e))
            continue
        res.restored.append((it["path"], str(dest)))
        conn.execute("UPDATE batch_items SET status = 'restored', note = ? WHERE id = ?",
                     (None if str(dest) == it["path"] else f"restored as {dest}", it["id"]))
        audit.log(ctx, "restore", batch_id=batch_id, path=it["path"], restored_to=str(dest))
    status = "undone" if not res.failed else "partly_undone"
    conn.execute("UPDATE batches SET status = ? WHERE id = ?", (status, batch_id))
    conn.commit()
    return res


def history(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for b in conn.execute("SELECT * FROM batches ORDER BY id DESC"):
        items = conn.execute("SELECT * FROM batch_items WHERE batch_id = ?", (b["id"],)).fetchall()
        recycled = [i for i in items if i["status"] == "recycled"]
        in_bin = sum(1 for i in recycled
                     if recyclebin.find_entry(i["path"], since=(i["deleted_at"] or b["started_at"]) - 5))
        out.append({**dict(b), "recycled": len(recycled), "in_bin": in_bin,
                    "restored": sum(1 for i in items if i["status"] == "restored"),
                    "skipped": sum(1 for i in items if i["status"] in ("skipped", "failed"))})
    return out


# =========================================================================== #
# Move
# =========================================================================== #
def move(ctx: Context, conn: sqlite3.Connection, file_id: int, dest_folder: str | os.PathLike[str]) -> Path:
    row = _file(conn, file_id)
    if row is None:
        raise ValueError("unknown ID — run linis files to see IDs")
    v = _check(ctx, conn, row["path"])
    if v.blocked:
        raise safety.ProtectedPathError(row["path"], v.blocked)
    dest_dir = safety.assert_safe_destination(dest_folder, ctx)
    target = dest_dir / Path(row["path"]).name
    if os.path.lexists(target):
        raise FileExistsError(f"{target} already exists — nothing was moved")
    shutil.move(row["path"], target)
    conn.execute("DELETE FROM marks WHERE file_id = ?", (file_id,))
    conn.execute("DELETE FROM files WHERE id = ?", (file_id,))
    conn.commit()
    audit.log(ctx, "move", file_id=file_id, path=row["path"], to=str(target), size=row["size"])
    return target
