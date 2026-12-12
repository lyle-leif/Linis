"""Optional weekly temp clean (off by default; PRD S18/S24).

Turning it on creates ONE Task Scheduler task for the current user (no admin):
``\\Linis\\Temp clean`` runs ``Linis.exe --auto-clean`` once a week. Turning it off
deletes that task. The run uses the saved cutoff (never "everything not in use"),
destination and Never list, never touches Windows\\Temp, skips itself when C: has
under 2 GB free or another cleanup is running, then shows a notification and leaves
a History batch "Old temporary files (automatic)".
"""

from __future__ import annotations

import msvcrt
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable

from linis import runtime

from . import audit, db, temp_clean
from .config import Context

TASK = r"\Linis\Temp clean"
LABEL = temp_clean.LABEL + " (automatic)"
MIN_FREE = 2 * 1024**3
LOCK = "temp_clean.lock"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

Runner = Callable[[list[str]], tuple[int, str]]
_sandbox_tasks: dict[str, bool] = {}


def _run(argv: list[str]) -> tuple[int, str]:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=30, creationflags=_NO_WINDOW)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)


def task_command() -> str:
    return subprocess.list2cmdline(runtime.self_argv("--auto-clean"))


def status(ctx: Context, *, runner: Runner | None = None) -> dict:
    if ctx.sandbox and runner is None:
        return {"enabled": _sandbox_tasks.get(str(ctx.home), False), "task": TASK}
    code, out = (runner or _run)(["schtasks", "/Query", "/TN", TASK, "/FO", "LIST"])
    return {"enabled": code == 0, "task": TASK, "detail": out.strip()[:400] if code == 0 else ""}


def set_auto(ctx: Context, conn, mode: str, *, runner: Runner | None = None) -> dict:
    """mode 'weekly' creates the task, 'off' deletes it. Saves the setting either way."""
    if mode not in temp_clean.AUTO_CHOICES:
        raise ValueError("auto must be 'off' or 'weekly'")
    ok, out = True, ""
    if ctx.sandbox and runner is None:
        _sandbox_tasks[str(ctx.home)] = mode == "weekly"
    elif mode == "weekly":
        code, out = (runner or _run)(["schtasks", "/Create", "/F", "/TN", TASK, "/SC", "WEEKLY", "/D", "SUN",
                                      "/ST", "12:00", "/TR", task_command(), "/RL", "LIMITED"])
        ok = code == 0
    else:
        code, out = (runner or _run)(["schtasks", "/Delete", "/F", "/TN", TASK])
        ok = code == 0 or "cannot find" in out.lower() or "does not exist" in out.lower()
    if not ok:
        raise RuntimeError(f"Task Scheduler said: {out.strip()[:300]}")
    temp_clean.set_setting(conn, "auto", mode)
    audit.log(ctx, "temp_auto", mode=mode, task=TASK, sandbox=bool(ctx.sandbox))
    return {"auto": mode, **status(ctx, runner=runner)}


# ------------------------------------------------------------------ the weekly run
def _lock(ctx: Context) -> Path:
    return ctx.data_dir / LOCK


_held: dict[str, int] = {}     # lock path -> open file descriptor (this process)


def acquire(ctx: Context) -> bool:
    """One cleanup at a time (the window's Clean up and the weekly run).

    A Windows file lock, not just a file: if the holder is closed or crashes, Windows
    releases it at once, so a leftover file never blocks the next cleanup."""
    ctx.data_dir.mkdir(parents=True, exist_ok=True)
    p = _lock(ctx)
    try:
        fd = os.open(p, os.O_CREAT | os.O_RDWR)
    except OSError:
        return False
    try:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    except OSError:
        os.close(fd)
        return False
    _held[str(p)] = fd
    return True


def release(ctx: Context) -> None:
    p = _lock(ctx)
    fd = _held.pop(str(p), None)
    if fd is None:
        return                               # not ours to release
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
    os.close(fd)
    try:
        p.unlink()
    except OSError:
        pass


def close_interrupted(ctx: Context, conn) -> int:
    """A temp cleanup still marked 'running' while nobody holds the lock was cut off
    (the app was closed or crashed). Say so in History, with what it got through."""
    if not acquire(ctx):
        return 0                              # one really is running
    try:
        rows = conn.execute("SELECT id FROM batches WHERE status = 'running' AND label IN (?, ?)",
                            (temp_clean.LABEL, LABEL)).fetchall()
        for row in rows:
            n, size = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(size), 0) FROM batch_items "
                "WHERE batch_id = ? AND status IN ('recycled', 'deleted_permanently')", (row[0],)).fetchone()
            conn.execute("UPDATE batches SET status = 'interrupted', finished_at = ?, file_count = ?, "
                         "total_bytes = ? WHERE id = ?", (time.time(), n, size, row[0]))
        conn.commit()
        return len(rows)
    finally:
        release(ctx)


def run_auto(ctx: Context, *, notify: Callable[[str], None] | None = None,
             free_fn: Callable[[], int] | None = None, inuse=None) -> int:
    """What the scheduled task does. Returns an exit code (0 ran or skipped on purpose)."""
    conn = db.open_db(ctx)
    try:
        s = temp_clean.settings(conn)
        if s["auto"] != "weekly":
            audit.log(ctx, "temp_auto_skip", reason="turned off")
            return 0
        free = free_fn() if free_fn else shutil.disk_usage(ctx.system_drive + "\\").free
        if free < MIN_FREE:
            audit.log(ctx, "temp_auto_skip", reason="under 2 GB free", free=free)
            return 0
        if not acquire(ctx):
            audit.log(ctx, "temp_auto_skip", reason="another cleanup is running")
            return 0
        try:
            days = s["older_days"] if s["older_days"] >= 1 else 7      # never "everything not in use"
            plan = temp_clean.plan(ctx, conn, days=days, include_windows=False, inuse=inuse)
            res = temp_clean.execute(ctx, conn, plan, [i.id for i in plan.items], s["destination"],
                                     ask_overflow=lambda b: False, label=LABEL, inuse=inuse)
        finally:
            release(ctx)
        msg = "Weekly temp clean: " + res.message
        (notify or _notify)(msg)
        return 0
    finally:
        conn.close()


def _notify(text: str) -> None:  # pragma: no cover - shows a real notification
    try:
        import threading

        import pystray

        from linis.gui.tray import icon_image

        icon = pystray.Icon("Linis-auto", icon_image(), "Linis")

        def setup(i):
            i.visible = True
            i.notify(text, "Linis")
            threading.Timer(8, i.stop).start()
        icon.run(setup)
    except Exception:  # noqa: BLE001 - no tray available: the History batch still records it
        pass
