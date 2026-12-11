"""``pythonw -m linis.gui`` — open the desktop app with no console window (used by the desktop shortcut)."""

from __future__ import annotations

import sys

from linis.core.config import make_context

from .app import run


def main() -> None:
    try:
        run(make_context())
    except SystemExit as e:  # no console under pythonw: show the message in a box instead
        if e.code not in (None, 0):
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, str(e.code), "Linis", 0x10)
        raise


if __name__ == "__main__":
    sys.exit(main())
