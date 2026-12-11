"""Logic behind ``linis browse``: look inside folders, see the files, tick what to clean.

No screen code here (that is ``cli/browse_cmd.py``), so it can be unit-tested.

Rules (PRD S15):
- You can *look* at any folder. You can only *tick* files that pass the same
  ``safety.check_path`` as ``linis mark``, and only inside the scan folders.
- Ticking a file is an ordinary mark (``source="browse"``): ``linis review``,
  ``linis clean`` and ``linis undo`` work on it unchanged, and ``clean`` still
  re-checks every file right before recycling.
- Nothing is deleted here. Nothing is read except file/folder metadata (the
  optional preview goes through ``summarize.peek``, which refuses secrets and
  cloud-only files).
"""

from __future__ import annotations

import os
import queue
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import classifier, cleanup, safety, storage
from .config import Context, is_within

SORTS = ("name", "size", "age")


@dataclass
class Entry:
    name: str
    path: str
    is_dir: bool
    size: int | None            # None = folder size not measured yet
    mtime: float
    label: str = ""
    file_id: int | None = None
    confidence: str | None = None   # Linis's suggestion for this file, if any
    selectable: bool = False        # may be ticked
    reason: str | None = None       # why it can't be ticked / what to know
    warnings: list[str] = field(default_factory=list)
    ticked: bool = False
    marked: bool = False
    ticked_inside: int = 0          # folders: how many ticked files are inside


class FolderSizer:
    """Measures folder sizes in the background (on-disk size, links not followed).

    Uses daemon threads, so quitting the browser never waits for a big folder
    to finish measuring (a ThreadPoolExecutor would block Python's exit).
    """

    def __init__(self, workers: int = 4) -> None:
        self._todo: "queue.Queue[str]" = queue.Queue()
        self._done: dict[str, int] = {}
        self._asked: set[str] = set()
        self._closed = threading.Event()
        for _ in range(workers):
            threading.Thread(target=self._work, daemon=True).start()

    def _work(self) -> None:
        while not self._closed.is_set():
            try:
                path = self._todo.get(timeout=0.2)
            except queue.Empty:
                continue
            if self._closed.is_set():
                return
            try:
                self._done[path] = storage.measure(path)[0]
            except Exception:
                self._done[path] = 0

    def get(self, path: str) -> int | None:
        if path in self._done:
            return self._done[path]
        if path not in self._asked and not self._closed.is_set():
            self._asked.add(path)
            self._todo.put(path)
        return None

    def wait(self, path: str, timeout: float = 10) -> int | None:
        end = time.time() + timeout
        while path not in self._done and time.time() < end:
            time.sleep(0.02)
        return self._done.get(path)

    def close(self) -> None:
        self._closed.set()


class FolderSummarizer:
    """"What's inside" summaries of folders, made in the background (daemon threads,
    like ``FolderSizer``, so quitting never waits for a big folder)."""

    def __init__(self, ctx: Context, workers: int = 2, time_budget: float = 3.0) -> None:
        self.ctx = ctx
        self.time_budget = time_budget
        self._todo: "queue.Queue[str]" = queue.Queue()
        self._done: dict[str, str] = {}
        self._asked: set[str] = set()
        self._closed = threading.Event()
        for _ in range(workers):
            threading.Thread(target=self._work, daemon=True).start()

    def _work(self) -> None:
        from . import contents

        while not self._closed.is_set():
            try:
                path = self._todo.get(timeout=0.2)
            except queue.Empty:
                continue
            if self._closed.is_set():
                return
            try:
                self._done[path] = contents.summarize_folder(path, time_budget=self.time_budget, ctx=self.ctx).summary
            except Exception as e:  # a summary must never crash the screen
                self._done[path] = f"could not look inside: {type(e).__name__}"

    def get(self, path: str) -> str | None:
        if path in self._done:
            return self._done[path]
        if path not in self._asked and not self._closed.is_set():
            self._asked.add(path)
            self._todo.put(path)
        return None

    def wait(self, path: str, timeout: float = 10) -> str | None:
        end = time.time() + timeout
        while path not in self._done and time.time() < end:
            time.sleep(0.02)
        return self._done.get(path)

    def close(self) -> None:
        self._closed.set()


def _short_reason(blocked: list[str]) -> str:
    text = blocked[0]
    return text.split(" — ")[0] if text.startswith("programming file") or "developer tool" in text else text


def in_scan_roots(ctx: Context, conn: sqlite3.Connection, path: str | Path) -> bool:
    return any(is_within(Path(path), r) for r in safety.scan_roots(ctx, conn))


