"""First-run check: what Linis's optional parts need, and the exact command for anything missing.

Read-only and local. Nothing is downloaded or installed from here.
"""

from __future__ import annotations

import json
import sqlite3
import urllib.request
from dataclasses import asdict, dataclass

from . import db, llm

OLLAMA_URL = "https://ollama.com/download"
VISION_PULL = "ollama pull qwen2.5vl:3b"


@dataclass
class Item:
    key: str
    name: str
    ok: bool
    detail: str
    fix: str = ""            # a command or a short instruction; empty when ok
    optional: bool = True    # Linis works without it (cleaning never needs AI)


def ollama_version(url: str, timeout: float = 2.0) -> str | None:
    """Ollama's version if it is running on this laptop, else None."""
    try:
        url = llm.ensure_local(url)
        with urllib.request.urlopen(f"{llm._direct(url)}/api/version", timeout=timeout) as r:
            return str(json.loads(r.read().decode("utf-8", "replace")).get("version") or "?")
    except Exception:  # noqa: BLE001 - not running / not installed
        return None


def check(conn: sqlite3.Connection, *, version_fn=None, models_fn=None, ocr_fn=None, pil_fn=None) -> dict:
    url = db.get_setting(conn, "ollama_url")
    version = (version_fn or ollama_version)(url)
    items: list[Item] = []
    if version is None:
        items.append(Item("ollama", "Ollama (local AI)", False, "Not running, or not installed.",
                          f"Install it from {OLLAMA_URL}, then open the Ollama app."))
        models: list[str] = []
    else:
        items.append(Item("ollama", "Ollama (local AI)", True, f"Running, version {version}."))
        llm._installed_cache.pop(url, None)
        models = (models_fn or llm.installed_models)(url)

    have = {m.removesuffix(":latest") for m in models}
    chat = next((m for m in llm.PREFERRED_MODELS if m in have), None)
    if chat:
        items.append(Item("chat_model", "Chat model", True, f"{chat} is installed."))
    else:
        items.append(Item("chat_model", "Chat model", False,
                          "No chat model yet: the assistant answers only simple requests.",
                          f"ollama pull {llm.FALLBACK_MODEL}" if version else "Install Ollama first."))

    vision = next((m for m in ("qwen2.5vl:3b", "qwen2.5vl:7b", "llava:7b", "llava", "moondream") if m in have), None)
    if vision:
        items.append(Item("vision_model", "Screenshot model", True, f"{vision} is installed."))
    else:
        items.append(Item("vision_model", "Screenshot model", False,
                          "Screenshots get only their text read, without a picture description.",
                          VISION_PULL if version else "Install Ollama first."))

    if ocr_fn is None:
        def ocr_fn():
            from . import screens
            return screens.ocr_available()
    try:
        ocr = bool(ocr_fn())
    except Exception:  # noqa: BLE001
        ocr = False
    items.append(Item("ocr", "Windows text recognition", ocr,
                      "Available (offline)." if ocr else "Not available.",
                      "" if ocr else "Settings → Time & language → Language → add English (United States)."))

    if pil_fn is None:
        def pil_fn():
            import PIL  # noqa: F401
            return True
    try:
        pil = bool(pil_fn())
    except Exception:  # noqa: BLE001
        pil = False
    items.append(Item("pillow", "Image tools", pil, "Ready." if pil else "Missing.",
                      "" if pil else 'pip install "linis[screens]"'))

    return {"ok": all(i.ok for i in items), "items": [asdict(i) for i in items]}
