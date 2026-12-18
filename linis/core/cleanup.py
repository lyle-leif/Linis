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


def plan_clean(ctx: Context, conn: sqlite3.Connection, only: list[int] | None = None) -> CleanPlan:
    """Everything ticked, or (``only``) just these file ids whether ticked or not.

    ``only`` writes no marks and leaves other ticks alone; it goes through the very same
    re-checks and Recycle Bin capacity rules, and ``execute_clean`` re-checks it again."""
    if only is None:
        rows = conn.execute(
            """SELECT m.file_id, f.path, f.size, f.onedrive, f.mtime_ns, f.partial_hash, k.path AS keeper_path
               FROM marks m JOIN files f ON f.id = m.file_id
               LEFT JOIN suggestions s ON s.file_id = m.file_id
               LEFT JOIN files k ON k.id = s.keeper_id
               WHERE m.checked = 1 ORDER BY f.size"""
        ).fetchall()
    else:
        ids = sorted({int(i) for i in only})
        rows = []
        for n in range(0, len(ids), 500):
            chunk = ids[n:n + 500]
            rows += conn.execute(
                f"""SELECT f.id AS file_id, f.path, f.size, f.onedrive, f.mtime_ns, f.partial_hash,
                           k.path AS keeper_path
                    FROM files f LEFT JOIN suggestions s ON s.file_id = f.id
                    LEFT JOIN files k ON k.id = s.keeper_id
                    WHERE f.id IN ({",".join("?" * len(chunk))})""", chunk).fetchall()
        rows.sort(key=lambda r: r["size"])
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


