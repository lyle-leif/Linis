"""Python side of the desktop app (see API.md). Every safety decision is made HERE.

The page never sends a path to delete: it sends an app name, a mode, IDs, and the
user's typed word. This module recomputes and re-checks everything with the same
core functions the CLI uses (protection, still installed, running programs,
Recycle Bin capacity, typed ``delete`` for anything permanent).

All calls run on ONE worker thread, so the SQLite connection and the assistant are
only ever used from that thread. The exceptions are the long jobs: the Screenshot
Analyzer, the temp-file scan and clean, and clearing a developer cache. Each runs on
its own thread with its own connection, and the page polls ``*_progress``.
"""

from __future__ import annotations

import inspect
import json
import os
import re
import shutil
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from linis import __version__
from linis.core import apps, audit, cleanup, db, evidence, icons, recyclebin, scanner, storage
from linis.core.config import Context

CONFIRM_WORD = "delete"
FORGET_WORD = "forget"
ICONS_MAX = 300           # icons per icons() call
THUMBS_MAX = 300          # thumbnails made per screens_list call (the rest show a placeholder)
SCREEN_PSEUDO_TAGS = ("suggested", "kept")
OPEN_OK_PREFIX = ("ms-settings:",)
OPEN_OK_EXACT = {"shell:RecycleBinFolder"}
TEMP_PAGE_ROWS = 500      # temp items sent to the page (biggest first); the rest are counted, ids stay stable
TEMP_SOURCES = 12
TEMP_IN_USE = 20
UI_PREFS_FILE = "ui.json"   # window look settings (theme, mascot place); in ~/.linis, survives the wiped webview profile
_UI_PREFS_LOCK = threading.Lock()
ASK_TIMEOUT = 600         # seconds a job waits for the user's yes/no (then: no)
CACHES_TTL = 600          # seconds caches_list keeps its answer (dropped after a clear)
HIDDEN_TTL = 30           # seconds hidden_list keeps its answer
HIDDEN_SUMMARY = "hidden_summary.json"
SUMMARY_STALE = 600       # the Overview shows the saved numbers and re-measures in the background after this


class GuiError(Exception):
    """A refusal or problem to show the user in plain words."""


def _f(path: str | os.PathLike[str]) -> str:
    return str(path)


def _yes(v) -> bool:
    """Only a real true (or the string "true") counts as yes."""
    return v is True or str(v).strip().lower() == "true"