def list_dir(ctx: Context, conn: sqlite3.Connection, path: str | Path, sizer: FolderSizer | None = None,
             ) -> list[Entry]:
    """Everything directly inside ``path`` (folders and files), with what you may do with each."""
    path = Path(path)
    roots_ok = in_scan_roots(ctx, conn, path)
    repo = safety.find_repo(path)
    marks = {r["file_id"]: r for r in conn.execute("SELECT file_id, checked, source FROM marks")}
    ticked_paths = [r["path"].lower() for r in conn.execute(
        "SELECT f.path FROM marks m JOIN files f ON f.id = m.file_id WHERE m.checked = 1")]
    out: list[Entry] = []
    try:
        scan = list(os.scandir(path))
    except OSError:
        return out
    for e in scan:
        try:
            st = e.stat(follow_symlinks=False)
            link = storage._is_link(e)
            is_dir = e.is_dir(follow_symlinks=False)
        except OSError:
            continue
        ent = Entry(e.name, e.path, is_dir, None if is_dir else st.st_size, st.st_mtime)
        if is_dir:
            prefix = os.path.normcase(e.path).lower().rstrip("\\/") + os.sep
            ent.ticked_inside = sum(1 for p in ticked_paths if os.path.normcase(p).startswith(prefix))
            if link:
                ent.reason = "link or junction (not followed)"
            elif repo is not None or safety.has_git(Path(e.path)):
                ent.reason = "protected project: nothing inside can be cleaned"
            elif not roots_ok and not in_scan_roots(ctx, conn, e.path):
                ent.reason = "view only: outside the folders Linis cleans"
            elif e.name.startswith("."):
                ent.reason = "hidden dotfolder: protected"
            else:
                ent.selectable = True
            if sizer is not None:
                ent.size = sizer.get(e.path)
        else:
            row = conn.execute("SELECT * FROM files WHERE path = ?", (e.path,)).fetchone()
            ent.label = row["label"] if row and row["label"] else classifier.label(e.name, e.path, ctx)
            if row is not None:
                ent.file_id = row["id"]
                s = conn.execute("SELECT confidence FROM suggestions WHERE file_id = ?", (row["id"],)).fetchone()
                ent.confidence = s["confidence"] if s else None
                m = marks.get(row["id"])
                if m is not None:
                    ent.marked, ent.ticked = True, bool(m["checked"])
            if repo is not None:
                ent.reason = f"inside protected project: {repo.name}"
            elif not roots_ok:
                ent.reason = "view only: outside the folders Linis cleans"
            elif link:
                ent.reason = "link (not followed)"
            elif row is None:
                ent.reason = "not scanned yet: run linis scan"
            else:
                v = cleanup._check(ctx, conn, e.path)
                if v.blocked:
                    ent.reason = _short_reason(v.blocked)
                else:
                    ent.selectable = True
                    ent.warnings = v.warnings
        out.append(ent)
    return out


def sort_entries(entries: list[Entry], sort: str = "name", filt: str = "") -> tuple[list[Entry], list[Entry]]:
    """(folders, files), filtered by a name fragment and sorted."""
    f = filt.lower()
    items = [e for e in entries if not f or f in e.name.lower()]
    key = {
        "name": lambda e: e.name.lower(),
        "size": lambda e: -(e.size or 0),
        "age": lambda e: e.mtime,
    }[sort]
    dirs = sorted((e for e in items if e.is_dir), key=key)
    files = sorted((e for e in items if not e.is_dir), key=key)
    return dirs, files


# --------------------------------------------------------------------------- #
# Ticking
# --------------------------------------------------------------------------- #
@dataclass
class TickResult:
    ticked: int = 0
    unticked: int = 0
    refused: int = 0
    warned: int = 0
    message: str = ""


def _folder_rows(conn: sqlite3.Connection, folder: str) -> list[sqlite3.Row]:
    prefix = folder.rstrip("\\/") + os.sep
    esc = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = conn.execute("SELECT * FROM files WHERE path LIKE ? ESCAPE '\\'", (esc + "%",)).fetchall()
    return [r for r in rows if is_within(Path(r["path"]), Path(folder))]


def toggle_file(ctx: Context, conn: sqlite3.Connection, e: Entry) -> TickResult:
    res = TickResult()
    if e.is_dir or e.file_id is None:
        res.message = e.reason or "nothing to tick here"
        return res
    if e.ticked:
        m = conn.execute("SELECT source FROM marks WHERE file_id = ?", (e.file_id,)).fetchone()
        if m is not None and m["source"] in ("browse", "manual"):
            cleanup.unmark(ctx, conn, [e.file_id])
        else:
            cleanup.set_checked(ctx, conn, e.file_id, False)
        res.unticked, res.message = 1, f"unticked {e.name}"
        return res
    if not e.selectable:
        res.refused, res.message = 1, f"can't tick {e.name}: {e.reason}"
        return res
    r = cleanup.mark(ctx, conn, [e.file_id], source="browse")
    if e.file_id in r.refused:
        res.refused, res.message = 1, f"can't tick {e.name}: {r.refused[e.file_id][0]}"
    else:
        res.ticked = 1
        w = r.warnings.get(e.file_id)
        res.warned = 1 if w else 0
        res.message = f"ticked {e.name}" + (f"  (careful: {w[0]})" if w else "")
    return res


