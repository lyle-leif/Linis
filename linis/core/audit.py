"""Audit log: one JSON object per line in ``~/.linis/audit.log``.

Every mark, unmark, untick, keep, clean, undo and move is written here, so
you can always answer "what did Linis do, and why?". It is append-only.
"""

from __future__ import annotations

import json
import time
from typing import Any

from .config import Context


def log(ctx: Context, action: str, **data: Any) -> None:
    ctx.data_dir.mkdir(parents=True, exist_ok=True)
    entry = {"ts": round(time.time(), 3), "time": time.strftime("%Y-%m-%d %H:%M:%S"), "action": action, **data}
    with open(ctx.audit_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")


def read(ctx: Context, action: str | None = None) -> list[dict]:
    try:
        with open(ctx.audit_path, encoding="utf-8") as f:
            entries = [json.loads(line) for line in f if line.strip()]
    except FileNotFoundError:
        return []
    return [e for e in entries if action is None or e["action"] == action]
