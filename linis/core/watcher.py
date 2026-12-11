"""Downloads watcher: notice new downloads and say, with proof, which ones can go.

Runs only while ``linis watch`` is open in a terminal: no service, no startup
entry, no scheduled task. Poll-based (``os.scandir`` every few seconds), so no
extra dependencies and nothing registered with Windows.

What it does on every poll:

1. Snapshot Downloads (top level + one level deep) as ``(size, mtime)``.
2. A file is *settled* once it is unchanged in two polls in a row. Partial
   downloads (``.crdownload``, ``.part``, ``.tmp`` ...) settle only when they
   have not changed for ``stale_after`` seconds — a stuck download.
3. If something settled, disappeared, or the list of installed apps changed:
   rescan Downloads with the normal scanner and run ``evidence`` — the same
   proof and the same reasons as ``linis review``. No new deletion logic.
4. Report an :class:`Event` per new/changed file, and for older files that just
   became removable (e.g. "you just installed Discord — its installer can go").

The watcher never deletes anything and, by default, never marks anything. With
``mark=True`` it marks high-confidence finds (``source="watch"``) — still only
staging: ``linis clean`` asks before anything moves to the Recycle Bin.
Everything is read-only except the Linis database; every event is audited.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import audit, classifier, cleanup, evidence, installed_apps, scanner, summarize
from .config import Context

TAIL = {"high": "can go", "medium": "probably can go — check first", "low": "worth a look"}

Sig = tuple[int, int]  # (size, mtime_ns)


class WatchError(Exception):
    """Downloads can't be watched (missing, or not inside a scan folder)."""


@dataclass
class Event:
    kind: str                 # evidence kind (installer, duplicate, partial, archive, junk...) | app_installed | new
    path: str
    message: str
    confidence: str | None = None   # None = nothing to do
    file_id: int | None = None
    size: int = 0
    reasons: list[str] = field(default_factory=list)
    at: float = field(default_factory=time.time)
    marked: bool = False

    @property
    def can_go(self) -> bool:
        return self.confidence is not None

    @property
    def quiet(self) -> bool:
        """Only shown with ``--verbose``."""
        return self.confidence is None


@dataclass
class Stats:
    polls: int = 0
    scans: int = 0
    events: int = 0
    can_go: dict[int, int] = field(default_factory=dict)  # file_id -> size (unique files)
    marked: int = 0

    @property
    def can_go_bytes(self) -> int:
        return sum(self.can_go.values())


def is_partial(name: str) -> bool:
    return os.path.splitext(name)[1].lower() in classifier.PARTIAL


def snapshot(folder: Path) -> dict[str, tuple[str, Sig]]:
    """``normcase(path) -> (path, (size, mtime_ns))`` for files at the top of ``folder``
    and one level deep. Links, junctions and hidden folders are skipped. Read-only."""
    out: dict[str, tuple[str, Sig]] = {}

    def add_files(d: str, depth: int) -> None:
        try:
            it = os.scandir(d)
        except OSError:
            return
        with it:
            for e in it:
                try:
                    if e.is_symlink() or e.is_junction():
                        continue
                    if e.is_file(follow_symlinks=False):
                        st = e.stat(follow_symlinks=False)
                        out[os.path.normcase(e.path)] = (e.path, (st.st_size, st.st_mtime_ns))
                    elif depth == 0 and e.is_dir(follow_symlinks=False) and not e.name.startswith("."):
                        add_files(e.path, 1)
                except OSError:
                    continue

    add_files(str(folder), 0)
    return out


