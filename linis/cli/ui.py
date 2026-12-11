"""Shared Rich console and the monochrome theme.

Black / white / silver everywhere. Amber is reserved for warnings and red for
delete prompts, so those two colours always mean something.
"""

from __future__ import annotations

import sys

from rich.console import Console
from rich.theme import Theme

THEME = Theme(
    {
        "title": "bold bright_white",
        "muted": "grey58",
        "silver": "grey74",
        "ok": "bright_white",
        "warn": "bold yellow",
        "danger": "bold red",
        "id": "grey62",
        "path": "grey82",
    }
)

# A screen or pipe with a legacy code page must never crash a command over one character.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except (AttributeError, OSError, ValueError):
        pass

console = Console(theme=THEME, highlight=False)


def human_size(n: int | float | None) -> str:
    if n is None:
        return "—"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"