def toggle_folder(ctx: Context, conn: sqlite3.Connection, e: Entry) -> TickResult:
    """Tick every tickable file inside the folder; if some are already ticked, untick them all."""
    res = TickResult()
    if not e.is_dir:
        return res
    if not e.selectable:
        res.refused, res.message = 1, f"can't tick {e.name}: {e.reason}"
        return res
    rows = _folder_rows(conn, e.path)
    if e.ticked_inside:
        ids = [r["id"] for r in rows
               if (m := conn.execute("SELECT checked, source FROM marks WHERE file_id = ?", (r["id"],)).fetchone())
               and m["checked"]]
        manual = [i for i in ids if conn.execute("SELECT source FROM marks WHERE file_id = ?", (i,)).fetchone()["source"]
                  in ("browse", "manual")]
        cleanup.unmark(ctx, conn, manual)
        for i in set(ids) - set(manual):
            cleanup.set_checked(ctx, conn, i, False)
        res.unticked = len(ids)
        res.message = f"unticked {len(ids)} file(s) in {e.name}"
        return res
    ids = [r["id"] for r in rows]
    r = cleanup.mark(ctx, conn, ids, source="browse")
    res.ticked, res.refused, res.warned = len(r.marked), len(r.refused), len(r.warnings)
    res.message = (f"ticked {res.ticked} file(s) in {e.name}"
                   + (f", skipped {res.refused} protected" if res.refused else "")
                   + (f", {res.warned} with warnings" if res.warned else ""))
    return res


def tick_all_in_folder(ctx: Context, conn: sqlite3.Connection, entries: list[Entry]) -> TickResult:
    res = TickResult()
    ids = [e.file_id for e in entries if not e.is_dir and e.selectable and not e.ticked and e.file_id]
    if not ids:
        res.message = "nothing more to tick here"
        return res
    r = cleanup.mark(ctx, conn, ids, source="browse")
    res.ticked, res.refused, res.warned = len(r.marked), len(r.refused), len(r.warnings)
    res.message = (f"ticked {res.ticked} file(s)" + (f", skipped {res.refused}" if res.refused else "")
                   + (f", {res.warned} with warnings" if res.warned else ""))
    return res


def picked(conn: sqlite3.Connection) -> tuple[int, int]:
    """(number of ticked files, their total size) across ALL folders."""
    row = conn.execute("SELECT COUNT(*), COALESCE(SUM(f.size), 0) FROM marks m JOIN files f ON f.id = m.file_id "
                       "WHERE m.checked = 1").fetchone()
    return row[0], row[1]