class Watcher:
    def __init__(
        self,
        ctx: Context,
        conn,
        *,
        interval: float = 5.0,
        mark: bool = False,
        stale_after: float = 3600.0,
        apps_every: int = 6,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.ctx, self.conn = ctx, conn
        self.interval = interval
        self.mark = mark
        self.stale_after = stale_after
        self.apps_every = apps_every
        self.clock = clock
        folder = ctx.folders.get("Downloads")
        if folder is None or not Path(folder).is_dir():
            raise WatchError("No Downloads folder found.")
        self.folder = Path(folder)
        self.stats = Stats()
        self.baseline: list[evidence.Suggestion] = []   # what could already go when watching started
        self._last: dict[str, Sig] = {}
        self._stable: dict[str, int] = {}
        self._processed: dict[str, Sig] = {}
        self._verdicts: dict[str, evidence.Suggestion] = {}
        self._apps: set[str] = set()

    # ------------------------------------------------------------------ #
    def poll(self, *, report_existing: bool = False) -> list[Event]:
        """One look at Downloads. The first poll sets the baseline (files already there
        are not reported unless ``report_existing``)."""
        now = self.clock()
        first = self.stats.polls == 0
        self.stats.polls += 1
        snap = snapshot(self.folder)

        removed = [k for k in self._last if k not in snap]
        for k in removed:
            for d in (self._last, self._stable, self._processed, self._verdicts):
                d.pop(k, None)

        settled: set[str] = set()
        for k, (path, sig) in snap.items():
            self._stable[k] = self._stable.get(k, 0) + 1 if self._last.get(k) == sig else 1
            self._last[k] = sig
            steady = first or self._stable[k] >= 2
            if is_partial(path):
                steady = steady and now - sig[1] / 1e9 >= self.stale_after
            if steady:
                settled.add(k)
        pending = [k for k in settled if self._processed.get(k) != snap[k][1]]

        apps_changed = False
        if first:
            self._apps = set(installed_apps.list_installed(self.ctx))
        elif self.apps_every and self.stats.polls % self.apps_every == 0:
            apps = set(installed_apps.list_installed(self.ctx))
            apps_changed, self._apps = apps != self._apps, apps

        if not (first or pending or removed or apps_changed):
            return []

        verdicts, ids = self._analyse(snap, settled)
        events: list[Event] = []
        if first:
            self.baseline = [s for k, s in verdicts.items()]
            if report_existing:
                events = [self._event(s, snap[k][1], now) for k, s in verdicts.items()]
            for k in settled:
                self._processed[k] = snap[k][1]
        else:
            for k in pending:
                s = verdicts.get(k)
                path, sig = snap[k]
                if s is not None:
                    events.append(self._event(s, sig, now))
                else:
                    events.append(Event("new", path, "New file — nothing to do", file_id=ids.get(k),
                                        size=sig[0], at=now))
                self._processed[k] = sig
            for k, s in verdicts.items():
                if k in pending:
                    continue
                prev = self._verdicts.get(k)
                if prev is not None and evidence.RANK[s.confidence] <= evidence.RANK[prev.confidence]:
                    continue
                app = None
                if apps_changed and s.kind == "installer" and s.confidence == "high":
                    m = installed_apps.match_installer(Path(s.path).name, sorted(self._apps))
                    app = m.app if m else None
                if app:
                    events.append(Event("app_installed", s.path, f"You just installed {app} — its installer can go",
                                        s.confidence, s.file_id, s.size, list(s.reasons), at=now))
                else:
                    events.append(self._event(s, snap[k][1], now))
        self._verdicts = verdicts

        self._finish(events)
        return events

    def run(
        self,
        stop: threading.Event | None = None,
        *,
        on_events: Callable[[list[Event]], None] | None = None,
        max_polls: int | None = None,
        report_existing: bool = False,
    ) -> list[Event]:
        """Poll until ``stop`` is set (or ``max_polls`` polls). Returns every event."""
        stop = stop or threading.Event()
        seen: list[Event] = []
        while not stop.is_set():
            events = self.poll(report_existing=report_existing and self.stats.polls == 0)
            seen.extend(events)
            if on_events is not None:
                on_events(events)
            if max_polls is not None and self.stats.polls >= max_polls:
                break
            stop.wait(self.interval)
        return seen

    # ------------------------------------------------------------------ #
    def _analyse(self, snap, settled) -> tuple[dict[str, evidence.Suggestion], dict[str, int]]:
        try:
            scanner.scan(self.ctx, self.conn, roots=[self.folder])
        except ValueError as e:
            raise WatchError(f"Downloads is not inside a scan folder ({e}). "
                             "Add it with: linis config folders add <folder>") from e
        self.stats.scans += 1
        ids: dict[str, int] = {}
        for row in self.conn.execute("SELECT id, path FROM files"):
            k = os.path.normcase(row["path"])
            if k in snap:
                ids[k] = row["id"]
        allow = {ids[k] for k in settled if k in ids}
        stored, recent = evidence.refresh_detailed(self.ctx, self.conn, allow_recent=allow)
        verdicts = {}
        for s in stored + recent:
            k = os.path.normcase(s.path)
            if k in settled:
                verdicts[k] = s
        return verdicts, ids

    def _event(self, s: evidence.Suggestion, sig: Sig, now: float) -> Event:
        reason = s.reasons[0] if s.reasons else s.kind
        if s.kind == "partial":
            hours = max(0.0, (now - sig[1] / 1e9) / 3600)
            if hours < 48:
                stuck = f"{int(hours)} hour{'s' if int(hours) != 1 else ''}"
            else:
                stuck = summarize.age_text(now - sig[1] / 1e9).removesuffix(" old")
            reason = f"{reason} (stuck for {stuck})"
        return Event(s.kind, s.path, f"{reason} → {TAIL[s.confidence]}", s.confidence, s.file_id, s.size,
                     list(s.reasons), at=now)

    def _finish(self, events: list[Event]) -> None:
        if self.mark:
            hi = [e.file_id for e in events if e.confidence == "high" and e.file_id is not None]
            if hi:
                res = cleanup.mark(self.ctx, self.conn, hi, source="watch")
                done = set(res.marked)
                for e in events:
                    if e.file_id in done:
                        e.marked = True
                self.stats.marked += len(done)
        for e in events:
            self.stats.events += 1
            if e.can_go and e.file_id is not None:
                self.stats.can_go[e.file_id] = e.size
            audit.log(self.ctx, "watch_event", kind=e.kind, path=e.path, file_id=e.file_id, size=e.size,
                      confidence=e.confidence, message=e.message, marked=e.marked)


def check_once(ctx: Context, conn, *, mark: bool = False) -> list[Event]:
    """One read-only pass over Downloads: everything there that can go right now."""
    return Watcher(ctx, conn, mark=mark).poll(report_existing=True)
