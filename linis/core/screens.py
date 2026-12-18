"""Screenshot Analyzer (Phase 2): read the text, describe the picture, tag it. Read-only.

* Text: Windows' own offline OCR (``Windows.Media.Ocr``), English (en-US) by default.
* Picture: a local Ollama vision model (``vision_model`` setting, ``auto`` = qwen2.5vl:3b
  if installed). ``llm.ensure_local`` keeps everything on this laptop.
* Tags: the model's tags merged with rules on the OCR text. Rules that say "keep"
  (receipt, school, ID, code, error, document) always win.

Nothing here deletes or moves anything. Results go to the ``screens`` table and are
used by ``evidence`` to *suggest* (never auto-tick: screenshots are personal files).
The OCR text can be private: it stays in the local DB, is never shown in lists, and
``forget`` erases it.
"""

from __future__ import annotations

import base64
import difflib
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import audit, db, llm
from .config import Context

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
TAGS = ("code", "error", "chat", "receipt", "school", "id_document", "meme", "game", "social",
        "shopping", "map", "document", "blank", "other")
TAG_HELP = {
    "code": "source code, a code editor or a terminal", "error": "an error message or crash",
    "chat": "a conversation in a messaging app (Messenger, Discord, SMS, Viber)",
    "receipt": "a payment, bank, GCash/Maya transfer, order or bill", "school": "school work, a class, a quiz, grades",
    "id_document": "an ID card, passport, license or official record",
    "meme": "a joke, meme or funny picture", "game": "a video game", "social": "a social media feed or post",
    "shopping": "an online shop or product page", "map": "a map or directions",
    "document": "a form, document, spreadsheet, slide or article", "blank": "an empty or almost empty screen",
    "other": "anything else (settings, a desktop, a website, a list)",
}
KEEP_TAGS = {"receipt": "Looks like a receipt or payment", "school": "Looks like school work",
             "id_document": "Looks like an ID or official document", "code": "Shows code",
             "error": "Shows an error message (may be needed to fix something)",
             "document": "Looks like a document"}
LOW_TAGS = {"meme", "game", "social"}
TEXT_ONLY_TAGS = {"code", "error"}
VISION_MODELS = ("qwen2.5vl:3b", "qwen2.5vl:7b", "llava:7b", "llava", "moondream")
OCR_LANG = "en-US"
OCR_MAX = 2600          # px, longest side handed to OCR
VISION_MAX = 1024       # px, longest side handed to the vision model
THUMB = 256
BLANK_STDDEV = 6.0      # grayscale standard deviation below this = blank-ish

Progress = Callable[[int, int, str], None]


# --------------------------------------------------------------------------- #
# Rule tags from the OCR text
# --------------------------------------------------------------------------- #
_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("receipt", re.compile(r"\b(gcash|maya|paymaya|ref(erence)?\.? ?no|transaction (id|no)|amount (paid|due|sent)|"
                           r"total amount|receipt|invoice|paid to|sent to|php ?\d|₱ ?\d|order #|bdo|bpi|unionbank)\b",
                           re.I)),
    ("school", re.compile(r"\b(quiz|module|assignment|deped|grade ?\d|exam|lesson|activity sheet|"
                          r"learning (task|activity)|teacher|subject|semester|enrollment|enrolment|"
                          r"student (no|number|id)|canvas|google classroom)\b", re.I)),
    ("id_document", re.compile(r"\b(republic of the philippines|philsys|national id|date of birth|birth ?date|"
                               r"driver'?s licen[cs]e|passport no|tin no|sss no|philhealth|umid|postal id)\b",
                               re.I)),
    ("code", re.compile(r"(\bdef \w+\(|\bfunction\b|\bimport \w|\bconst \w+ ?=|=>|#include|\bpublic static\b|"
                        r"\b(public|private|protected) (class|interface|void|static|abstract|final|int|String)\b|"
                        r"\binterface \w+|\bclass \w+ ?[:{(]|\bconsole\.log\b|System\.out\.print|</?\w+>|"
                        r"\bTraceback\b|\bnpm (run|install)\b|\bpip install\b|\bgit (commit|push|clone)\b|"
                        r"\bSELECT .+ FROM\b)")),
    ("error", re.compile(r"\b(error|exception|failed|failure|not found|404|500 internal|access denied|"
                         r"blue screen|stopped working|is not responding|0x[0-9a-f]{6,})\b", re.I)),
]


