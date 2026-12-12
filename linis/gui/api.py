"""Python side of the desktop app (see API.md). Every safety decision is made HERE.

The page never sends a path to delete: it sends an app name, a mode, IDs, and the
user's typed word. This module recomputes and re-checks everything with the same
core functions the CLI uses (protection, still installed, running programs,
Recycle Bin capacity, typed ``delete`` for anything permanent).

All calls run on ONE worker thread, so the SQLite connection and the assistant are
only ever used from that thread. The one exception is the Screenshot Analyzer: it
takes minutes, so it runs on its own thread with its own connection, and the page
polls ``screens_progress``.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from linis import __version__
from linis.core import apps, audit, cleanup, db, evidence, recyclebin, scanner, storage
from linis.core.config import Context

CONFIRM_WORD = "delete"
FORGET_WORD = "forget"
THUMBS_MAX = 300          # thumbnails made per screens_list call (the rest show a placeholder)
SCREEN_PSEUDO_TAGS = ("suggested", "kept")
OPEN_OK_PREFIX = ("ms-settings:",)
OPEN_OK_EXACT = {"shell:RecycleBinFolder"}


class GuiError(Exception):
    """A refusal or problem to show the user in plain words."""


def _f(path: str | os.PathLike[str]) -> str:
    return str(path)


class Api:
    def __init__(self, ctx: Context, *, opener: Callable[[str], None] | None = None,
                 uninstall_kwargs: dict | None = None, force_kwargs: dict | None = None,
                 screens_kwargs: dict | None = None, setup_kwargs: dict | None = None,
                 startup_reg=None) -> None:
        self._setup_kwargs = dict(setup_kwargs or {})
        self._startup_reg = startup_reg
        self._ctx = ctx
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="linis-gui")
        self._conn = None
        self._agent = None
        self._opener = opener or (lambda t: os.startfile(t))  # noqa: S606 - checked in open_target
        self._uninstall_kwargs = uninstall_kwargs or {}
        self._force_kwargs = force_kwargs or {}     # tests: fake elevate / reg for force_remove.run
        self._screens_kwargs = screens_kwargs or {}  # tests: fake ocr_fn / describe_fn / model for screens.analyze
        # Screenshot Analyzer: its own thread + connection; progress shared under a lock.
        self._sc_lock = threading.Lock()
        self._sc_cancel = threading.Event()
        self._sc_thread: threading.Thread | None = None
        self._sc = self._sc_blank()

    # ------------------------------------------------------------------ plumbing
    def _run(self, fn: Callable[[], Any]) -> dict:
        def job():
            if self._conn is None:
                self._conn = db.open_db(self._ctx)
            return fn()
        try:
            out = self._pool.submit(job).result()
            return out if isinstance(out, dict) else {"result": out}
        except GuiError as e:
            return {"error": str(e)}
        except Exception as e:  # never crash the window; log for us, plain words for the user
            audit.log(self._ctx, "gui_error", error=type(e).__name__, detail=traceback.format_exc()[-800:])
            return {"error": f"Something went wrong ({type(e).__name__}). Nothing was changed."}

    def close(self) -> None:
        self._sc_cancel.set()                         # a running analysis stops after the current picture
        self._pool.shutdown(wait=False, cancel_futures=True)

    @property
    def conn(self):
        return self._conn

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
            return {"version": __version__, "disk": disk,
                    "last_scan": {"when": last["finished_at"], "files": last["files_seen"]} if last else None,
                    "suggestions": by, "ticked": {"count": t[0], "bytes": t[1]},
                    "bin": {"linis_bytes": sum(b.get("bytes", 0) for b in kept), "batches": len(kept)},
                    "top_apps": top_apps, "top_folders": folders, "screens": self._screens_counts(conn)}
        return self._run(go)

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
            rep = None if refresh else storage.load(self._ctx)
            if rep is None:
                rep = storage.build_report(self._ctx)
                storage.save(self._ctx, rep)
            return {"created_at": rep.created_at,
                    "sections": [{"title": s.title, "path": s.path, "total": s.total,
                                  "rows": [{"path": e.path, "size": e.size, "hint": e.hint or "", "estimated": False}
                                           for e in s.entries]} for s in rep.sections]}
        return self._run(go)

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
        return self._run(go)

    # ------------------------------------------------------------------ apps
    def _report(self, refresh: bool = False) -> apps.AppsReport:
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
        return self._run(go)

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
            return {"name": a.name, "total": a.total, "program": a.install_size, "data": a.data_size,
                    "protected": a.protected, "hint": a.hint, "can_uninstall": a.can_uninstall,
                    "install_location": a.install_location,
                    "work": [{"path": w, "size": s} for lo in targets if lo.ok for w, s in lo.work],
                    "targets": self._lo(targets), "cache": self._lo(cache),
                    "cache_total": sum(c.size for c in cache if c.ok),
                    "running": [exe for _, exe in apps.running_in(apps.app_folders(a))],
                    **self._flags(a)}
        return self._run(go)

    def app_is_installed(self, name: str) -> dict:
        return self._run(lambda: {"installed": apps.still_installed(self._ctx, name)})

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
        return self._run(go)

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
        return self._run(go)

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
        return self._run(lambda: {"batches": [{"id": b["id"], "label": b.get("label"), "started_at": b["started_at"],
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
        return self._run(go)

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
        return self._run(go)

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
        return self._run(go)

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
            out = []
            for b in cleanup.history(self.conn):
                out.append({"id": b["id"], "label": b.get("label"), "started_at": b.get("started_at"),
                            "status": b.get("status"), "recycled": b.get("recycled", 0), "in_bin": b.get("in_bin", 0),
                            "restored": b.get("restored", 0), "purged": b.get("purged", 0),
                            "total_bytes": b.get("total_bytes") or 0})
            return {"batches": out}
        return self._run(go)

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

    # ------------------------------------------------------------------ setup / start with Windows
    def setup_check(self) -> dict:
        """What the optional AI parts need (Ollama, models, OCR), with the exact command to fix each.
        Read-only: nothing is downloaded."""
        def go():
            from linis.core import setup_check

            return setup_check.check(self.conn, **self._setup_kwargs)
        return self._run(go)

    def startup_status(self) -> dict:
        def go():
            from linis.core import startup

            s = startup.status(self._ctx, reg=self._startup_reg)
            return {"enabled": s.enabled, "current": s.current, "note": s.note}
        return self._run(go)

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
            return st
        return self._run(go)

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
        return self._run(go)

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

    # ------------------------------------------------------------------ assistant
    def chat(self, text: str) -> dict:
        def go():
            from linis.core.agent import Agent

            if self._agent is None:
                self._agent = Agent(self._ctx, self.conn)
            r = self._agent.ask(str(text)[:2000])
            pa = getattr(r, "pending_action", None)
            out = {"text": r.text,
                   "tables": [{"title": t.title, "columns": list(t.columns), "rows": [[str(c) for c in row]
                                                                                    for row in t.rows]}
                              for t in (r.tables or [])],
                   "pending_action": ({"kind": pa.kind, "app": pa.app, "target": pa.target, "summary": pa.summary,
                                       "needs_typed_name": bool(getattr(pa, "needs_typed_name", False))}
                                      if pa is not None else None),
                   "overrides": [dict(o) for o in (r.pending_overrides or [])],
                   "model": r.model, "pending_clean": bool(r.pending_clean), "pending_undo": r.pending_undo}
            self._agent.clear_pending()       # the page asks the human; nothing stays armed here
            return out
        return self._run(go)