def _accepts(fn: Callable, kwargs: dict) -> dict:
    """The subset of ``kwargs`` that ``fn`` takes (test fakes are passed to plan and execute)."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return dict(kwargs)
    if any(p.kind is p.VAR_KEYWORD for p in params.values()):
        return dict(kwargs)
    return {k: v for k, v in kwargs.items() if k in params}


def disk_breakdown(rep, used: int) -> list[dict]:
    """What fills the used space, grouped for the Overview bar, biggest first.

    Built only from the SAVED storage report (nothing is measured here). The ``Whole drive``
    section gives Windows and other top-level folders; the Program Files, ProgramData, profile and
    AppData sections give the rest. Whatever the report did not measure (hibernation and page
    files, restore points) is "System & hidden", never negative."""
    if not rep:
        return []
    secs = {s.title.split(" (")[0].lower(): s for s in rep.sections}
    ext = re.compile(r"\.[a-z0-9]{2,4}$", re.I)
    groups: dict[str, dict] = {}

    def add(key: str, label: str, hint: str, size: int, path: str | None) -> None:
        if size > 0:
            g = groups.setdefault(key, {"key": key, "label": label, "hint": hint, "bytes": 0, "path": path})
            g["bytes"] += size

    whole = secs.get("whole drive")
    taken = {"users", "windows", "program files", "program files (x86)", "programdata"}
    if whole:
        for e in whole.entries:
            name = os.path.basename(e.path.rstrip("\\/")).lower()
            if name == "windows":
                add("windows", "Windows", "System files. Leave them alone.", e.size, e.path)
            elif name not in taken and not ext.search(name):
                add("other", "Other folders", "Other folders in the drive's root", e.size, None)
    for t in ("program files", "program files (x86)", "programdata"):
        s = secs.get(t)
        if s:
            add("apps", "Apps", "Installed programs and their shared data", s.total,
                (secs.get("program files") or s).path)
    prof = secs.get("your profile")
    local, roam = secs.get("appdata\\local"), secs.get("appdata\\roaming")
    appdata = (local.total if local else 0) + (roam.total if roam else 0)
    if prof:
        add("files", "Your files", "Videos, downloads, documents and more", max(0, prof.total - appdata), prof.path)
    if appdata:
        add("appdata", "App data & caches", "Settings, caches and saved data of your apps", appdata,
            (local or roam).path.rsplit("\\", 1)[0] if (local or roam) else None)
    rest = used - sum(g["bytes"] for g in groups.values())
    if rest > 0:
        groups["hidden"] = {"key": "hidden", "label": "System & hidden",
                            "hint": "Hibernation and page files, restore points", "bytes": rest, "path": None}
    return sorted(groups.values(), key=lambda g: -g["bytes"])


class _Ask:
    """A worker thread asks the page a yes/no question and waits (no answer in time = no)."""

    def __init__(self) -> None:
        self._ev = threading.Event()
        self._answer = False
        self.pending: int | None = None      # bytes asked about, while waiting

    def ask(self, nbytes: int, set_progress: Callable[..., None], cancelled: Callable[[], bool]) -> bool:
        if cancelled():
            return False
        self._answer = False
        self._ev.clear()
        self.pending = int(nbytes or 0)
        set_progress(overflow=self.pending)
        try:
            self._ev.wait(ASK_TIMEOUT)
            return bool(self._answer) and not cancelled()
        finally:
            self.pending = None
            set_progress(overflow=None)

    def answer(self, yes: bool) -> bool:
        if self.pending is None:
            return False
        self._answer = bool(yes)
        self._ev.set()
        return True

    def release(self) -> None:          # cancel / close: whoever waits gets "no"
        self._answer = False
        self._ev.set()


class Api:
    def __init__(self, ctx: Context, *, opener: Callable[[str], None] | None = None,
                 uninstall_kwargs: dict | None = None, force_kwargs: dict | None = None,
                 screens_kwargs: dict | None = None, setup_kwargs: dict | None = None,
                 startup_reg=None, temp_kwargs: dict | None = None, caches_kwargs: dict | None = None,
                 hidden_kwargs: dict | None = None) -> None:
        self._setup_kwargs = dict(setup_kwargs or {})
        self._startup_reg = startup_reg
        self._ctx = ctx
        # Changes queue on one thread (one at a time); read-only calls run side by side, so a slow
        # one never holds up another page; the chat has its own thread (its assistant keeps state).
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="linis-gui")
        self._read_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="linis-read")
        self._chat_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="linis-chat")
        self._local = threading.local()              # one SQLite connection per thread
        self._db_lock = threading.Lock()
        self._build_lock = threading.RLock()         # one app / storage measurement at a time
        self._ch_lock = threading.Lock()             # the streamed chat reply
        self._ch = {"running": False, "text": "", "reply": None}
        self._bg_lock = threading.Lock()
        self._bg: dict[str, threading.Thread] = {}   # background re-measurements for the Overview
        self._agent = None
        self._listed: set[str] = set()              # folders Linis itself showed the page (icons only)
        self._listed_lock = threading.Lock()
        self._opener = opener or (lambda t: os.startfile(t))  # noqa: S606 - checked in open_target
        self._uninstall_kwargs = uninstall_kwargs or {}
        self._force_kwargs = force_kwargs or {}     # tests: fake elevate / reg for force_remove.run
        self._screens_kwargs = screens_kwargs or {}  # tests: fake ocr_fn / describe_fn / model for screens.analyze
        # Screenshot Analyzer: its own thread + connection; progress shared under a lock.
        self._sc_lock = threading.Lock()
        self._sc_cancel = threading.Event()
        self._sc_thread: threading.Thread | None = None
        self._sc = self._sc_blank()
        # Old temp files: scan and clean each on their own thread; the plan is kept in memory.
        self._temp_kwargs = dict(temp_kwargs or {})    # tests: inuse=fake InUse, now=..., elevate=...
        self._t_lock = threading.Lock()
        self._t_plan = None                            # temp_clean.TempPlan of the last scan
        self._t_plan_earlier = False                   # loaded from disk (an earlier session)
        self._ts_cancel = threading.Event()
        self._ts_thread: threading.Thread | None = None
        self._ts = self._ts_blank()
        self._tc_cancel = threading.Event()
        self._tc_thread: threading.Thread | None = None
        self._tc = self._tc_blank()
        self._tc_ask = _Ask()
        # Developer caches: find() is cached for a minute; one clear at a time on its own thread.
        self._caches_kwargs = dict(caches_kwargs or {})  # tests: runner / which for dev_caches
        self._cl_lock = threading.Lock()                 # one find() at a time
        self._cl_cache: tuple | None = None          # (when, rows for the page, Cache objects)
        self._cc_lock = threading.Lock()
        self._cc_thread: threading.Thread | None = None
        self._cc = self._cc_blank()
        self._cc_ask = _Ask()
        # Big hidden files: find() is cached for 30 s; one action at a time on its own thread.
        self._hidden_kwargs = dict(hidden_kwargs or {})  # tests: env= fake machine, runner= / elevate= / opener=
        self._hl_lock = threading.Lock()                 # one find() at a time
        self._hl_cache: tuple | None = None          # (when, rows: list[Hidden])
        self._hr_lock = threading.Lock()
        self._hr_thread: threading.Thread | None = None
        self._hr = self._hr_blank()

    # ------------------------------------------------------------------ plumbing
    def _run(self, fn: Callable[[], Any], pool: ThreadPoolExecutor | None = None) -> dict:
        def job():
            self.conn  # noqa: B018 - open this thread's connection before the work
            return fn()
        try:
            out = (pool or self._pool).submit(job).result()
            return out if isinstance(out, dict) else {"result": out}
        except GuiError as e:
            return {"error": str(e)}
        except Exception as e:  # never crash the window; log for us, plain words for the user
            audit.log(self._ctx, "gui_error", error=type(e).__name__, detail=traceback.format_exc()[-800:])
            return {"error": f"Something went wrong ({type(e).__name__}). Nothing was changed."}

    def _read(self, fn: Callable[[], Any]) -> dict:
        """A read-only call: it doesn't wait behind changes or other reads."""
        return self._run(fn, self._read_pool)

    def _background(self, name: str, fn: Callable[[], Any]) -> None:
        """Start one re-measurement unless the same one is already running. Never raises."""
        def job():
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                audit.log(self._ctx, "gui_error", where=name, error=type(e).__name__)

        with self._bg_lock:
            t = self._bg.get(name)
            if t is None or not t.is_alive():
                t = self._bg[name] = threading.Thread(target=job, name=f"linis-{name}", daemon=True)
                t.start()

    def close(self) -> None:
        self._sc_cancel.set()                         # a running analysis stops after the current picture
        self._ts_cancel.set()                         # temp scan / clean stop between files
        self._tc_cancel.set()
        self._tc_ask.release()
        self._cc_ask.release()
        for pool in (self._pool, self._read_pool, self._chat_pool):
            pool.shutdown(wait=False, cancel_futures=True)

    @property
    def conn(self):
        c = getattr(self._local, "conn", None)
        if c is None:
            with self._db_lock:
                c = self._local.conn = db.open_db(self._ctx)
        return c

    def _drive(self) -> str:
        return os.path.splitdrive(str(self._ctx.home))[0] or "C:"

    def _free(self) -> int:
        try:
            return shutil.disk_usage(self._drive() + "\\").free
        except OSError:
            return 0

    # ------------------------------------------------------------------ overview
    def overview(self) -> dict:
        def go():
            conn = self.conn
            by: dict[str, dict] = {k: {"count": 0, "bytes": 0} for k in ("high", "medium", "low")}
            for s in evidence.load(conn, min_confidence="low"):
                b = by.setdefault(s["confidence"], {"count": 0, "bytes": 0})
                b["count"] += 1
                b["bytes"] += s["size"]
            t = conn.execute("SELECT COUNT(*), COALESCE(SUM(f.size),0) FROM marks m JOIN files f ON f.id = m.file_id "
                             "WHERE m.checked = 1").fetchone()
            last = conn.execute("SELECT finished_at, files_seen FROM scans WHERE status = 'done' "
                                "ORDER BY id DESC LIMIT 1").fetchone()
            try:
                du = shutil.disk_usage(self._drive() + "\\")
                disk = {"drive": self._drive(), "total": du.total, "free": du.free, "used": du.used}
            except OSError:
                disk = {"drive": self._drive(), "total": 0, "free": 0, "used": 0}
            kept = cleanup.kept_in_bin(conn)
            rep = apps.load(self._ctx)
            top_apps = [{"name": a.name, "total": a.total, "can_uninstall": a.can_uninstall}
                        for a in (rep.apps if rep else [])
                        if not (a.protected and "Windows" in a.protected)][:5]
            srep = storage.load(self._ctx)
            folders: list[dict] = []
            if srep:
                for sec in srep.sections:
                    for e in sec.entries:
                        folders.append({"path": e.path, "size": e.size, "hint": e.hint or ""})
                seen, uniq = set(), []
                for f in sorted(folders, key=lambda x: -x["size"]):
                    if f["path"] not in seen:
                        seen.add(f["path"])
                        uniq.append(f)
                folders = uniq[:5]
            breakdown = disk_breakdown(srep, disk["used"])
            if srep:
                disk["breakdown"] = breakdown
                disk["measured_at"] = srep.created_at
            self._saw([f["path"] for f in folders] + [b["path"] for b in breakdown if b["path"]])
            for f in folders:
                f["icon"] = self._uri(icons.folder_icon(self._ctx, f["path"]))
            for a, e in zip([a for a in (rep.apps if rep else []) if not (a.protected and "Windows" in a.protected)][:5], top_apps):
                e["icon"] = self._app_icon(a)
            return {"version": __version__, "disk": disk,
                    "last_scan": {"when": last["finished_at"], "files": last["files_seen"]} if last else None,
                    "suggestions": by, "ticked": {"count": t[0], "bytes": t[1]},
                    "bin": {"linis_bytes": sum(b.get("bytes", 0) for b in kept), "batches": len(kept)},
                    "top_apps": top_apps, "top_folders": folders, "screens": self._screens_counts(conn),
                    "temp": self._temp_summary(), "caches": self._caches_summary(),
                    "hidden": self._hidden_summary()}
        return self._read(go)

    def _temp_summary(self) -> dict:
        try:
            from linis.core import temp_clean

            return temp_clean.summary(self._ctx)
        except Exception:  # noqa: BLE001 - the Overview must never fail because of this line
            return {"old_bytes": 0, "total_bytes": 0, "days": 7, "when": None, "from": None}

    def _caches_summary(self) -> dict | None:
        """From memory or the last saved measurement (never runs the tools from the Overview)."""
        cached = self._cl_cache
        if cached is not None:
            when, rows = cached[0], cached[1]
        else:
            saved = self._saved_caches()
            if saved is None:
                return None
            when, rows = saved
        return {"total": sum(r["size"] for r in rows if r["available"]),
                "tools": sum(1 for r in rows if r["available"] and r["size"]), "when": when}

    def _saved_caches(self) -> tuple[float, list[dict]] | None:
        try:
            saved = self._dev().load(self._ctx)
        except Exception:  # noqa: BLE001 - tests may swap dev_caches for a fake without load()
            return None
        return (saved[0], [self._cache_out(c) for c in saved[1]]) if saved else None

    def _screens_counts(self, conn) -> dict:
        """Cheap counts for the Overview card (no Ollama / OCR checks)."""
        try:
            from linis.core import screens

            total = len(screens.candidates(self._ctx, conn))
            analyzed = conn.execute("SELECT COUNT(*) FROM screens s JOIN files f ON f.id = s.file_id").fetchone()[0]
            sug = conn.execute("SELECT COUNT(*), COALESCE(SUM(f.size),0) FROM suggestions s JOIN files f "
                               "ON f.id = s.file_id WHERE s.kind = 'screenshot'").fetchone()
            return {"analyzed": analyzed, "total": total, "suggested": sug[0], "suggested_bytes": sug[1]}
        except Exception:  # noqa: BLE001 - the Overview must never fail because of this card
            return {"analyzed": 0, "total": 0, "suggested": 0, "suggested_bytes": 0}

    # ------------------------------------------------------------------ storage (read-only)
    def storage_report(self, refresh: bool = False) -> dict:
        def go():
            with self._build_lock:
                rep = None if refresh else storage.load(self._ctx)
                if rep is None:
                    rep = storage.build_report(self._ctx)
                    storage.save(self._ctx, rep)
            return {"created_at": rep.created_at,
                    "sections": [{"title": s.title, "path": s.path, "total": s.total,
                                  "rows": [{"path": e.path, "size": e.size, "hint": e.hint or "", "estimated": False}
                                           for e in s.entries]} for s in rep.sections]}
        out = self._read(go)
        for s in out.get("sections", []):
            self._saw(r["path"] for r in s["rows"])
        return out

    def folder(self, path: str) -> dict:
        def go():
            from linis.core import contents

            p = Path(path)
            if not p.is_dir():
                raise GuiError(f"{path} is not a folder (or it no longer exists).")
            head = contents.summarize_folder(str(p), ctx=self._ctx)
            items = contents.list_with_summaries(str(p), ctx=self._ctx, conn=self.conn, limit=300)
            return {"path": str(p), "parent": str(p.parent) if p.parent != p else None,
                    "summary": head.summary, "size": head.size,
                    "items": [{"name": i.name, "path": i.path, "is_dir": i.is_dir, "size": i.size,
                               "summary": i.summary, "can_clean": i.can_clean, "estimated": i.estimated}
                              for i in items]}
        out = self._read(go)
        if "path" in out:
            self._saw([out["path"], *(i["path"] for i in out["items"] if i["is_dir"])])
        return out

    # ------------------------------------------------------------------ icons
    def _saw(self, paths) -> None:
        with self._listed_lock:
            self._listed.update(os.path.normcase(str(p)) for p in paths if p)

    @staticmethod
    def _uri(p: str | None) -> str | None:
        return Path(p).as_uri() if p else None

    def _app_icon(self, a: apps.App) -> str | None:
        display = a.icon
        if not display and a.reg_key and not self._ctx.sandbox:   # a list saved before Linis kept the icon
            display = icons.display_icon_from_registry(a.reg_key)
        src = icons.app_source(display, a.install_location, a.name)
        return self._uri(icons.app_icon(self._ctx, *src)) if src else None

    def icons(self, kind: str, keys: list[str]) -> dict:
        """Real icons for app names (kind "app") or folders Linis listed (kind "folder").
        Returns {"icons": {key: file URI or null}}. Only reads; a missing icon is null."""
        def go():
            if kind not in ("app", "folder"):
                raise GuiError("Unknown icon kind.")
            if not isinstance(keys, list) or len(keys) > ICONS_MAX:
                raise GuiError(f"Ask for at most {ICONS_MAX} icons at once.")
            want = [str(k) for k in keys if isinstance(k, str) and k][:ICONS_MAX]
            out: dict[str, str | None] = {}
            if kind == "app":
                rep = apps.load(self._ctx)
                by = {a.name.lower(): a for a in (rep.apps if rep else [])}
                for k in want:
                    a = by.get(k.lower())
                    out[k] = self._app_icon(a) if a else None
            else:
                with self._listed_lock:
                    listed = set(self._listed)
                for k in want:
                    out[k] = self._uri(icons.folder_icon(self._ctx, k)) if os.path.normcase(k) in listed else None
            return {"icons": out}
        return self._read(go)

    # ------------------------------------------------------------------ apps
    def _report(self, refresh: bool = False) -> apps.AppsReport:
        with self._build_lock:
            rep = None if refresh else apps.load(self._ctx)
            if rep is None or time.time() - rep.created_at > 24 * 3600:
                rep = apps.build_report(self._ctx)
                apps.save(self._ctx, rep)
            return rep

    def _app(self, name: str) -> tuple[apps.AppsReport, apps.App]:
        rep = self._report()
        found = apps.find(rep, name)
        exact = [a for a in found if a.name.lower() == str(name).lower()]
        pick = exact or found
        if len(pick) != 1:
            raise GuiError(f"No single installed app matches {name!r}." if not pick else
                           "Several apps match: " + ", ".join(a.name for a in pick[:6]))
        return rep, pick[0]

    def apps_list(self, refresh: bool = False) -> dict:
        def go():
            rep = self._report(refresh)
            return {"measured_at": rep.created_at, "total": sum(a.total for a in rep.apps),
                    "apps": [{"name": a.name, "publisher": a.publisher, "version": a.version, "total": a.total,
                              "program": a.install_size, "data": a.data_size, "last_active": a.last_active,
                              "protected": a.protected, "hint": a.hint, "can_uninstall": a.can_uninstall,
                              **self._flags(a)}
                             for a in rep.apps]}
        return self._read(go)

    @staticmethod
    def _flags(a: apps.App) -> dict:
        """dev_tool: removable only after the user types its exact name. hard_block: never removable.
        can_force: Force remove may be offered (only after the official uninstaller failed)."""
        block = apps.hard_block(a)
        return {"dev_tool": apps.is_dev_tool(a), "hard_block": block, "can_force": block is None,
                "has_uninstaller": bool(a.uninstall)}

    @staticmethod
    def _lo(items) -> list[dict]:
        return [{"path": lo.path, "size": lo.size, "ok": lo.ok, "reason": lo.reason} for lo in items]

    def app_plan(self, name: str) -> dict:
        def go():
            rep, a = self._app(name)
            targets = apps.removal_targets(self._ctx, a, report=rep)
            cache = apps.removal_targets(self._ctx, a, cache_only=True, report=rep)
            return {"name": a.name, "publisher": a.publisher, "version": a.version,
                    "total": a.total, "program": a.install_size, "data": a.data_size,
                    "protected": a.protected, "hint": a.hint, "can_uninstall": a.can_uninstall,
                    "install_location": a.install_location,
                    "work": [{"path": w, "size": s} for lo in targets if lo.ok for w, s in lo.work],
                    "targets": self._lo(targets), "cache": self._lo(cache),
                    "cache_total": sum(c.size for c in cache if c.ok),
                    "running": [exe for _, exe in apps.running_in(apps.app_folders(a))],
                    **self._flags(a)}
        return self._read(go)

    def app_is_installed(self, name: str) -> dict:
        return self._read(lambda: {"installed": apps.still_installed(self._ctx, name)})

    def app_uninstall(self, name: str, typed_name: str = "") -> dict:
        def go():
            _, a = self._app(name)
            block = apps.hard_block(a)
            if block:
                raise GuiError(f"Linis won't uninstall {a.name}: {block}.")
            dev = apps.is_dev_tool(a)
            if dev and str(typed_name or "").strip() != a.name:
                raise GuiError(f"Linis won't uninstall {a.name} unless you type its exact name ({a.name}): "
                               "it's a programming tool, and your code projects may stop working. "
                               "Nothing was changed.")
            if a.protected and not dev:
                raise GuiError(f"Linis won't uninstall {a.name}: {a.protected}.")
            if not apps.still_installed(self._ctx, a.name):
                raise GuiError(f"Windows no longer lists {a.name} under that exact name (it may have updated). "
                               "Nothing was changed. Refresh the app list and try again.")
            audit.log(self._ctx, "gui_uninstall", app=a.name, dev_tool=dev)
            res = apps.uninstall(self._ctx, a, allow_dev_tool=dev, **self._uninstall_kwargs)
            return {"started": res.started, "gone": res.gone, "message": res.message}
        return self._run(go)

    # ------------------------------------------------------------------ force remove
    # Never the first choice: the page offers it only after the app's own uninstaller
    # failed, didn't start, or left the app installed. force_remove re-checks everything.
    @staticmethod
    def _force():
        from linis.core import force_remove

        return force_remove

    @staticmethod
    def _pairs(items) -> list[dict]:
        return [{"path": str(p), "size": int(s or 0)} for p, s in (items or [])]

    def force_plan(self, name: str) -> dict:
        def go():
            fr = self._force()
            rep, a = self._app(name)
            fp = fr.plan(self._ctx, a, report=rep)
            return {"name": a.name, "app": fp.app, "program_folder": fp.program_folder,
                    "items": [{"path": i.path, "size": int(i.size or 0), "kind": i.kind, "ok": bool(i.ok),
                               "reason": i.reason or ""} for i in fp.items],
                    "work": self._pairs(fp.work), "registry_key": fp.registry_key,
                    "running": [os.path.basename(str(r)) or str(r) for r in (fp.running or [])],
                    "needs_admin": bool(fp.needs_admin), "blocked": fp.blocked,
                    "typed_name_required": bool(fp.typed_name_required), "total": int(fp.total or 0),
                    "too_big": self._pairs(fp.too_big), "free_now": self._free(), **self._flags(a)}
        return self._read(go)

    def force_remove(self, name: str, typed_name: str = "", confirm: str = "") -> dict:
        def go():
            fr = self._force()
            rep, a = self._app(name)
            block = apps.hard_block(a)                       # checked here too, whatever the page sent
            if block:
                raise GuiError(f"Linis won't remove {a.name}, not even by force: {block}.")
            typed = str(typed_name or "").strip()
            if apps.is_dev_tool(a) and typed != a.name:
                raise GuiError(f"Type {a.name} exactly to force remove it (it's a programming tool; your code "
                               "projects may stop working). Nothing was changed.")
            procs = apps.running_in(apps.app_folders(a))
            if procs:
                raise GuiError(f"{a.name} is running ({', '.join(os.path.basename(e) for _, e in procs[:5])}). "
                               "Close it first. Nothing was changed.")
            before = self._free()
            audit.log(self._ctx, "gui_force_remove", app=a.name)
            try:
                res = fr.run(self._ctx, self.conn, a, typed_name=typed,
                             confirm_delete=str(confirm or "").strip().lower() == CONFIRM_WORD,
                             report=rep, **self._force_kwargs)
            except fr.ForceRefused as e:
                raise GuiError(str(e)) from None
            if not res.cancelled and not apps.still_installed(self._ctx, a.name):
                cached = apps.load(self._ctx)                # drop it from the saved list (no full re-measure)
                if cached is not None:
                    cached.apps = [x for x in cached.apps if x.name != a.name]
                    apps.save(self._ctx, cached)
            return {"batch_id": res.batch_id, "moved": self._pairs(res.moved),
                    "permanent": self._pairs(res.permanent),
                    "skipped": [{"path": str(p), "reason": str(r)} for p, r in (res.skipped or [])],
                    "registry_removed": bool(res.registry_removed), "cancelled": bool(res.cancelled),
                    "message": res.message, "moved_bytes": sum(int(s or 0) for _, s in (res.moved or [])),
                    "free_before": before, "free_after": self._free()}
        return self._run(go)

    def _leftover_items(self, name: str, mode: str) -> tuple[apps.App, list[tuple[str, int]], list[apps.Leftover]]:
        if mode not in ("all", "keep_work", "cache"):
            raise GuiError("Unknown mode.")
        rep, a = self._app(name)
        if mode == "cache":
            if a.protected and "no uninstaller" not in a.protected:
                raise GuiError(f"Linis won't touch {a.name}: {a.protected}.")
            running = apps.running_in(apps.app_folders(a))
            if running:
                raise GuiError(f"{a.name} is running ({os.path.basename(running[0][1])}). Close it first.")
            targets = apps.removal_targets(self._ctx, a, cache_only=True, report=rep)
            items = [(lo.path, lo.size) for lo in targets if lo.ok and os.path.exists(lo.path)]
        else:
            if apps.still_installed(self._ctx, a.name):
                raise GuiError(f"{a.name} is still installed. Leftovers are only removed after its uninstaller "
                               "has finished.")
            from linis.cli.app_removal import _leftover_paths   # same selection as the CLI

            targets = apps.removal_targets(self._ctx, a, report=rep)
            items = _leftover_paths(targets, mode)
        return a, items, targets

    def leftovers(self, name: str, mode: str) -> dict:
        def go():
            a, items, targets = self._leftover_items(name, mode)
            running = [exe for _, exe in apps.running_in([p for p, _ in items])] if items else []
            drive = self._drive()
            cap = recyclebin.capacity(drive)
            too_big = [(p, s) for p, s in items if cap.nuke_on_delete or s > cap.max_bytes]
            fits = sum(s for p, s in items if (p, s) not in too_big)
            return {"items": [{"path": p, "size": s} for p, s in items], "total": sum(s for _, s in items),
                    "too_big": [{"path": p, "size": s} for p, s in too_big],
                    "evict_bytes": recyclebin.eviction_bytes(drive, fits) if fits else 0,
                    "bin_off": cap.nuke_on_delete, "running": running,
                    "kept": [{"path": lo.path, "reason": lo.reason} for lo in targets if not lo.ok]}
        return self._read(go)

    def move_leftovers(self, name: str, mode: str, confirm: str = "") -> dict:
        def go():
            a, items, _ = self._leftover_items(name, mode)      # every check again, server side
            if not items:
                raise GuiError("Nothing left to move.")
            running = apps.running_in([p for p, _ in items])
            if running:
                raise GuiError("Close these first: " + ", ".join(os.path.basename(e) for _, e in running[:5]))
            cap = recyclebin.capacity(self._drive())
            too_big = {p for p, s in items if cap.nuke_on_delete or s > cap.max_bytes}
            allow = too_big if str(confirm).strip().lower() == CONFIRM_WORD else set()
            todo = [(p, s) for p, s in items if p not in too_big or p in allow]
            before = self._free()
            label = f"{a.name} {'cache' if mode == 'cache' else 'leftovers'}"
            res = cleanup.recycle_paths(self._ctx, self.conn, todo, label=label, allow_permanent=allow)
            skipped = [{"path": p, "reason": r} for p, r in res.skipped]
            skipped += [{"path": p, "reason": "too big for the Recycle Bin (not confirmed)"}
                        for p in sorted(too_big - allow)]
            return {"batch_id": res.batch_id, "moved": [{"path": p, "size": s} for p, s in res.moved],
                    "permanent": [{"path": p, "size": s} for p, s in res.permanent], "skipped": skipped,
                    "moved_bytes": sum(s for _, s in res.moved), "free_before": before, "free_after": self._free()}
        return self._run(go)

    # ------------------------------------------------------------------ recycle bin
    def bin_list(self) -> dict:
        return self._read(lambda: {"batches": [{"id": b["id"], "label": b.get("label"), "started_at": b["started_at"],
                                               "items": b.get("items"), "bytes": b.get("bytes", 0)}
                                              for b in cleanup.kept_in_bin(self.conn)]})

    def bin_purge(self, batch_id: int, confirm: str = "") -> dict:
        def go():
            if str(confirm).strip().lower() != CONFIRM_WORD:
                raise GuiError("Type delete to confirm. Nothing was deleted.")
            ids = {b["id"] for b in cleanup.kept_in_bin(self.conn)}
            if int(batch_id) not in ids:
                raise GuiError("That batch isn't in the Recycle Bin any more.")
            pr = cleanup.purge_batch(self._ctx, self.conn, int(batch_id))
            return {"purged": [list(x) for x in pr.purged], "missing": list(pr.missing),
                    "failed": [list(x) if isinstance(x, (list, tuple)) else x for x in pr.failed],
                    "bytes_freed": pr.bytes_freed}
        return self._run(go)

    def open_target(self, target: str) -> dict:
        def go():
            t = str(target or "")
            if not (t.startswith(OPEN_OK_PREFIX) or t in OPEN_OK_EXACT or (os.path.isabs(t) and os.path.isdir(t))):
                raise GuiError("Linis only opens Settings pages, the Recycle Bin or a folder.")
            self._opener(t)
            return {"ok": True}
        return self._read(go)

    # ------------------------------------------------------------------ review & clean
    def suggestions(self, min_confidence: str = "low") -> dict:
        def go():
            marks = {r["file_id"]: bool(r["checked"]) for r in self.conn.execute("SELECT file_id, checked FROM marks")}
            out = []
            for s in evidence.load(self.conn, min_confidence=min_confidence):
                reasons = s.get("reasons")
                if isinstance(reasons, str):
                    import json

                    try:
                        reasons = json.loads(reasons)
                    except ValueError:
                        reasons = [reasons]
                out.append({"id": s["file_id"], "name": s["name"], "path": s["path"], "size": s["size"],
                            "confidence": s["confidence"], "summary": s.get("summary") or "",
                            "reasons": [str(r) for r in (reasons or [])],
                            "marked": s["file_id"] in marks, "checked": marks.get(s["file_id"], False)})
            out.sort(key=lambda x: ({"high": 0, "medium": 1}.get(x["confidence"], 2), -x["size"]))
            return {"items": out}
        return self._read(go)

    @staticmethod
    def _mark_out(r: cleanup.MarkResult) -> dict:
        return {"marked": list(r.marked), "refused": [{"id": i, "reasons": v} for i, v in r.refused.items()],
                "warnings": [{"id": i, "reasons": v} for i, v in r.warnings.items()], "needs_override": []}

    def mark(self, ids: list[int]) -> dict:
        return self._run(lambda: self._mark_out(cleanup.mark(self._ctx, self.conn, [int(i) for i in ids],
                                                             source="gui")))

    def confirm_override(self, ids: list[int]) -> dict:
        def go():
            if self._agent is not None and getattr(self._agent, "pending_overrides", None):
                return self._mark_out(self._agent.confirm_override([int(i) for i in ids]))
            return self._mark_out(cleanup.mark(self._ctx, self.conn, [int(i) for i in ids], source="gui_override"))
        return self._run(go, self._chat_pool)

    def unmark(self, ids: list[int]) -> dict:
        return self._run(lambda: {"ok": True, "count": cleanup.unmark(self._ctx, self.conn, [int(i) for i in ids])})

    def set_checked(self, file_id: int, checked: bool) -> dict:
        def go():
            cleanup.set_checked(self._ctx, self.conn, int(file_id), bool(checked))
            return {"ok": True}
        return self._run(go)

    def quick(self) -> dict:
        def go():
            r = cleanup.quick(self._ctx, self.conn)
            size = 0
            if r.ticked:
                q = ",".join("?" * len(r.ticked))
                size = self.conn.execute(f"SELECT COALESCE(SUM(size),0) FROM files WHERE id IN ({q})",
                                         r.ticked).fetchone()[0]
            return {"marked": len(r.ticked), "listed": len(r.listed), "bytes": size}
        return self._run(go)

    def clean_preview(self) -> dict:
        def go():
            plan = cleanup.plan_clean(self._ctx, self.conn)
            items = [{"id": i.file_id, "path": i.path, "size": i.size, "reason": None} for i in plan.items]
            items += [{"id": i.file_id, "path": i.path, "size": i.size, "reason": i.reason} for i in plan.dropped]
            return {"items": items, "total": plan.total, "big_batch": plan.big_batch}
        return self._run(go)

    def clean(self, confirm: bool = False) -> dict:
        def go():
            if confirm is not True:
                raise GuiError("Cleaning needs your confirmation. Nothing was moved.")
            plan = cleanup.plan_clean(self._ctx, self.conn)
            if not plan.items:
                raise GuiError("Nothing is ticked (or nothing passed the safety re-check).")
            res = cleanup.execute_clean(self._ctx, self.conn, plan)
            return {"batch_id": res.batch_id, "recycled": len(res.recycled), "bytes": res.total,
                    "skipped": [{"path": i.path, "reason": i.reason} for i in res.skipped], "error": res.error}
        return self._run(go)

    def undo(self, batch_id: int | None = None) -> dict:
        def go():
            if batch_id and self.conn.execute("SELECT 1 FROM batches WHERE id = ?", (int(batch_id),)).fetchone() is None:
                raise GuiError(f"There is no cleanup #{int(batch_id)}.")
            res = cleanup.undo(self._ctx, self.conn, int(batch_id) if batch_id else None)
            if res.batch_id is None:
                raise GuiError("Nothing to undo.")
            row = self.conn.execute("SELECT label FROM batches WHERE id = ?", (res.batch_id,)).fetchone()
            return {"batch_id": res.batch_id, "label": row["label"] if row else None,
                    "restored": [list(x) for x in res.restored], "failed": [list(x) for x in res.failed]}
        return self._run(go)

    def history(self) -> dict:
        def go():
            from linis.core import autoclean

            if not self._temp_busy():
                autoclean.close_interrupted(self._ctx, self.conn)
            out = []
            for b in cleanup.history(self.conn):
                out.append({"id": b["id"], "label": b.get("label"), "started_at": b.get("started_at"),
                            "status": b.get("status"), "recycled": b.get("recycled", 0), "in_bin": b.get("in_bin", 0),
                            "restored": b.get("restored", 0), # emptied from the bin later + deleted outright (temp files)
                            "purged": b.get("purged", 0) + b.get("deleted_permanently", 0),
                            "total_bytes": b.get("total_bytes") or 0})
            return {"batches": out}
        return self._read(go)

    def scan(self) -> dict:
        def go():
            from linis.core import project_guard

            if self._sc_running():
                raise GuiError("Screenshots are being analyzed. Scan again when that has finished (or press Cancel).")
            res = scanner.scan(self._ctx, self.conn)
            project_guard.run(self._ctx, self.conn, res.scan_id)
            sugg = evidence.refresh(self._ctx, self.conn)
            return {"files": res.files_seen, "seconds": res.seconds, "suggestions": len(sugg)}
        return self._run(go)

    # ------------------------------------------------------------------ screenshots
    # Analysis is read-only on the pictures and only *suggests*; ticking uses mark/unmark,
    # cleaning is the normal Clean -> Recycle Bin -> Undo flow. OCR text never leaves Python.
    @staticmethod
    def _sc_blank() -> dict:
        return {"running": False, "i": 0, "n": 0, "current_name": "", "done": False, "message": "",
                "cancelled": False, "error": None, "text_only": False, "started_at": None,
                "result": None}

    def _sc_running(self) -> bool:
        with self._sc_lock:
            return bool(self._sc["running"])

    def _sc_set(self, **kw) -> None:
        with self._sc_lock:
            self._sc.update(kw)

    # ------------------------------------------------------------------ window look (theme, mascot place)
    @staticmethod
    def _clean_prefs(prefs: Any) -> dict:
        """Keep only what the page may store: ``theme`` (green or mono) and ``mascot`` = ``{x, y}``, fractions 0..1, ``quick_chat_seen`` (the first-run hint was shown) and ``screens_auto`` (analyze new screenshots by themselves)."""
        out: dict = {}
        if isinstance(prefs, dict) and prefs.get("theme") in ("green", "mono"):
            out["theme"] = prefs["theme"]
        if isinstance(prefs, dict) and prefs.get("quick_chat_seen") is True:
            out["quick_chat_seen"] = True
        if isinstance(prefs, dict) and isinstance(prefs.get("screens_auto"), bool):
            out["screens_auto"] = prefs["screens_auto"]
        m = prefs.get("mascot") if isinstance(prefs, dict) else None
        if isinstance(m, dict):
            try:
                x, y = float(m["x"]), float(m["y"])
            except (KeyError, TypeError, ValueError):
                return out
            if 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0:
                out["mascot"] = {"x": round(x, 4), "y": round(y, 4)}
        return out

    def ui_prefs(self) -> dict:
        """The window's saved look settings, or ``{}``. A missing or broken file is ``{}``."""
        try:
            data = json.loads((self._ctx.data_dir / UI_PREFS_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return self._clean_prefs(data)

    def ui_prefs_set(self, prefs: Any) -> dict:
        """Merge ``prefs`` into the saved settings. Unknown keys and bad values are dropped."""
        new = self._clean_prefs(prefs)
        if not new:
            return {"error": "Nothing to save."}
        try:
            with _UI_PREFS_LOCK:          # the window may call from several threads at once
                merged = {**self.ui_prefs(), **new}
                self._ctx.data_dir.mkdir(parents=True, exist_ok=True)
                tmp = self._ctx.data_dir / (UI_PREFS_FILE + ".tmp")
                tmp.write_text(json.dumps(merged), encoding="utf-8")
                os.replace(tmp, self._ctx.data_dir / UI_PREFS_FILE)
        except OSError as e:
            return {"error": f"Couldn't save the window settings ({type(e).__name__})."}
        return merged

    # ------------------------------------------------------------------ setup / start with Windows
    def setup_check(self) -> dict:
        """What the optional AI parts need (Ollama, models, OCR), with the exact command to fix each.
        Read-only: nothing is downloaded."""
        def go():
            from linis.core import setup_check

            return setup_check.check(self.conn, **self._setup_kwargs)
        return self._read(go)

    def startup_status(self) -> dict:
        def go():
            from linis.core import startup

            s = startup.status(self._ctx, reg=self._startup_reg)
            return {"enabled": s.enabled, "current": s.current, "note": s.note}
        return self._read(go)

    def startup_set(self, on: bool) -> dict:
        """Start with Windows on/off: the tray icon that watches Downloads and only notifies (S18)."""
        on = on is True or str(on).lower() == "true"

        def go():
            from linis.core import startup

            s = startup.set_enabled(self._ctx, on, reg=self._startup_reg)
            return {"enabled": s.enabled, "current": s.current, "note": s.note}
        return self._run(go)

    def screens_status(self) -> dict:
        def go():
            from linis.core import screens

            st = screens.status(self._ctx, self.conn)
            if self._screens_kwargs.get("model"):
                st["vision_model"] = self._screens_kwargs["model"]
            st["running"] = self._sc_running()
            st["tags"] = list(screens.TAGS)
            st["auto"] = self.ui_prefs().get("screens_auto", True)
            return st
        return self._read(go)

    def screens_start(self, text_only: bool = False) -> dict:
        text_only = text_only is True or str(text_only).lower() == "true"
        with self._sc_lock:
            if self._sc["running"]:
                return {"error": "Screenshots are already being analyzed. Wait for it to finish, or press Cancel."}
            self._sc_cancel.clear()
            self._sc = self._sc_blank()
            self._sc.update(running=True, text_only=text_only, started_at=time.time())
            t = threading.Thread(target=self._screens_job, args=(text_only,), name="linis-screens", daemon=True)
            self._sc_thread = t
        t.start()
        return {"started": True, "text_only": text_only}

    def _screens_job(self, text_only: bool) -> None:
        from linis.core import screens

        conn = None
        try:
            conn = db.open_db(self._ctx)              # its own connection: never the worker thread's

            def progress(i: int, n: int, path: str) -> None:
                self._sc_set(i=i, n=n, current_name=os.path.basename(str(path)))

            res = screens.analyze(self._ctx, conn, vision=not text_only, progress=progress,
                                  cancel=self._sc_cancel.is_set, **self._screens_kwargs)
            self._sc_set(running=False, done=True, message=res.message, cancelled=bool(res.cancelled),
                         result={"analyzed": res.done, "skipped": res.skipped, "failed": len(res.failed),
                                 "seconds": res.seconds, "vision_model": res.vision_model, "ocr": res.ocr})
        except Exception as e:  # noqa: BLE001 - report in plain words, never crash the window
            audit.log(self._ctx, "gui_error", where="screens", error=type(e).__name__,
                      detail=traceback.format_exc()[-800:])
            self._sc_set(running=False, done=True, cancelled=self._sc_cancel.is_set(),
                         error=f"The analysis stopped ({type(e).__name__}). Nothing was changed.")
        finally:
            if conn is not None:
                conn.close()

    def screens_auto(self) -> dict:
        """Find new screenshots in the Screenshots folder (no full scan) and, unless the user turned
        automatic analysis off, analyze them in the background. Reading only: nothing is ticked or moved."""
        if self._sc_running():
            return {"found": 0, "pending": 0, "started": False, "running": True}

        def go():
            from linis.core import screens

            return screens.find_new(self._ctx, self.conn)
        r = self._run(go)
        if "error" in r:
            return r
        r = {**r, "started": False, "running": False, "auto": self.ui_prefs().get("screens_auto", True)}
        if r["pending"] and r["auto"]:
            s = self.screens_start(False)
            r["started"] = bool(s.get("started"))
            r["running"] = r["started"] or "already" in str(s.get("error", ""))
        return r

    def screens_progress(self) -> dict:
        with self._sc_lock:
            out = {k: self._sc[k] for k in ("running", "i", "n", "current_name", "done", "message",
                                             "cancelled", "error", "text_only", "started_at")}
            out["result"] = dict(self._sc["result"]) if self._sc["result"] else None
            return out

    def screens_cancel(self) -> dict:
        running = self._sc_running()
        if running:
            self._sc_cancel.set()
        return {"ok": True, "running": running}

    def _screen_suggestions(self) -> dict[int, dict]:
        rows = self.conn.execute(
            """SELECT s.file_id, s.confidence, s.reasons, s.keeper_id, k.name AS keeper_name
               FROM suggestions s LEFT JOIN files k ON k.id = s.keeper_id
               WHERE s.kind = 'screenshot'""").fetchall()
        out = {}
        for r in rows:
            try:
                reasons = json.loads(r["reasons"] or "[]")
            except ValueError:
                reasons = [r["reasons"]]
            if not isinstance(reasons, list):
                reasons = [reasons]
            out[r["file_id"]] = {"confidence": r["confidence"], "reasons": [str(x) for x in reasons],
                                 "keeper_name": r["keeper_name"]}
        return out

    def screens_list(self, tag: str | None = None, query: str = "") -> dict:
        def go():
            from linis.core import screens

            q = str(query or "").strip()[:200]
            t = str(tag).strip().lower() if tag else None
            if t and t not in screens.TAGS and t not in SCREEN_PSEUDO_TAGS:
                raise GuiError(f"Unknown tag {tag!r}.")
            infos = screens.search(self.conn, q, limit=5000) if q else screens.listing(self.conn)
            sugg = self._screen_suggestions()
            if t == "suggested":
                infos = [i for i in infos if i.file_id in sugg]
            elif t == "kept":
                infos = [i for i in infos if i.kept_reason]
            elif t:
                infos = [i for i in infos if t in i.tags]
            marks = {r["file_id"]: bool(r["checked"]) for r in self.conn.execute("SELECT file_id, checked FROM marks")}
            items = []
            for n, i in enumerate(infos):
                thumb = None
                if n < THUMBS_MAX:
                    p = screens.thumbnail(self._ctx, i)
                    thumb = Path(p).as_uri() if p else None
                sg = None if i.kept_reason else sugg.get(i.file_id)
                items.append({"id": i.file_id, "name": i.name, "size": i.size, "mtime": i.mtime,
                              "caption": i.caption, "tags": list(i.tags), "kept_reason": i.kept_reason,
                              "width": i.width, "height": i.height, "blank": i.blank,
                              "folder": str(Path(i.path).parent),
                              "suggestion": sg, "marked": i.file_id in marks,
                              "checked": marks.get(i.file_id, False), "thumb": thumb})
            tk = self.conn.execute(
                """SELECT COUNT(*), COALESCE(SUM(f.size),0) FROM marks m JOIN screens s ON s.file_id = m.file_id
                   JOIN files f ON f.id = m.file_id WHERE m.checked = 1""").fetchone()
            return {"items": items, "count": len(items), "query": q, "tag": t,
                    "ticked": {"count": tk[0], "bytes": tk[1]}}
        return self._read(go)

    def screens_forget(self, confirm: str = "") -> dict:
        def go():
            from linis.core import screens

            if str(confirm or "").strip().lower() != FORGET_WORD:
                raise GuiError("Type forget to confirm. Nothing was erased.")
            if self._sc_running():
                raise GuiError("Screenshots are being analyzed. Cancel that first. Nothing was erased.")
            n = screens.forget(self._ctx, self.conn)
            evidence.refresh(self._ctx, self.conn)      # drop the screenshot suggestions too
            return {"forgotten": n}
        return self._run(go)

    def _screen_ids(self, ids) -> list[int]:
        """Ids the page picked, kept only if they are screenshots Linis knows (the page never sends paths)."""
        try:
            want = sorted({int(i) for i in (ids or [])})
        except (TypeError, ValueError):
            raise GuiError("Those screenshots couldn't be read. Nothing was changed.")
        if not want:
            raise GuiError("No screenshot is selected.")
        if len(want) > 5000:
            raise GuiError("Too many screenshots at once. Select fewer.")
        known = set()
        for n in range(0, len(want), 500):
            chunk = want[n:n + 500]
            known.update(r[0] for r in self.conn.execute(
                f"SELECT file_id FROM screens WHERE file_id IN ({','.join('?' * len(chunk))})", chunk))
        if known != set(want):
            raise GuiError("One of those isn't a screenshot Linis knows. Scan again. Nothing was changed.")
        return want

    def screens_delete_preview(self, ids: list[int]) -> dict:
        def go():
            plan = cleanup.plan_clean(self._ctx, self.conn, only=self._screen_ids(ids))
            items = [{"id": i.file_id, "path": i.path, "size": i.size, "reason": None} for i in plan.items]
            items += [{"id": i.file_id, "path": i.path, "size": i.size, "reason": i.reason} for i in plan.dropped]
            return {"items": items, "total": plan.total, "big_batch": plan.big_batch}
        return self._run(go)

    def screens_delete(self, ids: list[int], confirm: bool = False) -> dict:
        """Move just these screenshots to the Recycle Bin (Undo brings them back). Ticks elsewhere stay as they are."""
        def go():
            if confirm is not True:
                raise GuiError("Deleting needs your confirmation. Nothing was moved.")
            if self._sc_running():
                raise GuiError("Screenshots are being analyzed. Cancel that first. Nothing was moved.")
            plan = cleanup.plan_clean(self._ctx, self.conn, only=self._screen_ids(ids))
            if not plan.items:
                raise GuiError("None of those can be moved right now. Nothing was moved.")
            n = len(plan.items)
            res = cleanup.execute_clean(self._ctx, self.conn, plan,
                                        label=f"Screenshots: {n} file{'' if n == 1 else 's'}")
            return {"batch_id": res.batch_id, "recycled": len(res.recycled), "bytes": res.total,
                    "skipped": [{"path": i.path, "reason": i.reason} for i in res.skipped], "error": res.error}
        return self._run(go)

    # ------------------------------------------------------------------ assistant
    def _chat_reply(self, text: str, on_token: Callable[[str], None] | None = None) -> dict:
        def go():
            from linis.core.agent import Agent

            if self._agent is None:
                self._agent = Agent(self._ctx, self.conn)
            r = self._agent.ask(str(text)[:2000], **({"on_token": on_token} if on_token else {}))
            pa = getattr(r, "pending_action", None)
            out = {"text": r.text,
                   "tables": [{"title": t.title, "columns": list(t.columns), "rows": [[str(c) for c in row]
                                                                                    for row in t.rows]}
                              for t in (r.tables or [])],
                   "pending_action": ({"kind": pa.kind, "app": pa.app, "target": pa.target, "summary": pa.summary,
                                       "needs_typed_name": bool(getattr(pa, "needs_typed_name", False)),
                                       "options": self._json_safe(getattr(pa, "options", None) or {})}
                                      if pa is not None else None),
                   "overrides": [dict(o) for o in (r.pending_overrides or [])],
                   "model": r.model, "pending_clean": bool(r.pending_clean), "pending_undo": r.pending_undo}
            self._agent.clear_pending()       # the page asks the human; nothing stays armed here
            return out
        return self._run(go, self._chat_pool)

    def chat(self, text: str) -> dict:
        return self._chat_reply(text)

    def chat_start(self, text: str) -> dict:
        """Like chat, but returns at once; chat_progress() shows the answer as it's written."""
        with self._ch_lock:
            if self._ch["running"]:
                return {"error": "Still answering the last message."}
            self._ch = {"running": True, "text": "", "reply": None}

        def on_token(piece: str) -> None:
            with self._ch_lock:
                self._ch["text"] += piece

        def job():
            reply = self._chat_reply(text, on_token)
            with self._ch_lock:
                self._ch.update(running=False, reply=reply)

        threading.Thread(target=job, name="linis-chat-job", daemon=True).start()
        return {"started": True}

    def chat_progress(self) -> dict:
        with self._ch_lock:
            partial = self._ch["text"].lstrip()
            if partial.startswith(("{", "<", "```")):        # a tool call being written, not an answer
                partial = ""
            return {"running": self._ch["running"], "partial": partial, "reply": self._ch["reply"]}

    def chat_warm(self) -> dict:
        """Load the chat model while the user is still typing."""
        def warm():
            from linis.core import llm

            url = llm.ensure_local(db.get_setting(self.conn, "ollama_url"))
            llm.warm(url, llm.resolve_model(url, db.get_setting(self.conn, "ollama_model")))

        self._background("warm", warm)
        return {"ok": True}

    @staticmethod
    def _json_safe(v):
        """Plain JSON values only (pending-action options come from the assistant)."""
        try:
            return json.loads(json.dumps(v, default=str))
        except (TypeError, ValueError):
            return {}

    # ------------------------------------------------------------------ old temp files (PRD S24)
    # The page sends item ids from the CURRENT plan and a destination word, never paths (S20).
    # temp_clean re-checks every item right before deleting it; autoclean's lock keeps the
    # window's Clean up and the weekly run from overlapping.
    @staticmethod
    def _ts_blank() -> dict:
        return {"running": False, "i": 0, "n": 0, "current_name": "", "done": False, "cancelled": False,
                "error": None, "started_at": None, "result": None}

    @staticmethod
    def _tc_blank() -> dict:
        return {"running": False, "i": 0, "n": 0, "current_name": "", "overflow": None, "done": False,
                "error": None, "started_at": None, "result": None, "checking": False}

    def _ts_set(self, **kw) -> None:
        with self._t_lock:
            self._ts.update(kw)

    def _tc_set(self, **kw) -> None:
        with self._t_lock:
            self._tc.update(kw)

    def _temp_busy(self) -> str | None:
        with self._t_lock:
            if self._ts["running"]:
                return "Temporary files are being scanned. Wait for it to finish, or press Cancel."
            if self._tc["running"]:
                return "Temporary files are being cleaned. Wait for it to finish, or press Cancel."
        return None

    def temp_scan_start(self, days=None, include_windows=None) -> dict:
        from linis.core import temp_clean

        if days is not None:
            try:
                if isinstance(days, bool):
                    raise ValueError
                days = int(days)
            except (TypeError, ValueError):
                return {"error": "Pick 1, 3, 7 or 30 days, or everything not in use."}
            if days not in temp_clean.DAY_CHOICES:
                return {"error": "Pick 1, 3, 7 or 30 days, or everything not in use."}
        win = None if include_windows is None else _yes(include_windows)
        busy = self._temp_busy()
        if busy:
            return {"error": busy}
        with self._t_lock:
            self._ts_cancel.clear()
            self._ts = self._ts_blank()
            self._ts.update(running=True, started_at=time.time())
            t = threading.Thread(target=self._temp_scan_job, args=(days, win), name="linis-temp-scan", daemon=True)
            self._ts_thread = t
        t.start()
        return {"started": True, "days": days}

    def _temp_scan_job(self, days, include_windows) -> None:
        from linis.core import temp_clean

        conn = None
        try:
            conn = db.open_db(self._ctx)

            def progress(i: int, n: int, name: str) -> None:
                self._ts_set(i=i, n=n, current_name=os.path.basename(str(name))[:160])

            p = temp_clean.plan(self._ctx, conn, days=days, include_windows=include_windows, progress=progress,
                                cancel=self._ts_cancel.is_set, **_accepts(temp_clean.plan, self._temp_kwargs))
            if not p.cancelled:                       # a half-finished scan never replaces the last full one
                temp_clean.save(self._ctx, p)
                with self._t_lock:
                    self._t_plan, self._t_plan_earlier = p, False
            self._ts_set(running=False, done=True, cancelled=bool(p.cancelled),
                         result={"items": len(p.items), "old_bytes": p.old_bytes, "seconds": p.seconds})
        except Exception as e:  # noqa: BLE001 - plain words, never crash the window
            audit.log(self._ctx, "gui_error", where="temp_scan", error=type(e).__name__,
                      detail=traceback.format_exc()[-800:])
            self._ts_set(running=False, done=True, cancelled=self._ts_cancel.is_set(),
                         error=f"The scan stopped ({type(e).__name__}). Nothing was changed.")
        finally:
            if conn is not None:
                conn.close()

    def temp_scan_progress(self) -> dict:
        with self._t_lock:
            out = {k: self._ts[k] for k in ("running", "i", "n", "current_name", "done", "cancelled", "error",
                                             "started_at")}
            out["result"] = dict(self._ts["result"]) if self._ts["result"] else None
            return out

    def temp_scan_cancel(self) -> dict:
        with self._t_lock:
            running = bool(self._ts["running"])
        if running:
            self._ts_cancel.set()
        return {"ok": True, "running": running}

    def _current_plan(self):
        """The plan the page sees: this session's scan, else the one saved by an earlier one."""
        from linis.core import temp_clean

        with self._t_lock:
            if self._t_plan is not None:
                return self._t_plan, self._t_plan_earlier
        p = temp_clean.load(self._ctx)
        if p is None:
            return None, False
        with self._t_lock:
            if self._t_plan is None:
                self._t_plan, self._t_plan_earlier = p, True
            return self._t_plan, self._t_plan_earlier

    @staticmethod
    def _rel(path: str, root: str) -> str:
        try:
            return os.path.relpath(path, root)
        except ValueError:
            return os.path.basename(path)

    def _plan_out(self, p, earlier: bool) -> dict:
        items = sorted(p.items, key=lambda it: (-it.size, it.id))
        shown = items[:TEMP_PAGE_ROWS]
        rest = items[TEMP_PAGE_ROWS:]
        roots = list(p.roots)

        def root_ix(r: str) -> int:
            return roots.index(r) if r in roots else 0
        return {
            "has_plan": True, "earlier": bool(earlier), "created_at": p.created_at, "days": p.days,
            "cutoff": p.cutoff, "roots": roots, "seconds": p.seconds, "cancelled": bool(p.cancelled),
            "totals": {"total_bytes": p.total_bytes, "total_files": p.total_files, "old_bytes": p.old_bytes,
                       "new_bytes": p.new_bytes, "in_use_bytes": p.in_use_bytes, "never_bytes": p.never_bytes,
                       "items": len(p.items), "links": p.links, "errors": p.errors, "truncated": p.truncated},
            "sources": [{"name": s.name, "owner": s.owner, "size": s.size, "old_bytes": s.old_bytes, "items": s.items}
                        for s in sorted(p.sources, key=lambda s: (-s.old_bytes, -s.size)) if s.old_bytes][:TEMP_SOURCES],
            "items": [{"id": it.id, "name": self._rel(it.path, it.root), "top": it.top, "root": root_ix(it.root),
                       "owner": it.owner, "size": it.size, "files": it.files, "newest": it.newest,
                       "is_dir": bool(it.is_dir)} for it in shown],
            "more": len(rest), "more_bytes": sum(it.size for it in rest), "more_ids": [it.id for it in rest],
            "in_use": [{"name": str(d.get("name", "")), "why": str(d.get("why", "")), "size": int(d.get("size") or 0)}
                       for d in (p.in_use or [])[:TEMP_IN_USE]],
        }

    def temp_scan_result(self) -> dict:
        def go():
            p, earlier = self._current_plan()
            if p is None:
                return {"has_plan": False}
            with self._t_lock:
                return self._plan_out(p, earlier)
        return self._guard(go)

    @staticmethod
    def _ids(ids) -> list[int]:
        """Ints only: a path, a string or anything else is never an id."""
        if not isinstance(ids, (list, tuple)):
            raise GuiError("Pick the items to clean from the list. Nothing was deleted.")
        out = []
        for x in ids:
            if isinstance(x, bool):
                continue
            if isinstance(x, int):
                out.append(x)
            elif isinstance(x, float) and x.is_integer():
                out.append(int(x))
        return out

    def temp_clean_start(self, ids, destination="permanent") -> dict:
        from linis.core import autoclean, temp_clean

        def go():
            want = self._ids(ids)
            dest = str(destination or "")
            if dest not in temp_clean.DESTINATIONS:
                raise GuiError("Pick where the files go: Delete permanently or Recycle Bin. Nothing was deleted.")
            busy = self._temp_busy()
            if busy:
                raise GuiError(busy)
            p, _ = self._current_plan()
            if p is None:
                raise GuiError("Scan the temporary files first. Nothing was deleted.")
            known = p.by_id()
            picked = [i for i in dict.fromkeys(want) if i in known]
            if not picked:
                raise GuiError("Nothing selected from the current list. Nothing was deleted.")
            if not autoclean.acquire(self._ctx):
                raise GuiError("Another cleanup is running (maybe the weekly temp clean). Try again when it has "
                               "finished. Nothing was deleted.")
            try:
                with self._t_lock:
                    self._tc_cancel.clear()
                    self._tc = self._tc_blank()
                    self._tc.update(running=True, started_at=time.time(), n=len(picked))
                    t = threading.Thread(target=self._temp_clean_job, args=(p, picked, dest),
                                         name="linis-temp-clean", daemon=True)
                    self._tc_thread = t
                t.start()
            except Exception:
                autoclean.release(self._ctx)
                with self._t_lock:
                    self._tc = self._tc_blank()
                raise
            audit.log(self._ctx, "gui_temp_clean", items=len(picked), destination=dest)
            return {"started": True, "items": len(picked), "bytes": sum(known[i].size for i in picked),
                    "destination": dest}
        return self._guard(go)

    def _temp_clean_job(self, p, ids: list[int], dest: str) -> None:
        from linis.core import autoclean, temp_clean

        conn = None
        try:
            conn = db.open_db(self._ctx)

            def progress(i: int, n: int, name: str) -> None:
                self._tc_set(i=i, n=n, current_name=os.path.basename(str(name))[:160], checking=False)

            def on_check(i: int, n: int) -> None:
                self._tc_set(i=i, n=n, current_name="", checking=True)

            def ask(nbytes: int) -> bool:
                return self._tc_ask.ask(nbytes, self._tc_set, self._tc_cancel.is_set)

            res = temp_clean.execute(self._ctx, conn, p, ids, dest, ask_overflow=ask, progress=progress,
                                     cancel=self._tc_cancel.is_set,
                                     **_accepts(temp_clean.execute, {"on_check": on_check, **self._temp_kwargs}))
            names = {it.path: self._rel(it.path, it.root) for it in p.items}
            self._drop_done(p, res)
            result = {"message": res.message, "bytes_freed": res.bytes_freed, "free_after": res.free_after,
                      "bytes_removed": res.bytes_removed, "destination": res.destination, "batch_id": res.batch_id,
                      "deleted": len(res.deleted), "recycled": len(res.recycled), "partial": len(res.partial),
                      "skipped_count": len(res.skipped),
                      "skipped": [{"name": names.get(path, os.path.basename(path)), "why": str(why)}
                                  for path, why in res.skipped[:20]],
                      "locked_files": res.locked_files, "cancelled": bool(res.cancelled), "declined": bool(res.declined)}
            self._tc_set(running=False, done=True, result=result)
        except Exception as e:  # noqa: BLE001
            audit.log(self._ctx, "gui_error", where="temp_clean", error=type(e).__name__,
                      detail=traceback.format_exc()[-800:])
            self._tc_set(running=False, done=True,
                         error=f"The cleanup stopped ({type(e).__name__}). What was already deleted is listed in History.")
        finally:
            if conn is not None:
                conn.close()
            autoclean.release(self._ctx)

    def _drop_done(self, p, res) -> None:
        """Take what was cleaned out of the plan, so the list on the page stays true."""
        from linis.core import temp_clean

        gone = {path for path, _ in res.deleted} | {path for path, _ in res.recycled}
        partial = {path: removed for path, removed, _ in res.partial}
        with self._t_lock:
            if self._t_plan is not p:
                return
            keep = []
            for it in p.items:
                if it.path in gone:
                    continue
                if it.path in partial:
                    it.size = max(0, it.size - int(partial[it.path] or 0))
                keep.append(it)
            p.items = keep
            self._recount(p)
        try:
            temp_clean.save(self._ctx, p)
        except OSError:
            pass

    @staticmethod
    def _recount(p) -> None:
        p.old_bytes = sum(it.size for it in p.items)
        by: dict[tuple[str, str], list] = {}
        for it in p.items:
            by.setdefault((it.root, it.top), []).append(it)
        for s in p.sources:
            mine = [it for (root, top), lst in by.items() if top == s.name for it in lst]
            s.old_bytes = sum(it.size for it in mine)
            s.items = len(mine)

    def temp_clean_progress(self) -> dict:
        with self._t_lock:
            out = {k: self._tc[k] for k in ("running", "i", "n", "current_name", "overflow", "done", "error",
                                             "started_at", "checking")}
            r = self._tc["result"]
            out["result"] = {**r, "skipped": [dict(x) for x in r["skipped"]]} if r else None
            return out

    def temp_clean_cancel(self) -> dict:
        with self._t_lock:
            running = bool(self._tc["running"])
        if running:
            self._tc_cancel.set()
            self._tc_ask.release()
        return {"ok": True, "running": running}

    def temp_overflow_answer(self, yes=False) -> dict:
        """The page's answer to "X GB doesn't fit in the Recycle Bin. Delete that part permanently?"."""
        if not self._tc_ask.answer(_yes(yes)):
            return {"error": "Linis isn't waiting for an answer any more."}
        return {"ok": True}

    # ---- settings (temp_clean settings + the weekly task)
    def _temp_settings(self) -> dict:
        from linis.core import autoclean, temp_clean

        s = temp_clean.settings(self.conn)
        try:
            st = autoclean.status(self._ctx)
        except Exception:  # noqa: BLE001 - Task Scheduler not answering never breaks the dialog
            st = {"enabled": False}
        return {"older_days": s["older_days"], "destination": s["destination"], "never": list(s["never"]),
                "windows": s["windows"], "auto": s["auto"], "auto_enabled": bool(st.get("enabled")),
                "day_choices": list(temp_clean.DAY_CHOICES), "destinations": list(temp_clean.DESTINATIONS),
                "windows_temp": str(temp_clean.windows_temp(self._ctx))}

    def temp_settings_get(self) -> dict:
        return self._read(self._temp_settings)

    def temp_settings_set(self, key: str, value) -> dict:
        """Keys: older_days, destination, windows, auto. Never / always change only through ids
        (temp_never_add / temp_never_remove), so the page never sends a path."""
        def go():
            from linis.core import autoclean, temp_clean

            k = str(key or "")
            if k not in ("older_days", "destination", "windows", "auto"):
                raise GuiError(f"Unknown setting {k!r}.")
            try:
                if k == "auto":
                    autoclean.set_auto(self._ctx, self.conn, str(value))
                elif k == "older_days":
                    if isinstance(value, bool):
                        raise ValueError("older_days must be one of 1, 3, 7, 30, or 0 (everything not in use)")
                    try:
                        v = int(value)
                    except (TypeError, ValueError):
                        raise ValueError("older_days must be one of 1, 3, 7, 30, or 0 (everything not in use)") from None
                    temp_clean.set_setting(self.conn, k, v)
                elif k == "windows":
                    temp_clean.set_setting(self.conn, k, _yes(value))
                else:
                    temp_clean.set_setting(self.conn, k, value)
            except (ValueError, KeyError, RuntimeError) as e:
                raise GuiError(str(e).strip("'\"")) from None
            return self._temp_settings()
        return self._run(go)

    def temp_never_add(self, item_id) -> dict:
        """Add the TOP-LEVEL folder of plan item ``item_id`` (inside its Temp root) to Never touch."""
        def go():
            from linis.core import temp_clean

            if isinstance(item_id, bool) or not isinstance(item_id, (int, float)) or int(item_id) != item_id:
                raise GuiError("Pick an item from the list.")
            with self._t_lock:
                if self._tc["running"]:
                    raise GuiError("Wait until the cleanup has finished.")
            p, _ = self._current_plan()
            it = p.by_id().get(int(item_id)) if p is not None else None
            if it is None:
                raise GuiError("That item isn't in the current list any more. Scan again.")
            folder = os.path.join(it.root, it.top)
            temp_clean.add_never(self.conn, folder)
            with self._t_lock:
                out = [x for x in p.items if x.root == it.root and x.top == it.top]
                p.items = [x for x in p.items if not (x.root == it.root and x.top == it.top)]
                moved = sum(x.size for x in out)
                p.never_bytes += moved
                self._recount(p)
            try:
                temp_clean.save(self._ctx, p)
            except OSError:
                pass
            audit.log(self._ctx, "gui_temp_never", folder=folder)
            return {"ok": True, "name": it.top, "removed": len(out), "bytes": moved}
        return self._run(go)

    def temp_never_remove(self, index) -> dict:
        def go():
            from linis.core import temp_clean

            s = temp_clean.settings(self.conn)
            if isinstance(index, bool) or not isinstance(index, (int, float)) or int(index) != index \
                    or not 0 <= int(index) < len(s["never"]):
                raise GuiError("That folder isn't in the Never touch list.")
            temp_clean.remove_never(self.conn, s["never"][int(index)])
            return self._temp_settings()
        return self._run(go)

    # ------------------------------------------------------------------ developer caches (PRD S25)
    # Fixed tool commands only (dev_caches decides them); the page sends a tool name, option
    # keys and model names, all checked against what find() reported before anything runs.
    def _guard(self, fn: Callable[[], Any]) -> dict:
        """Like _run, for calls that must not wait behind the worker thread."""
        try:
            out = fn()
            return out if isinstance(out, dict) else {"result": out}
        except GuiError as e:
            return {"error": str(e)}
        except Exception as e:  # noqa: BLE001
            audit.log(self._ctx, "gui_error", error=type(e).__name__, detail=traceback.format_exc()[-800:])
            return {"error": f"Something went wrong ({type(e).__name__}). Nothing was changed."}

    @staticmethod
    def _dev():
        from linis.core import dev_caches

        return dev_caches

    def _dev_kwargs(self, fn: Callable) -> dict:
        return _accepts(fn, self._caches_kwargs)

    @staticmethod
    def _cmdline(argv) -> str:
        import subprocess

        return subprocess.list2cmdline([str(a) for a in argv]) if argv else ""

    def _cache_out(self, c) -> dict:
        return {"tool": c.tool, "label": c.label, "available": bool(c.available), "size": int(c.size or 0),
                "path": str(c.path) if c.path else "", "command": self._cmdline(c.command),
                "hint": c.hint or "", "note": c.note or "",
                "items": None if c.items is None else [{"name": i.name, "size": int(i.size or 0), "detail": i.detail or ""}
                                                       for i in c.items],
                "options": {str(k): str(v) for k, v in (c.options or {}).items()}}

    def _caches(self, refresh: bool = False) -> tuple[list, list[dict]]:
        dc = self._dev()
        with self._cl_lock:
            cached = self._cl_cache
            if cached is not None and not refresh and time.time() - cached[0] < CACHES_TTL:
                return cached[2], cached[1]
            found = dc.find(self._ctx, **self._dev_kwargs(dc.find))
            rows = [self._cache_out(c) for c in found]
            self._cl_cache = (time.time(), rows, found)
            return found, rows

    def caches_list(self, refresh=False) -> dict:
        def go():
            saved = None
            if not _yes(refresh) and self._cl_cache is None:
                saved = self._saved_caches()                 # show last time's sizes at once
            if saved is not None:
                when, rows = saved
                stale = time.time() - when >= CACHES_TTL
            else:
                _, rows = self._caches(_yes(refresh))
                when, stale = self._cl_cache[0] if self._cl_cache else time.time(), False
            return {"caches": [dict(r) for r in rows], "measured_at": when, "stale": stale,
                    "total": sum(r["size"] for r in rows if r["available"])}
        return self._guard(go)

    def _cache_check(self, tool, options, items) -> tuple[str, dict, list[str] | None, dict, list]:
        """Validate a clear request BEFORE anything runs. Returns (tool, options, items, row, commands)."""
        dc = self._dev()
        t = str(tool or "")
        known = getattr(dc, "TOOLS", None)
        if known is not None and t not in known:
            raise GuiError(f"Linis doesn't know a cache called {t!r}. Nothing was changed.")
        if options is None:
            opts: dict = {}
        elif isinstance(options, dict):
            opts = {str(k): True for k, v in options.items() if _yes(v) or v == 1}
        else:
            raise GuiError("Unknown options. Nothing was changed.")
        if items is None:
            names = None
        elif isinstance(items, (list, tuple)) and all(isinstance(x, str) for x in items):
            names = list(dict.fromkeys(items))
        else:
            raise GuiError("Pick the models from the list. Nothing was changed.")
        found, rows = self._caches()
        mine = [r for r in rows if r["tool"] == t]          # pip can have two rows (one per Python)
        row = next((r for r in mine if r["available"]), mine[0] if mine else None)
        if row is None:
            raise GuiError(f"Linis doesn't know a cache called {t!r}. Nothing was changed.")
        if not row["available"]:
            raise GuiError(f"{row['label']} isn't installed on this laptop. Nothing was changed.")
        for k in opts:
            if k not in row["options"]:
                raise GuiError(f"Unknown option {k!r} for {row['label']}. Nothing was changed.")
        if row["items"] is not None:
            if not names:
                raise GuiError("Tick at least one model to remove. Nothing was changed.")
            have = {i["name"] for i in row["items"]}
            bad = [n for n in names if n not in have]
            if bad:
                raise GuiError(f"{bad[0]!r} isn't in the list for {row['label']}. Nothing was changed.")
        elif names:
            raise GuiError(f"{row['label']} has no models to pick. Nothing was changed.")
        try:
            cmds = dc.commands_for(t, opts or None, names, caches=found)
        except ValueError as e:
            raise GuiError(f"{e} Nothing was changed.") from None
        return t, opts, names, row, [self._cmdline(c) for c in (cmds or [])]

    def caches_commands(self, tool, options=None, items=None) -> dict:
        """Read-only: the exact commands a clear would run (for the confirm dialog)."""
        def go():
            t, _, names, row, cmds = self._cache_check(tool, options, items)
            picked = [i for i in (row["items"] or []) if names and i["name"] in names]
            return {"tool": t, "label": row["label"], "commands": cmds,
                    "items": [dict(i) for i in picked],
                    "bytes": sum(i["size"] for i in picked) if row["items"] is not None else
                    sum(r["size"] for r in self._caches()[1] if r["tool"] == t and r["available"])}
        return self._guard(go)

    @staticmethod
    def _cc_blank() -> dict:
        return {"running": False, "tool": None, "overflow": None, "done": False, "error": None,
                "started_at": None, "result": None}

    def _cc_set(self, **kw) -> None:
        with self._cc_lock:
            self._cc.update(kw)

    def caches_clear(self, tool, options=None, items=None) -> dict:
        def go():
            t, opts, names, row, cmds = self._cache_check(tool, options, items)
            with self._cc_lock:
                if self._cc["running"]:
                    raise GuiError("A cache is being cleared. Wait for it to finish.")
                self._cc = self._cc_blank()
                self._cc.update(running=True, tool=t, started_at=time.time())
                th = threading.Thread(target=self._caches_job, args=(t, opts, names), name="linis-caches",
                                      daemon=True)
                self._cc_thread = th
            th.start()
            audit.log(self._ctx, "gui_cache_clear", tool=t, options=sorted(opts), items=names or [])
            return {"started": True, "tool": t, "commands": cmds}
        return self._guard(go)

    def _caches_job(self, tool: str, opts: dict, names: list[str] | None) -> None:
        dc = self._dev()
        conn = None
        try:
            conn = db.open_db(self._ctx)

            def confirm_permanent(*a, **_k) -> bool:
                n = next((x for x in a if isinstance(x, (int, float)) and not isinstance(x, bool)), 0)
                return self._cc_ask.ask(int(n), self._cc_set, lambda: False)

            kw = self._dev_kwargs(dc.clear)
            res = dc.clear(self._ctx, conn, tool, options=opts or None, items=names,
                           confirm_permanent=confirm_permanent, **kw)
            self._cc_set(running=False, done=True,
                         result={"tool": res.tool, "ok": bool(res.ok), "message": res.message,
                                 "bytes_freed": int(res.bytes_freed or 0), "partial": bool(res.partial),
                                 "output": str(res.output or "")[-2000:]})
        except Exception as e:  # noqa: BLE001
            audit.log(self._ctx, "gui_error", where="caches", error=type(e).__name__,
                      detail=traceback.format_exc()[-800:])
            self._cc_set(running=False, done=True, error=f"Clearing stopped ({type(e).__name__}).")
        finally:
            with self._cl_lock:
                self._cl_cache = None                  # sizes changed: measure again next time
            if conn is not None:
                conn.close()

    def caches_progress(self) -> dict:
        with self._cc_lock:
            out = {k: self._cc[k] for k in ("running", "tool", "overflow", "done", "error", "started_at")}
            out["result"] = dict(self._cc["result"]) if self._cc["result"] else None
            return out

    def caches_overflow_answer(self, yes=False) -> dict:
        """Hugging Face only: the selected model folders don't fit in the Recycle Bin; delete them for good?"""
        if not self._cc_ask.answer(_yes(yes)):
            return {"error": "Linis isn't waiting for an answer any more."}
        return {"ok": True}

    # ------------------------------------------------------------------ big hidden files (PRD S26)
    # The page sends an item key, an action id and option names, never a path (S20). Every
    # change is one of Windows' own fixed commands, run by system_helper (admin prompt for most).
    @staticmethod
    def _hf():
        from linis.core import hidden_files

        return hidden_files

    @staticmethod
    def _sh():
        from linis.core import system_helper

        return system_helper

    def _hidden_env(self):
        env = self._hidden_kwargs.get("env")
        return env if env is not None else self._hf().default_env(self._ctx)

    def _hidden(self, refresh: bool = False) -> tuple[list, float]:
        with self._hl_lock:
            cached = self._hl_cache
            if cached is not None and not refresh and time.time() - cached[0] < HIDDEN_TTL:
                return cached[1], cached[0]
            rows = self._hf().find(self._ctx, self._hidden_env())
            self._hl_cache = (time.time(), rows)
            self._save_hidden_summary(rows, self._hl_cache[0])
            return rows, self._hl_cache[0]

    def _hidden_summary(self) -> dict | None:
        """Overview line: the last numbers at once (re-measured behind when old). Only the very
        first time does it measure while you wait. Never fails (None on error)."""
        try:
            path = self._ctx.data_dir / HIDDEN_SUMMARY
            cached = self._hl_cache
            out = None
            if cached is not None:
                out = {"total": int(self._hf().total_known(cached[1])), "items": len(cached[1]), "when": cached[0]}
            else:
                try:
                    d = json.loads(path.read_text(encoding="utf-8"))
                    out = {"total": int(d["total"]), "items": int(d["items"]), "when": float(d["when"])}
                except (OSError, ValueError, KeyError, TypeError):
                    pass
            if out is None:
                rows, when = self._hidden()
                return {"total": int(self._hf().total_known(rows)), "items": len(rows), "when": when}
            if time.time() - out["when"] > SUMMARY_STALE:
                self._background("hidden", lambda: self._hidden(refresh=True))
            return out
        except Exception:  # noqa: BLE001 - the Overview must never fail because of this line
            return None

    def _save_hidden_summary(self, rows: list, when: float) -> None:
        try:
            self._ctx.data_dir.mkdir(parents=True, exist_ok=True)
            (self._ctx.data_dir / HIDDEN_SUMMARY).write_text(json.dumps(
                {"total": int(self._hf().total_known(rows)), "items": len(rows), "when": when}), encoding="utf-8")
        except (OSError, AttributeError, TypeError):
            pass

    def _hidden_running(self) -> bool:
        with self._hr_lock:
            return bool(self._hr["running"])

    def hidden_list(self, refresh=False) -> dict:
        def go():
            hf = self._hf()
            rows, when = self._hidden(_yes(refresh))
            return {"items": [self._json_safe(r.to_dict()) for r in rows], "total": int(hf.total_known(rows)),
                    "preflight": hf.preflight(self._hidden_env(), "component_cleanup"),
                    "running": self._hidden_running(), "measured_at": when}
        return self._guard(go)

    def _hidden_check(self, key, action, options) -> tuple[str, str, dict, Any, Any, str]:
        """Validate BEFORE anything runs. Returns (key, action, options, row, action obj, command)."""
        hf = self._hf()
        if not isinstance(key, str) or not isinstance(action, str) or action not in hf.ACTIONS:
            raise GuiError("Linis doesn't know that action. Nothing was changed.")
        if options is None:
            opts: dict = {}
        elif isinstance(options, dict) and all(isinstance(k, str) for k in options):
            opts = {k: True for k, v in options.items() if _yes(v) or v == 1}
        else:
            raise GuiError("Unknown options. Nothing was changed.")
        env = self._hidden_env()
        rows, _ = self._hidden(refresh=True)              # always the current state (in use, battery)
        try:
            row, act = hf.validate(rows, key, action, opts)
        except ValueError as e:
            raise GuiError(f"{e} Nothing was changed.") from None
        pf = hf.preflight(env, action)
        if pf["block"]:
            raise GuiError(f"{pf['block']} Nothing was changed.")
        command = act.command
        if action == "compact_vhdx":
            v = hf.vhdx_for(env, key)
            if v is not None:
                command = " ; ".join(self._cmdline(c) for c in hf.compact_commands(v, opts))
        return key, action, opts, row, act, command

    @staticmethod
    def _hr_blank() -> dict:
        return {"running": False, "key": None, "action": None, "label": None, "command": None, "phase": None,
                "still_running": False, "elapsed": 0.0, "started_at": None, "done": False, "result": None,
                "error": None}

    def _hr_set(self, **kw) -> None:
        with self._hr_lock:
            self._hr.update(kw)

    def hidden_run(self, key, action, options=None) -> dict:
        def go():
            k, a, opts, row, act, command = self._hidden_check(key, action, options)
            with self._hr_lock:
                if self._hr["running"]:
                    raise GuiError("Another Windows change is still running. Wait for it to finish.")
                self._hr = self._hr_blank()
                self._hr.update(running=True, key=k, action=a, label=act.label, command=command,
                                started_at=time.time(),
                                phase="waiting for Windows' admin prompt" if act.admin else "starting")
                th = threading.Thread(target=self._hidden_job, args=(k, a, opts), name="linis-hidden", daemon=True)
                self._hr_thread = th
            th.start()
            audit.log(self._ctx, "gui_system_action", key=k, op=a, options=sorted(opts))
            return {"started": True, "command": command, "key": k, "action": a}
        return self._guard(go)

    def _hidden_job(self, key: str, action: str, opts: dict) -> None:
        sh = self._sh()
        conn = None
        try:
            conn = db.open_db(self._ctx)

            def on_progress(p: dict) -> None:
                if isinstance(p, dict):
                    self._hr_set(phase=str(p.get("phase") or "working"),
                                 still_running=bool(p.get("still_running")))

            kw = {k: v for k, v in _accepts(sh.run, self._hidden_kwargs).items()
                  if k not in ("env", "conn", "on_progress")}
            res = sh.run(self._ctx, key, action, opts or None, env=self._hidden_env(), on_progress=on_progress,
                         conn=conn, **kw)
            out = {"ok": bool(res.get("ok")), "message": str(res.get("message") or ""),
                   "size_before": res.get("size_before"), "size_after": res.get("size_after"),
                   "freed": int(res.get("freed") or 0), "free_after": res.get("free_after"),
                   "output_tail": str(res.get("output_tail") or "")[-2000:], "skipped": bool(res.get("skipped"))}
            self._hr_set(running=False, done=True, phase="done", result=out)
        except ValueError as e:                       # refused on the second check (blocked, in use, battery)
            self._hr_set(running=False, done=True, phase="done", error=f"{e} Nothing was changed.")
        except Exception as e:  # noqa: BLE001
            audit.log(self._ctx, "gui_error", where="hidden", error=type(e).__name__,
                      detail=traceback.format_exc()[-800:])
            self._hr_set(running=False, done=True, phase="done", error=f"It stopped ({type(e).__name__}).")
        finally:
            with self._hl_lock:
                self._hl_cache = None                  # sizes / states changed: find again next time
                (self._ctx.data_dir / HIDDEN_SUMMARY).unlink(missing_ok=True)
            if conn is not None:
                conn.close()

    def hidden_progress(self) -> dict:
        """Never times out (fix 3): while the helper works it keeps saying still_running."""
        with self._hr_lock:
            out = {k: self._hr[k] for k in ("running", "key", "action", "label", "command", "phase",
                                            "still_running", "done", "error", "started_at")}
            out["result"] = dict(self._hr["result"]) if self._hr["result"] else None
        started = out["started_at"]
        out["elapsed"] = round(time.time() - started, 1) if started and out["running"] else 0.0
        if out["running"] and out["elapsed"] > self._sh().STILL_RUNNING_AFTER:
            out["still_running"] = True
        return out