def rule_tags(text: str) -> list[str]:
    return [tag for tag, rx in _RULES if rx.search(text or "")]


def _looks_like_code(text: str) -> bool:
    return sum((text or "").count(c) for c in "{};=()<>") >= 6


def keep_reason(tags: list[str], personal: bool) -> str | None:
    """Why this screenshot is never suggested (None = it may be)."""
    for t in tags:
        if t in KEEP_TAGS:
            return KEEP_TAGS[t]
    if personal:
        return "Looks personal"
    return None


# --------------------------------------------------------------------------- #
# Picture facts (Pillow)
# --------------------------------------------------------------------------- #
def _image():
    from PIL import Image, ImageStat  # noqa: F401 - imported lazily (optional dependency)

    return Image, ImageStat


def fingerprint(path: str) -> dict:
    """dHash (64-bit hex), size, and a blank measure. Opens the file read-only."""
    Image, ImageStat = _image()
    with Image.open(path) as im:
        w, h = im.size
        g = im.convert("L")
        std = ImageStat.Stat(g.resize((min(w, 256), min(h, 256)))).stddev[0]
        px = list(g.resize((9, 8)).tobytes())       # 72 grayscale bytes, row by row
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (px[row * 9 + col] > px[row * 9 + col + 1])
    return {"dhash": f"{bits:016x}", "width": w, "height": h, "stddev": float(std), "blank": std < BLANK_STDDEV}


