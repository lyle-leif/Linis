"""Audit log: one JSON object per line in ``~/.linis/audit.log``.

Every mark, unmark, untick, keep, clean, undo and move is written here, so
you can always answer "what did Linis do, and why?". It is append-only.
At 5 MB it rotates: ``audit.log`` → ``audit.log.1`` → ``audit.log.2``; 3 files are kept.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from .config import Context


MAX_BYTES = 5 * 1024 * 1024
KEEP = 3          # audit.log + audit.log.1 + audit.log.2


def _rotate(path) -> None:
    try:
        if os.path.getsize(path) < MAX_BYTES:
            return
    except OSError:
        return
    for i in range(KEEP - 1, 0, -1):
        src = f"{path}.{i - 1}" if i > 1 else str(path)
        dst = f"{path}.{i}"
        try:
            if os.path.exists(src):
                os.replace(src, dst)
        except OSError:
            pass


def files(ctx: Context) -> list[str]:
    """Oldest first."""
    p = str(ctx.audit_path)
    return [f for f in [f"{p}.{i}" for i in range(KEEP - 1, 0, -1)] + [p] if os.path.exists(f)]


def log(ctx: Context, action: str, **data: Any) -> None:
    ctx.data_dir.mkdir(parents=True, exist_ok=True)
    _rotate(ctx.audit_path)
    entry = {"ts": round(time.time(), 3), "time": time.strftime("%Y-%m-%d %H:%M:%S"), "action": action, **data}
    with open(ctx.audit_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")


def read(ctx: Context, action: str | None = None) -> list[dict]:
    entries = []
    for path in files(ctx):
        try:
            with open(path, encoding="utf-8") as f:
                entries.extend(json.loads(line) for line in f if line.strip())
        except (OSError, ValueError):
            continue
    return [e for e in entries if action is None or e["action"] == action]