# --------------------------------------------------------------------------- #
# The screen's state
# --------------------------------------------------------------------------- #
@dataclass
class BrowserState:
    ctx: Context
    conn: sqlite3.Connection
    cwd: Path
    sort: str = "name"
    filt: str = ""
    focus: str = "files"          # "dirs" | "files"
    dir_cursor: int = 0
    file_cursor: int = 0
    message: str = ""
    preview: list[str] = field(default_factory=list)
    sizer: FolderSizer = field(default_factory=FolderSizer)
    entries: list[Entry] = field(default_factory=list)
    dirs: list[Entry] = field(default_factory=list)
    files: list[Entry] = field(default_factory=list)
    started: float = field(default_factory=time.time)
    summarizer: FolderSummarizer | None = None
    file_summaries: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.summarizer is None:
            self.summarizer = FolderSummarizer(self.ctx)
        self.reload()
        if not self.files and self.dirs:
            self.focus = "dirs"

    # -- data ----------------------------------------------------------------
    def reload(self) -> None:
        self.entries = list_dir(self.ctx, self.conn, self.cwd, self.sizer)
        self._resort()

    def _resort(self) -> None:
        self.dirs, self.files = sort_entries(self.entries, self.sort, self.filt)
        self.dir_cursor = min(self.dir_cursor, max(0, len(self.dirs) - 1))
        self.file_cursor = min(self.file_cursor, max(0, len(self.files) - 1))

    def refresh_sizes(self) -> None:
        """Fill in folder sizes that finished measuring (called by the screen's timer)."""
        changed = False
        for e in self.entries:
            if e.is_dir and e.size is None:
                s = self.sizer.get(e.path)
                if s is not None:
                    e.size, changed = s, True
        if changed and self.sort == "size":
            self._resort()

    @property
    def current(self) -> Entry | None:
        lst = self.dirs if self.focus == "dirs" else self.files
        cur = self.dir_cursor if self.focus == "dirs" else self.file_cursor
        return lst[cur] if lst else None

    # -- moving --------------------------------------------------------------
    def move(self, delta: int) -> None:
        if self.focus == "dirs" and self.dirs:
            self.dir_cursor = max(0, min(len(self.dirs) - 1, self.dir_cursor + delta))
        elif self.focus == "files" and self.files:
            self.file_cursor = max(0, min(len(self.files) - 1, self.file_cursor + delta))
        self.preview = []

    def switch_pane(self) -> None:
        self.focus = "files" if self.focus == "dirs" else "dirs"
        if self.focus == "files" and not self.files and self.dirs:
            self.focus = "dirs"
        self.preview = []

    def open_current(self) -> None:
        e = self.current
        if e is None or not e.is_dir:
            return
        if e.reason and e.reason.startswith("link"):
            self.message = e.reason
            return
        self.cwd = Path(e.path)
        self.dir_cursor = self.file_cursor = 0
        self.filt = ""
        self.preview = []
        self.reload()
        self.focus = "files" if self.files else "dirs"

    def up(self) -> None:
        parent = self.cwd.parent
        if parent == self.cwd:
            return
        came_from = self.cwd.name.lower()
        self.cwd = parent
        self.filt = ""
        self.preview = []
        self.reload()
        self.focus = "dirs"
        self.dir_cursor = next((i for i, d in enumerate(self.dirs) if d.name.lower() == came_from), 0)
        self.file_cursor = 0

    def cycle_sort(self) -> None:
        self.sort = SORTS[(SORTS.index(self.sort) + 1) % len(SORTS)]
        self._resort()
        self.message = f"sorted by {self.sort}"

    def set_filter(self, text: str) -> None:
        self.filt = text
        self._resort()

    # -- ticking -------------------------------------------------------------
    def toggle(self) -> None:
        e = self.current
        if e is None:
            return
        res = toggle_folder(self.ctx, self.conn, e) if e.is_dir else toggle_file(self.ctx, self.conn, e)
        self.message = res.message
        self.reload()

    def tick_all(self) -> None:
        self.message = tick_all_in_folder(self.ctx, self.conn, self.files).message
        self.reload()

    # -- info ----------------------------------------------------------------
    def info_line(self) -> str:
        e = self.current
        if e is None:
            return ""
        bits = [self.summary_of(e)]
        if e.marked and not e.selectable and not e.is_dir:
            bits.append("ticked earlier, but now protected: linis clean will skip it")
        if e.reason:
            bits.append(("locked: " if not e.is_dir or e.reason.startswith(("protected", "hidden")) else "") + e.reason)
        if e.warnings:
            bits.append("careful: " + "; ".join(e.warnings))
        if e.confidence and not e.is_dir:
            s = self.conn.execute("SELECT summary FROM suggestions WHERE file_id = ?", (e.file_id,)).fetchone()
            bits.append(f"Linis suggests ({e.confidence}): {s['summary'] if s and s['summary'] else ''}")
        return "  |  ".join(b for b in bits if b)

    def summary_of(self, e: Entry) -> str:
        """What's inside the item: files right away (cached), folders from the background."""
        if e.is_dir:
            if e.reason and e.reason.startswith("link"):
                return ""
            s = self.summarizer.get(e.path) if self.summarizer is not None else None
            return s if s is not None else "…measuring"
        if e.path not in self.file_summaries:
            from . import contents

            try:
                self.file_summaries[e.path] = contents.summarize_file(e.path, ctx=self.ctx, conn=self.conn).summary
            except Exception as ex:  # never crash the screen
                self.file_summaries[e.path] = f"could not summarize: {type(ex).__name__}"
        return self.file_summaries[e.path]

    def close(self) -> None:
        """Stop the background workers (they are daemons, so this never blocks)."""
        self.sizer.close()
        if self.summarizer is not None:
            self.summarizer.close()

    def load_preview(self) -> None:
        from . import summarize

        e = self.current
        if e is None or e.is_dir:
            self.preview = []
            return
        row = self.conn.execute("SELECT cloud_only FROM files WHERE id = ?", (e.file_id,)).fetchone() if e.file_id else None
        p = summarize.peek(e.path, e.label or "other", cloud_only=bool(row and row["cloud_only"]))
        self.preview = p.lines[:8]
