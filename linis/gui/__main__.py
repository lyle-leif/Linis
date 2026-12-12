"""The window program: ``Linis.exe`` when installed, ``pythonw -m linis.gui`` from source.

    (no flag)                open the desktop app (one window: a second launch brings it to the front)
    --tray                   the tray icon that watches Downloads (Start with Windows; off by default)
    --force-helper <job>     Force remove's admin helper (started through the Windows admin prompt)
    --temp-helper <job>      deletes picked old files in C:\\Windows\\Temp (admin prompt; S24)
    --system-helper <job>    big hidden files: runs Windows' own commands (admin prompt; S26)
    --auto-clean             the weekly temp clean (Task Scheduler; only if the user turned it on)
    --sandbox <folder>       run against a fake home folder
"""

from __future__ import annotations

import os
import sys

WINDOW_MUTEX = "Local\\Linis.Window"
TRAY_MUTEX = "Local\\Linis.Tray"
_handles: list = []   # keep mutex handles alive for the life of the process


def _box(text: str) -> None:
    import ctypes

    ctypes.windll.user32.MessageBoxW(None, text, "Linis", 0x10)


def first_instance(name: str) -> bool:
    """Hold a named mutex; False if another Linis process already holds it."""
    if os.name != "nt":
        return True
    import ctypes

    k32 = ctypes.windll.kernel32
    k32.CreateMutexW.restype = ctypes.c_void_p
    h = k32.CreateMutexW(None, False, name)
    already = k32.GetLastError() == 183  # ERROR_ALREADY_EXISTS
    if h:
        _handles.append(h)
    return not already


def focus_existing(title_prefix: str = "Linis") -> bool:
    """Bring an open Linis window to the front."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    u32 = ctypes.windll.user32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _lp):
        n = u32.GetWindowTextLengthW(hwnd)
        if n and u32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(n + 1)
            u32.GetWindowTextW(hwnd, buf, n + 1)
            t = buf.value
            if t == title_prefix or t.startswith(title_prefix + " · "):
                found.append(hwnd)
                return False
        return True

    u32.EnumWindows(cb, 0)
    if not found:
        return False
    u32.ShowWindow(found[0], 9)  # SW_RESTORE
    u32.SetForegroundWindow(found[0])
    return True


def _take(argv: list[str], flag: str) -> str | None:
    if flag in argv:
        i = argv.index(flag)
        if i + 1 < len(argv):
            v = argv[i + 1]
            del argv[i:i + 2]
            return v
    return None


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    job = _take(argv, "--force-helper")
    if job is not None:
        from linis.core import force_helper

        return force_helper.main([job])
    job = _take(argv, "--temp-helper")
    if job is not None:
        from linis.core import temp_helper

        return temp_helper.main([job])
    job = _take(argv, "--system-helper")
    if job is not None:
        from linis.core import system_helper

        return system_helper.main([job])

    from linis.core.config import make_context

    sandbox = _take(argv, "--sandbox") or os.environ.get("LINIS_SANDBOX") or None
    try:
        ctx = make_context(sandbox)
    except FileNotFoundError as e:
        _box(str(e))
        return 2

    if "--auto-clean" in argv:
        from linis.core import autoclean

        return autoclean.run_auto(ctx)

    if "--tray" in argv:
        if not first_instance(TRAY_MUTEX):
            return 0
        from .tray import Tray

        Tray(ctx).run()
        return 0

    if not first_instance(WINDOW_MUTEX):
        focus_existing()
        return 0
    from .app import run

    try:
        run(ctx, debug="--debug" in argv)
    except SystemExit as e:  # no console here: show the message in a box instead
        if e.code not in (None, 0):
            _box(str(e.code))
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