def hamming(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def text_similarity(a: str, b: str) -> float:
    a, b = " ".join((a or "").split()).lower(), " ".join((b or "").split()).lower()
    if not a and not b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def near_duplicate(x: dict, y: dict) -> bool:
    """Same picture AND same text: similar UI with different content (two chats) is NOT a duplicate."""
    if not x.get("dhash") or not y.get("dhash"):
        return False
    if (x.get("width"), x.get("height")) != (y.get("width"), y.get("height")):
        return False
    return hamming(x["dhash"], y["dhash"]) <= 4 and text_similarity(x.get("ocr_text"), y.get("ocr_text")) >= 0.9


def _downscaled_png(path: str, limit: int) -> bytes | None:
    """PNG bytes of the image shrunk to ``limit`` px on its longest side (None if already small)."""
    Image, _ = _image()
    with Image.open(path) as im:
        if max(im.size) <= limit:
            return None
        im = im.convert("RGB")
        im.thumbnail((limit, limit))
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()


# --------------------------------------------------------------------------- #
# OCR (Windows, offline)
# --------------------------------------------------------------------------- #
def ocr_available() -> bool:
    try:
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine

        return bool(OcrEngine.is_language_supported(Language(OCR_LANG))) or \
            len(OcrEngine.available_recognizer_languages) > 0
    except Exception:  # noqa: BLE001 - optional dependency / not Windows
        return False


async def _ocr_async(data: bytes) -> str:
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(data)
    await writer.store_async()
    await writer.flush_async()
    writer.detach_stream()
    stream.seek(0)
    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()
    engine = None
    if OcrEngine.is_language_supported(Language(OCR_LANG)):
        engine = OcrEngine.try_create_from_language(Language(OCR_LANG))
    if engine is None:
        langs = list(OcrEngine.available_recognizer_languages)
        engine = OcrEngine.try_create_from_language(langs[0]) if langs else None
    if engine is None:
        raise RuntimeError("Windows has no text-recognition language installed")
    result = await engine.recognize_async(bitmap)
    return "\n".join(line.text for line in result.lines)


def ocr(path: str) -> str:
    """Text in the image, read by Windows' offline OCR. The file is only read."""
    import asyncio

    data = _downscaled_png(path, OCR_MAX) or Path(path).read_bytes()
    return asyncio.run(_ocr_async(data)).strip()


# --------------------------------------------------------------------------- #
# Vision (local Ollama)
# --------------------------------------------------------------------------- #
VISION_PROMPT = (
    "You look at ONE screenshot from the user's own laptop. Reply with one JSON object and nothing else, "
    "with these keys:\n"
    "- caption: what the screenshot shows, in at most 12 words\n"
    "- tags: a list of 1 to 3 of these words (pick the best fits; use other only if none fits):\n"
    + "".join(f"    {t}: {TAG_HELP[t]}\n" for t in TAGS)
    + "- personal: true if it shows private information (money, IDs, addresses, private chats, passwords, grades), "
    "else false\n"
    "Use the tag blank only for an empty or almost empty screen. Text read from it (may be partial):\n"
)


def vision_model(conn: sqlite3.Connection, *, installed: list[str] | None = None) -> str | None:
    """The vision model to use, or None (text-only). ``vision_model`` setting: auto | <name> | off."""
    setting = str(db.get_setting(conn, "vision_model") or "auto").strip()
    if setting.lower() in ("off", "none", "false", "0"):
        return None
    if installed is None:
        try:
            installed = llm.installed_models(db.get_setting(conn, "ollama_url"))
        except Exception:  # noqa: BLE001 - Ollama not running
            return None
    names = {m.lower() for m in installed}
    if setting.lower() != "auto":
        return setting if setting.lower() in names or f"{setting.lower()}:latest" in names else None
    for m in VISION_MODELS:
        if m in names or f"{m}:latest" in names:
            return m
    return None


def _parse_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return {}
    try:
        d = json.loads(m.group(0))
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def describe(conn: sqlite3.Connection, path: str, text: str, model: str, *, timeout: float = 120.0) -> dict:
    """Ask the local vision model for a caption, tags and a personal flag."""
    data = _downscaled_png(path, VISION_MAX) or Path(path).read_bytes()
    msg = {"role": "user", "content": VISION_PROMPT + (text or "(none)")[:1500],
           "images": [base64.b64encode(data).decode("ascii")]}
    url = db.get_setting(conn, "ollama_url")
    try:
        out = llm.chat(url, model, [msg], timeout=timeout)
    except llm.LLMError as e:
        # Ollama's GPU runner sometimes goes bad after many images and only prints "@@@@"
        # ("token repeat limit reached", HTTP 500). A fresh load fixes it: unload, retry once.
        if getattr(e, "code", None) != "http" and "HTTP" not in str(e):
            raise
        llm.unload(url, model)
        out = llm.chat(url, model, [msg], timeout=timeout)
    d = _parse_json(out.get("content", ""))
    tags = [t for t in (d.get("tags") or []) if isinstance(t, str) and t in TAGS][:3]
    caption = " ".join(str(d.get("caption") or "").split())[:120]
    if caption.startswith("<") or "12 words" in caption.lower():      # the model echoed the instructions
        caption = ""
    return {"caption": caption, "tags": tags, "personal": bool(d.get("personal"))}


# --------------------------------------------------------------------------- #
# Which files, and the cache
# --------------------------------------------------------------------------- #
def candidates(ctx: Context, conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Scanned screenshots: label 'screenshot', or any image inside the Screenshots folder."""
    shots = ctx.folders.get("Screenshots")
    rows = conn.execute("SELECT * FROM files WHERE cloud_only = 0 AND size > 0").fetchall()
    # The folder is resolved once; file paths come from the scanner (real folders, links never
    # followed), so comparing the text is enough and saves a disk lookup per picture.
    roots: tuple[str, ...] = ()
    if shots is not None:
        forms = {os.path.abspath(shots)}
        try:
            forms.add(str(Path(shots).resolve()))
        except OSError:
            pass
        roots = tuple(os.path.normcase(f).rstrip("\\/") + os.sep for f in forms)
    out = []
    for r in rows:
        if (r["ext"] or "").lower() not in IMAGE_EXT:
            continue
        inside = bool(roots) and os.path.normcase(os.path.abspath(r["path"])).startswith(roots)
        if r["label"] == "screenshot" or inside:
            out.append(r)
    return out


def pending_ids(ctx: Context, conn: sqlite3.Connection) -> list[int]:
    """Screenshots not analyzed yet, or changed since they were (cheap: no file is read)."""
    have = {r["file_id"]: r["analyzed_at"] or 0 for r in conn.execute("SELECT file_id, analyzed_at FROM screens")}
    return [r["id"] for r in candidates(ctx, conn)
            if r["id"] not in have or (r["mtime_ns"] or 0) / 1e9 > have[r["id"]]]


def find_new(ctx: Context, conn: sqlite3.Connection) -> dict:
    """Look in the Screenshots folder only, so new screenshots show up without a full scan.

    The pictures are only listed (never opened or changed); the file index is updated for that
    folder alone, like the Downloads watcher does. A missing folder, or one outside the scan
    folders, is skipped quietly."""
    from . import scanner

    folder = ctx.folders.get("Screenshots")
    if folder is None or not Path(folder).is_dir():
        return {"found": 0, "pending": 0, "folder": None, "skipped": "No Screenshots folder found."}
    try:
        res = scanner.scan(ctx, conn, roots=[Path(folder)])
        # a one-folder look is not "the last scan" the Overview and the assistant talk about
        conn.execute("UPDATE scans SET status = 'folder' WHERE id = ?", (res.scan_id,))
        conn.commit()
    except ValueError:
        return {"found": 0, "pending": 0, "folder": str(folder),
                "skipped": "The Screenshots folder isn't inside a scan folder."}
    return {"found": res.files_new, "pending": len(pending_ids(ctx, conn)), "folder": str(folder)}


def content_hash(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class ScreenInfo:
    file_id: int
    path: str
    name: str
    size: int
    mtime: float
    content_hash: str
    caption: str
    tags: list[str]
    personal: bool
    kept_reason: str | None
    width: int
    height: int
    blank: bool
    model: str | None
    analyzed_at: float


def _info(r: sqlite3.Row) -> ScreenInfo:
    tags = json.loads(r["tags"] or "[]")
    return ScreenInfo(r["file_id"], r["path"], r["name"], r["size"], r["mtime_ns"] / 1e9, r["content_hash"],
                      r["caption"] or "", tags, bool(r["personal"]), keep_reason(tags, bool(r["personal"])),
                      r["width"] or 0, r["height"] or 0, bool(r["blank"]), r["model"], r["analyzed_at"])


_JOIN = """SELECT s.*, f.path, f.name, f.size, f.mtime_ns FROM screens s JOIN files f ON f.id = s.file_id"""


def listing(conn: sqlite3.Connection, tag: str | None = None) -> list[ScreenInfo]:
    out = [_info(r) for r in conn.execute(_JOIN + " ORDER BY f.mtime_ns DESC")]
    return [s for s in out if tag is None or tag in s.tags]


def get(conn: sqlite3.Connection, name_or_path: str) -> ScreenInfo | None:
    q = str(name_or_path).strip().lower()
    rows = [r for r in conn.execute(_JOIN) if r["path"].lower() == q or r["name"].lower() == q]
    if not rows:
        rows = [r for r in conn.execute(_JOIN) if q and q in r["name"].lower()]
    return _info(rows[0]) if len(rows) == 1 else None


def search(conn: sqlite3.Connection, query: str, limit: int = 20) -> list[ScreenInfo]:
    """Find screenshots by words in their text, caption or tags (all words must match). Read-only."""
    words = [w for w in re.findall(r"[\w₱]+", query.lower()) if len(w) > 1]
    if not words:
        return []
    hits = []
    for r in conn.execute(_JOIN + " ORDER BY f.mtime_ns DESC"):
        hay = " ".join([r["ocr_text"] or "", r["caption"] or "", r["tags"] or "", r["name"]]).lower()
        if all(w in hay for w in words):
            hits.append(_info(r))
            if len(hits) >= limit:
                break
    return hits


def ocr_text(conn: sqlite3.Connection, file_id: int) -> str:
    """The stored OCR text of one screenshot (for the human who asks; never shown in lists)."""
    r = conn.execute("SELECT ocr_text FROM screens WHERE file_id = ?", (file_id,)).fetchone()
    return (r["ocr_text"] or "") if r else ""


def thumbs_dir(ctx: Context) -> Path:
    return ctx.data_dir / "thumbs"


def thumbnail(ctx: Context, info: ScreenInfo) -> str | None:
    """A small cached JPEG for display (``~/.linis/thumbs/<hash>.jpg``). Never touches the original."""
    out = thumbs_dir(ctx) / f"{info.content_hash}.jpg"
    if out.is_file():
        return str(out)
    try:
        Image, _ = _image()
        out.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(info.path) as im:
            im = im.convert("RGB")
            im.thumbnail((THUMB, THUMB))
            im.save(out, "JPEG", quality=80)
        return str(out)
    except Exception:  # noqa: BLE001 - missing/unreadable file: no thumbnail
        return None


def forget(ctx: Context, conn: sqlite3.Connection) -> int:
    """Erase everything the analyzer stored (text, captions, tags, thumbnails)."""
    n = conn.execute("SELECT COUNT(*) FROM screens").fetchone()[0]
    conn.execute("DELETE FROM screens")
    conn.commit()
    shutil.rmtree(thumbs_dir(ctx), ignore_errors=True)
    audit.log(ctx, "screens_forget", rows=n)
    return n


# --------------------------------------------------------------------------- #
# Analyze
# --------------------------------------------------------------------------- #
@dataclass
class AnalyzeResult:
    done: int = 0
    skipped: int = 0                         # already analyzed, unchanged
    failed: list[tuple[str, str]] = field(default_factory=list)
    vision_model: str | None = None
    ocr: bool = True
    message: str = ""
    seconds: float = 0.0
    cancelled: bool = False
    vision_failed: int = 0                   # text was read, the picture description failed (retried next run)


def analyze(ctx: Context, conn: sqlite3.Connection, *, vision: bool = True, limit: int | None = None,
            redo: bool = False, progress: Progress | None = None, cancel: Callable[[], bool] | None = None,
            ocr_fn: Callable[[str], str] | None = None,
            describe_fn: Callable[[str, str, str], dict] | None = None,
            model: str | None = None, refresh: bool = True) -> AnalyzeResult:
    """Analyze new or changed screenshots. Read-only on the files; writes only the ``screens`` table.

    ``ocr_fn(path)`` and ``describe_fn(path, text, model)`` are for tests.
    """
    t0 = time.monotonic()
    res = AnalyzeResult()
    if ocr_fn is None:
        if ocr_available():
            ocr_fn = ocr
        else:
            res.ocr = False
            ocr_fn = lambda p: ""  # noqa: E731
    if vision:
        res.vision_model = model or vision_model(conn)
    if res.vision_model and describe_fn is None:
        describe_fn = lambda p, t, m: describe(conn, p, t, m)  # noqa: E731

    have = {r["file_id"]: (r["content_hash"], r["model"])
            for r in conn.execute("SELECT file_id, content_hash, model FROM screens")}
    todo: list[tuple[sqlite3.Row, str]] = []
    for r in candidates(ctx, conn):
        try:
            h = content_hash(r["path"])
        except OSError as e:
            res.failed.append((r["path"], str(e)))
            continue
        prev = have.get(r["id"])
        # unchanged, and (no model now, or it already got a picture description)
        if not redo and prev and prev[0] == h and (not res.vision_model or prev[1]):
            res.skipped += 1
            continue
        todo.append((r, h))
    if limit is not None:
        todo = todo[:max(0, limit)]

    for i, (r, h) in enumerate(todo, 1):
        if cancel and cancel():
            res.cancelled = True
            break
        if progress:
            progress(i, len(todo), r["path"])
        try:
            fp = fingerprint(r["path"])
            text = ocr_fn(r["path"]) or ""
            d = {"caption": "", "tags": [], "personal": False}
            used_model = None
            if res.vision_model and describe_fn is not None:
                try:
                    d = describe_fn(r["path"], text, res.vision_model) or d
                    used_model = res.vision_model
                except Exception as e:  # noqa: BLE001 - one bad answer must not stop the run
                    res.vision_failed += 1
                    if res.vision_failed <= 20:
                        res.failed.append((r["path"], f"vision: {e}"))
            # "code"/"error" from the model only count when the text backs them up (the small model
            # over-uses them); keeping too much is the safe side, so code punctuation is enough
            backed = _looks_like_code(text)
            model_tags = [t for t in d.get("tags", []) if t in TAGS and (t not in TEXT_ONLY_TAGS or
                                                                         (t == "code" and backed))]
            tags = list(dict.fromkeys(rule_tags(text) + model_tags))
            if fp["blank"] and not text.strip():
                tags = ["blank"] + [t for t in tags if t != "blank"]
            elif "blank" in tags and text.strip():
                tags.remove("blank")
            if len(tags) > 1 and "other" in tags:
                tags.remove("other")
            if not tags:
                tags = ["other"]
            conn.execute(
                """INSERT INTO screens(file_id, content_hash, ocr_text, caption, tags, personal, dhash, width, height,
                                       blank, model, analyzed_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(file_id) DO UPDATE SET content_hash=excluded.content_hash, ocr_text=excluded.ocr_text,
                     caption=excluded.caption, tags=excluded.tags, personal=excluded.personal, dhash=excluded.dhash,
                     width=excluded.width, height=excluded.height, blank=excluded.blank, model=excluded.model,
                     analyzed_at=excluded.analyzed_at""",
                (r["id"], h, text, d.get("caption", ""), json.dumps(tags), int(bool(d.get("personal"))),
                 fp["dhash"], fp["width"], fp["height"], int(fp["blank"]), used_model, time.time()))
            conn.commit()
            res.done += 1
        except Exception as e:  # noqa: BLE001 - unreadable image etc.: report, go on
            res.failed.append((r["path"], str(e)))

    # forget rows whose file is gone from the scan
    conn.execute("DELETE FROM screens WHERE file_id NOT IN (SELECT id FROM files)")
    conn.commit()
    if refresh:
        from . import evidence

        evidence.refresh(ctx, conn)
    res.seconds = time.monotonic() - t0
    parts = [f"Analyzed {res.done} screenshot(s)"]
    if res.skipped:
        parts.append(f"{res.skipped} unchanged")
    unreadable = len([1 for _, e in res.failed if not e.startswith("vision:")])
    if unreadable:
        parts.append(f"{unreadable} couldn't be read")
    if res.vision_failed:
        parts.append(f"{res.vision_failed} got only their text read (the picture step failed; "
                     "they're retried next time)")
    msg = ", ".join(parts) + "."
    if vision and not res.vision_model:
        msg += " No local vision model found, so only the text was read (ollama pull qwen2.5vl:3b)."
    if not res.ocr:
        msg += " Windows text recognition isn't available, so text wasn't read."
    if res.cancelled:
        msg += " Stopped early; run it again to continue."
    res.message = msg
    audit.log(ctx, "screens_analyze", done=res.done, skipped=res.skipped, failed=len(res.failed),
              model=res.vision_model, cancelled=res.cancelled)
    return res


def status(ctx: Context, conn: sqlite3.Connection) -> dict:
    """Counts for the CLI, the app and the assistant."""
    total = len(candidates(ctx, conn))
    rows = listing(conn)
    by_tag: dict[str, int] = {}
    for s in rows:
        for t in s.tags:
            by_tag[t] = by_tag.get(t, 0) + 1
    sug = conn.execute(
        """SELECT COUNT(*), COALESCE(SUM(f.size),0) FROM suggestions s JOIN files f ON f.id = s.file_id
           WHERE s.kind = 'screenshot'""").fetchone()
    return {"total": total, "analyzed": len(rows), "pending": max(0, total - len(rows)),
            "kept": sum(1 for s in rows if s.kept_reason), "by_tag": dict(sorted(by_tag.items(), key=lambda x: -x[1])),
            "suggested": sug[0], "suggested_bytes": sug[1], "ocr": ocr_available(),
            "vision_model": vision_model(conn)}


def screen_rows(conn: sqlite3.Connection) -> dict[int, dict]:
    """file_id -> stored analysis (for evidence)."""
    out = {}
    for r in conn.execute("SELECT * FROM screens"):
        d = dict(r)
        d["tags"] = json.loads(d["tags"] or "[]")
        out[d["file_id"]] = d
    return out