def execute_clean(ctx: Context, conn: sqlite3.Connection, plan: CleanPlan, progress=None,
                  label: str | None = None) -> CleanResult:
    started = time.time()
    # A label puts the batch on the Recycle Bin page (kept_in_bin lists labelled batches only).
    n = len(plan.items)
    label = label or f"Clean: {n} file{'' if n == 1 else 's'}"
    batch_id = conn.execute(
        "INSERT INTO batches(started_at, status, label) VALUES (?, 'running', ?)", (started, label)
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
    registry_restored: bool | None = None   # Force remove: Uninstall entry re-imported (None = none involved)


# Undo of a Force remove batch re-imports the app's registry backup through this hook:
# ``callable(ctx, file, hklm) -> bool``. None = force_remove.import_backup (reg.exe; for
# HKLM the normal Windows admin prompt; in sandbox mode a fake that never touches the registry).
reg_importer = None


def _restore_registry(ctx: Context, batch_id: int, started_at: float | None, res: UndoResult) -> None:
    from . import force_remove

    side = force_remove.sidecar_path(ctx, batch_id)
    try:
        info = json.loads(side.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if info.get("imported") or not info.get("reg_backup"):
        return
    if info.get("started_at") is not None and abs(float(info["started_at"]) - float(started_at or 0)) > 1:
        return   # a sidecar from an older database whose batch had the same id: not this batch
    importer = reg_importer or force_remove.import_backup
    try:
        ok = bool(importer(ctx, info["reg_backup"], bool(info.get("hklm"))))
    except OSError:
        ok = False
    res.registry_restored = ok
    if ok:
        info["imported"] = True
        side.write_text(json.dumps(info), encoding="utf-8")
        audit.log(ctx, "registry_restore", batch_id=batch_id, key=info.get("key"), file=info["reg_backup"])
    else:
        why = (f"couldn't restore its Windows Uninstall entry — import {info['reg_backup']} "
               "(double-click it) to put it back")
        res.failed.append((info.get("key") or "Windows Uninstall entry", why))
        audit.log(ctx, "registry_restore_failed", batch_id=batch_id, key=info.get("key"), file=info["reg_backup"])


PERMANENT = ("purged", "deleted_permanently")


def _day(ts: float | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "an earlier date"


def permanent_reason(item: sqlite3.Row) -> str:
    """Why an item can't be undone because Linis deleted it for good."""
    if item["status"] == "purged":
        return (f"permanently deleted (emptied from the Recycle Bin by Linis on {_day(item['purged_at'])})"
                " — can't undo")
    note = (item["note"] or "") if "note" in item.keys() else ""
    why = "an old temporary file, deleted for good" if note.startswith("old temporary file") else \
        "too big for the Recycle Bin"
    return f"permanently deleted by Linis on {_day(item['purged_at'])} ({why}) — can't undo"


def last_undoable_batch(conn: sqlite3.Connection) -> int | None:
    """The newest batch that still has (or had, before Linis emptied it) items in the bin.

    A batch Linis emptied from the bin counts, so ``linis undo`` explains that it is
    gone for good instead of silently restoring some older batch.
    """
    row = conn.execute(
        """SELECT b.id FROM batches b
           WHERE b.status IN ('done', 'partial', 'failed', 'partly_undone', 'purged', 'partly_purged')
             AND EXISTS (SELECT 1 FROM batch_items i WHERE i.batch_id = b.id
                         AND i.status IN ('recycled', 'purged', 'deleted_permanently'))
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
    for it in conn.execute(
        "SELECT * FROM batch_items WHERE batch_id = ? AND status IN ('purged', 'deleted_permanently', 'gone')",
        (batch_id,),
    ).fetchall():
        why = permanent_reason(it) if it["status"] in PERMANENT else "already gone from the Recycle Bin — can't undo"
        res.failed.append((it["path"], why))
        audit.log(ctx, "undo_failed", batch_id=batch_id, path=it["path"], reason=why)
    permanent_only = len(res.failed)
    items = conn.execute(
        "SELECT * FROM batch_items WHERE batch_id = ? AND status = 'recycled'", (batch_id,)
    ).fetchall()
    if not items and permanent_only:
        return res  # nothing left to try: keep the batch's status (purged / done) as it is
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
    if res.restored or not items:
        _restore_registry(ctx, batch_id, batch["started_at"], res)   # Force remove: the app's Uninstall entry comes back too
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
                    "skipped": sum(1 for i in items if i["status"] in ("skipped", "failed")),
                    "purged": sum(1 for i in items if i["status"] == "purged"),
                    "deleted_permanently": sum(1 for i in items if i["status"] == "deleted_permanently")})
    return out


# =========================================================================== #
# Recycle given paths (files or folders) as one labelled batch — e.g. an
# uninstalled app's leftover AppData folders. Per-item outcome, never
# all-or-nothing: one locked folder doesn't stop the rest.
# =========================================================================== #
@dataclass
class PathsResult:
    batch_id: int
    moved: list[tuple[str, int]] = field(default_factory=list)       # in the Recycle Bin (undoable)
    permanent: list[tuple[str, int]] = field(default_factory=list)   # deleted for good (allow_permanent)
    skipped: list[tuple[str, str]] = field(default_factory=list)     # (path, reason)

    @property
    def moved_bytes(self) -> int:
        return sum(s for _, s in self.moved)

    @property
    def permanent_bytes(self) -> int:
        return sum(s for _, s in self.permanent)

    @property
    def total_bytes(self) -> int:
        return self.moved_bytes + self.permanent_bytes


SKIP_TOO_BIG = "too big for the Recycle Bin — it would be deleted permanently"
SKIP_BIN_OFF = "the Recycle Bin is turned off for this drive — it would be deleted permanently"
SKIP_LINK = "is a link/junction (or special file) — Linis never follows or removes these"
SKIP_MISSING = "no longer exists"


def _tree_size(path: str) -> int:
    """Bytes in a file/folder, never following links (best effort)."""
    try:
        st = os.lstat(path)
    except OSError:
        return 0
    if not os.path.isdir(path) or recyclebin.is_reparse_point(path):
        return st.st_size
    total = 0
    stack = [path]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if recyclebin.entry_is_reparse(e):
                            continue
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return total


def _hard_refusal(ctx: Context, path: Path, known: dict | None = None) -> str | None:
    """Last-line guard for paths handed to recycle_paths: never a drive, the home folder,
    a whole system/AppData folder, anything inside Windows or the bin, or a project."""
    from .config import canonical, is_within

    def fixed(folder) -> Path:
        # Finding a folder's real location is slow, and these are the same for every item. A cleanup
        # of thousands passes one ``known`` for the whole run; ``path`` itself is always looked up.
        if known is None:
            return canonical(folder)
        if str(folder) not in known:
            known[str(folder)] = canonical(folder)
        return known[str(folder)]

    p = canonical(path)
    if p == fixed(p.anchor):
        return "is a whole drive — refused"
    broad = [ctx.home, ctx.appdata, ctx.appdata / "Local", ctx.appdata / "Roaming", ctx.appdata / "LocalLow",
             *ctx.folders.values()]
    if not ctx.sandbox:
        home = fixed(Path.home())
        broad += [home, home / "AppData", home / "AppData" / "Local", home / "AppData" / "Roaming",
                  home / "AppData" / "LocalLow"]
    for d in [*broad, *safety.system_dirs(ctx)]:
        d = fixed(d)
        if p == d or is_within(d, p):
            return f"is (or contains) a whole system or personal folder ({d}) — refused"
    drive = p.drive + "\\"
    for inside in (Path(os.environ.get("SystemRoot", drive + "Windows")), Path(drive + "$Recycle.Bin"),
                   Path(drive + "System Volume Information"), Path(drive + "Recovery")):
        if is_within(p, fixed(inside)):
            return f"is inside {inside} — refused"
    if safety.find_repo(p) or (p.is_dir() and safety.contains_repo(p)):
        return "is or contains a protected project (git repo) — refused"
    return None


def recycle_paths(ctx: Context, conn: sqlite3.Connection, items: list[tuple[str, int]], *, label: str,
                  allow_permanent: set[str] | frozenset[str] = frozenset(), progress=None) -> PathsResult:
    """Move files/folders to the Recycle Bin as one batch (``linis undo`` restores it).

    Per item, before anything moves:
    * missing / link / refused path  -> skipped
    * bin off, or bigger than the whole bin -> skipped as too big, unless the path is in
      ``allow_permanent``: then it is deleted permanently (status ``deleted_permanently``).
      send2trash is never called for such an item (Windows would silently delete it).
    * fits the bin but not its free space -> still recycled (Windows evicts older items;
      the caller warns first — see ``recyclebin.eviction_bytes``).
    ``progress(n, path, outcome)`` is called after each item.
    """
    started = time.time()
    batch_id = conn.execute("INSERT INTO batches(started_at, status, label) VALUES (?, 'running', ?)",
                            (started, label)).lastrowid
    conn.commit()
    res = PathsResult(batch_id)
    allowed = {os.path.normcase(os.path.abspath(p)) for p in allow_permanent}
    audit.log(ctx, "recycle_paths_start", batch_id=batch_id, label=label, items=len(items),
              bytes=sum(s for _, s in items), allow_permanent=sorted(allow_permanent))

    def record(path: str, size: int, status: str, note: str | None = None, deleted_at: float | None = None,
               purged_at: float | None = None) -> None:
        conn.execute("INSERT INTO batch_items(batch_id, path, size, deleted_at, status, note, purged_at) "
                     "VALUES (?,?,?,?,?,?,?)", (batch_id, path, size, deleted_at, status, note, purged_at))
        conn.commit()

    def skip(path: str, size: int, reason: str, status: str = "skipped") -> None:
        res.skipped.append((path, reason))
        record(path, size, status, reason)
        audit.log(ctx, "recycle_paths_skip", batch_id=batch_id, path=path, size=size, reason=reason)

    caps: dict[str, recyclebin.BinCapacity] = {}
    for n, (raw, given_size) in enumerate(items, 1):
        path = os.path.abspath(raw)
        outcome = "skipped"
        if not os.path.lexists(path):
            skip(path, given_size, SKIP_MISSING)
        elif recyclebin.is_reparse_point(path):
            skip(path, given_size, SKIP_LINK)
        elif (why := _hard_refusal(ctx, Path(path))) is not None:
            skip(path, given_size, why)
        else:
            # Never trust a smaller size than what is really there: an under-count could
            # let a too-big folder reach send2trash, which would then delete it for good.
            size = max(int(given_size or 0), _tree_size(path))
            drive = Path(path).drive.upper() or ctx.system_drive
            cap = caps.get(drive) or caps.setdefault(drive, recyclebin.capacity(drive))
            too_big = cap.nuke_on_delete or size > cap.max_bytes
            if too_big and os.path.normcase(path) not in allowed:
                skip(path, size, SKIP_BIN_OFF if cap.nuke_on_delete else SKIP_TOO_BIG)
            elif too_big:
                try:
                    recyclebin.remove_tree(path)
                except OSError as e:
                    reason = f"locked or access denied — could not delete permanently: {e.strerror or e}"
                    if os.path.isdir(path):
                        reason += " (some files inside may already be gone)"
                    skip(path, size, reason, status="failed")
                else:
                    now = time.time()
                    res.permanent.append((path, size))
                    record(path, size, "deleted_permanently", "too big for the Recycle Bin", purged_at=now)
                    audit.log(ctx, "delete_permanently", batch_id=batch_id, path=path, size=size,
                              reason="nuke_on_delete" if cap.nuke_on_delete else "bigger than the Recycle Bin")
                    outcome = "deleted_permanently"
            else:
                try:
                    entry = recyclebin.recycle(path)
                except (OSError, recyclebin.RecycleError) as e:
                    if os.path.lexists(path):  # nothing moved (or not all of it)
                        skip(path, size, f"locked or access denied — {getattr(e, 'strerror', None) or e}")
                    else:  # it left but the bin has no record: report it loudly
                        skip(path, size, f"left its folder but was not found in the Recycle Bin: {e}",
                             status="failed")
                else:
                    res.moved.append((path, size))
                    record(path, size, "recycled", deleted_at=entry.deleted_at)
                    audit.log(ctx, "recycle", batch_id=batch_id, path=path, size=size, label=label)
                    outcome = "moved"
        if progress:
            progress(n, path, outcome)

    if not res.skipped:
        status = "done"
    elif res.moved or res.permanent:
        status = "partial"
    else:
        status = "failed"
    conn.execute("UPDATE batches SET finished_at = ?, status = ?, file_count = ?, total_bytes = ? WHERE id = ?",
                 (time.time(), status, len(res.moved) + len(res.permanent), res.total_bytes, batch_id))
    conn.commit()
    audit.log(ctx, "recycle_paths_done", batch_id=batch_id, label=label, moved=len(res.moved),
              moved_bytes=res.moved_bytes, permanent=len(res.permanent), permanent_bytes=res.permanent_bytes,
              skipped=len(res.skipped))
    return res


def record_external_batch(ctx: Context, conn: sqlite3.Connection, label: str, moved: list[tuple],
                          permanent: list[tuple[str, int]], skipped: list[tuple[str, str]]) -> PathsResult:
    """Record a batch that another process did (Force remove's admin helper), so
    ``linis undo`` can restore it.

    ``moved``: ``(path, size)`` or ``(path, size, deleted_at)``. Each one is proven to be
    in THIS user's Recycle Bin before it is recorded as undoable; one that isn't is
    recorded as failed (an admin account's own bin, for example) and reported as skipped.
    """
    stamps = [float(m[2]) for m in moved if len(m) > 2 and m[2]]
    started = (min(stamps) - 1) if stamps else time.time()
    batch_id = conn.execute("INSERT INTO batches(started_at, status, label) VALUES (?, 'running', ?)",
                            (started, label)).lastrowid
    res = PathsResult(batch_id)

    def record(path: str, size: int, status: str, note: str | None = None, deleted_at: float | None = None,
               purged_at: float | None = None) -> None:
        conn.execute("INSERT INTO batch_items(batch_id, path, size, deleted_at, status, note, purged_at) "
                     "VALUES (?,?,?,?,?,?,?)", (batch_id, path, size, deleted_at, status, note, purged_at))

    for m in moved:
        path, size = str(m[0]), int(m[1])
        since = (float(m[2]) if len(m) > 2 and m[2] else started) - 5
        entry = recyclebin.find_entry(path, since=since)
        if entry is None:
            why = "moved by the admin helper but not found in your Recycle Bin — Undo can't restore it"
            res.skipped.append((path, why))
            record(path, size, "failed", why)
            audit.log(ctx, "recycle_external_missing", batch_id=batch_id, path=path, size=size)
            continue
        res.moved.append((path, size))
        record(path, size, "recycled", deleted_at=entry.deleted_at)
        audit.log(ctx, "recycle", batch_id=batch_id, path=path, size=size, label=label, external=True)
    for path, size in permanent:
        res.permanent.append((path, int(size)))
        record(path, int(size), "deleted_permanently", "too big for the Recycle Bin", purged_at=time.time())
        audit.log(ctx, "delete_permanently", batch_id=batch_id, path=path, size=size, external=True)
    for path, why in skipped:
        res.skipped.append((path, why))
        record(path, 0, "skipped", why)
    status = "done" if not res.skipped else ("partial" if res.moved or res.permanent else "failed")
    conn.execute("UPDATE batches SET finished_at = ?, status = ?, file_count = ?, total_bytes = ? WHERE id = ?",
                 (time.time(), status, len(res.moved) + len(res.permanent), res.total_bytes, batch_id))
    conn.commit()
    audit.log(ctx, "recycle_external_done", batch_id=batch_id, label=label, moved=len(res.moved),
              permanent=len(res.permanent), skipped=len(res.skipped))
    return res


# =========================================================================== #
# Empty ONLY Linis's own items from the Recycle Bin (never the whole bin)
# =========================================================================== #
@dataclass
class PurgeResult:
    batch_id: int
    purged: list[tuple[str, int]] = field(default_factory=list)   # (original path, size)
    missing: list[str] = field(default_factory=list)              # already gone from the bin
    failed: list[tuple[str, str]] = field(default_factory=list)   # (original path, why)

    @property
    def bytes_freed(self) -> int:
        return sum(s for _, s in self.purged)


def _batch_entry(item: sqlite3.Row, batch: sqlite3.Row) -> recyclebin.RecycleEntry | None:
    """This item's own bin entry: same original path AND deleted when the batch ran.

    A later file the user recycled from the same path is never matched.
    """
    if item["deleted_at"]:
        since, until = item["deleted_at"] - 5, item["deleted_at"] + 5
    else:
        since, until = batch["started_at"] - 5, (batch["finished_at"] or batch["started_at"]) + 5
    return recyclebin.find_entry(item["path"], since=since, until=until)


def purge_batch(ctx: Context, conn: sqlite3.Connection, batch_id: int) -> PurgeResult:
    """Permanently delete this batch's items from the Recycle Bin — and nothing else."""
    res = PurgeResult(batch_id)
    batch = conn.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone()
    if batch is None:
        return res
    items = conn.execute("SELECT * FROM batch_items WHERE batch_id = ? AND status = 'recycled'",
                         (batch_id,)).fetchall()
    audit.log(ctx, "purge_start", batch_id=batch_id, label=batch["label"], items=len(items))
    found: list[tuple[sqlite3.Row, recyclebin.RecycleEntry]] = []
    for it in items:
        entry = _batch_entry(it, batch)
        if entry is None:
            res.missing.append(it["path"])
            conn.execute("UPDATE batch_items SET status = 'gone', note = ? WHERE id = ?",
                         ("already gone from the Recycle Bin", it["id"]))
            audit.log(ctx, "purge_missing", batch_id=batch_id, path=it["path"])
        else:
            found.append((it, entry))
    outcomes = recyclebin.purge([e for _, e in found]) if found else []
    for (it, entry), (_, ok, reason) in zip(found, outcomes):
        if ok:
            now = time.time()
            res.purged.append((it["path"], entry.size or it["size"]))
            conn.execute("UPDATE batch_items SET status = 'purged', purged_at = ?, note = ? WHERE id = ?",
                         (now, "emptied from the Recycle Bin by Linis", it["id"]))
            audit.log(ctx, "purge", batch_id=batch_id, path=it["path"], size=entry.size or it["size"])
        elif reason == "already gone from the Recycle Bin":
            res.missing.append(it["path"])
            conn.execute("UPDATE batch_items SET status = 'gone', note = ? WHERE id = ?", (reason, it["id"]))
            audit.log(ctx, "purge_missing", batch_id=batch_id, path=it["path"])
        else:
            res.failed.append((it["path"], reason or "unknown error"))
            audit.log(ctx, "purge_failed", batch_id=batch_id, path=it["path"], error=reason)
    if items:
        conn.execute("UPDATE batches SET status = ? WHERE id = ?",
                     ("partly_purged" if res.failed else "purged", batch_id))
    conn.commit()
    audit.log(ctx, "purge_done", batch_id=batch_id, purged=len(res.purged), bytes=res.bytes_freed,
              missing=len(res.missing), failed=len(res.failed))
    return res


def kept_in_bin(conn: sqlite3.Connection, label_contains: str | None = None) -> list[dict]:
    """Labelled Linis batches whose items are still in the Recycle Bin (newest first).

    Each: ``{"id", "label", "started_at", "items", "bytes", "paths": [(path, size)]}``
    — only items actually still in the bin are counted.
    """
    sql = ("SELECT * FROM batches WHERE label IS NOT NULL "
           "AND status NOT IN ('running', 'undone', 'purged')")
    args: list = []
    if label_contains:
        sql += " AND label LIKE ? ESCAPE '\\'"
        esc = label_contains.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        args.append(f"%{esc}%")
    out = []
    for b in conn.execute(sql + " ORDER BY id DESC", args).fetchall():
        paths = []
        for it in conn.execute("SELECT * FROM batch_items WHERE batch_id = ? AND status = 'recycled'",
                               (b["id"],)).fetchall():
            e = _batch_entry(it, b)
            if e is not None:
                paths.append((it["path"], e.size or it["size"]))
        if paths:
            out.append({"id": b["id"], "label": b["label"], "started_at": b["started_at"],
                        "items": len(paths), "bytes": sum(s for _, s in paths), "paths": paths})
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
