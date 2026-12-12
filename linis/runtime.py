"""Where Linis runs from: the source tree (``python -m``) or the installed ``Linis.exe`` (PyInstaller).

Everything that starts Linis again (the admin helper, the tray's "Open Linis", the
Start-with-Windows entry) asks this module for the command, so the same code works
in both cases.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent          # .../linis
APP_EXE = "Linis.exe"                               # the windowed app in the installed folder


def frozen() -> bool:
    """True inside the PyInstaller build (Linis.exe / linis.exe)."""
    return bool(getattr(sys, "frozen", False))


def resource(rel: str) -> Path:
    """A file shipped with Linis, by its path inside the package (e.g. ``gui/web``)."""
    if frozen() and getattr(sys, "_MEIPASS", None):
        return Path(sys._MEIPASS) / "linis" / rel
    return PACKAGE / rel


def install_dir() -> Path | None:
    """The folder that holds Linis.exe, or None when running from source."""
    return Path(sys.executable).resolve().parent if frozen() else None


def app_exe() -> str:
    """The program that opens the window: Linis.exe when installed, else pythonw (or python)."""
    if frozen():
        d = install_dir()
        exe = d / APP_EXE if d else Path(sys.executable)
        return str(exe if exe.is_file() else Path(sys.executable))
    exe = sys.executable
    w = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.basename(exe).lower() == "python.exe" and os.path.isfile(w):
        return w
    return exe


def self_argv(*args: str) -> list[str]:
    """The command that starts Linis's window program again with ``args`` (``--tray``, ``--force-helper job``)."""
    if frozen():
        return [app_exe(), *args]
    return [app_exe(), "-m", "linis.gui", *args]
