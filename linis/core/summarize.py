"""Facts summaries: "what is this file?" in one line, without AI.

``facts_line`` is cheap (no file reads) and used in every listing.
``peek`` opens the file *read-only* to show a preview for ``linis show``.
Neither ever opens secrets or cloud-only placeholders.
"""

from __future__ import annotations

import logging

import os
import struct
import time
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from . import safety


def age_text(seconds: float) -> str:
    days = int(seconds // 86400)
    if days < 1:
        return "today"
    if days < 31:
        return f"{days} day{'s' if days != 1 else ''} old"
    months = days // 30
    if months < 12:
        return f"{months} month{'s' if months != 1 else ''} old"
    years = days / 365
    return f"{years:.1f} years old" if years < 10 else f"{int(years)} years old"


def size_text(n: int) -> str:
    v = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if v < 1024:
            return f"{v:.0f} {unit}" if unit == "B" else f"{v:.1f} {unit}"
        v /= 1024
    return f"{v:.1f} TB"


def zip_overview(path: str | Path, limit: int = 5000) -> dict | None:
    """Count files and dominant extension inside a .zip (reads only the index)."""
    try:
        with zipfile.ZipFile(path) as z:
            infos = [i for i in z.infolist()[:limit] if not i.is_dir()]
    except (OSError, zipfile.BadZipFile, RuntimeError):
        return None
    exts = Counter(os.path.splitext(i.filename)[1].lower() or "(none)" for i in infos)
    top = exts.most_common(1)[0][0] if exts else None
    code_like = {".py", ".js", ".ts", ".java", ".c", ".cpp", ".cs", ".go", ".rs", ".html", ".css"}
    kind = "source code" if top in code_like else None
    return {"files": len(infos), "top_ext": top, "kind": kind}


# --------------------------------------------------------------------------- #
# One-line facts
# --------------------------------------------------------------------------- #
LABEL_NAMES = {
    "installer": "Installer", "archive": "Archive", "document": "Document", "image": "Image",
    "screenshot": "Screenshot", "video": "Video", "audio": "Audio", "code": "Code",
    "junk": "Temporary file", "program": "Program", "other": "File",
}


def facts_line(row, *, now: float | None = None, extra: list[str] | None = None) -> str:
    """``row`` is a ``files`` table row (sqlite3.Row or dict)."""
    now = now or time.time()
    label = row["label"] or "other"
    parts = [LABEL_NAMES.get(label, "File"), size_text(row["size"]), age_text(now - row["mtime_ns"] / 1e9)]
    if row["onedrive"]:
        parts.append("OneDrive" + (" · cloud-only" if row["cloud_only"] else ""))
    if extra:
        parts.extend(extra)
    return " · ".join(parts)


# --------------------------------------------------------------------------- #
# Peek (linis show)
# --------------------------------------------------------------------------- #
@dataclass
class Peek:
    kind: str
    lines: list[str] = field(default_factory=list)


def _image_size(path: Path) -> tuple[int, int] | None:
    try:
        with open(path, "rb") as f:
            head = f.read(64 * 1024)
    except OSError:
        return None
    if head[:8] == b"\x89PNG\r\n\x1a\n" and len(head) >= 24:
        return struct.unpack(">II", head[16:24])
    if head[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(head):
            if head[i] != 0xFF:
                i += 1
                continue
            marker = head[i + 1]
            if marker in (0xC0, 0xC1, 0xC2):
                h, w = struct.unpack(">HH", head[i + 5 : i + 9])
                return w, h
            seg = struct.unpack(">H", head[i + 2 : i + 4])[0]
            i += 2 + seg
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return struct.unpack("<HH", head[6:10])
    return None


logging.getLogger("pypdf").setLevel(logging.ERROR)  # broken PDFs: no console noise


def peek(path: str | Path, label: str, *, cloud_only: bool = False, max_lines: int = 12) -> Peek:
    p = Path(path)
    if cloud_only:
        return Peek("cloud", ["Cloud-only OneDrive file — not opened (that would download it)."])
    if safety.is_secret_name(p.name):
        return Peek("secret", ["Looks like a secret — Linis never opens it."])
    ext = p.suffix.lower()
    try:
        if ext == ".zip":
            with zipfile.ZipFile(p) as z:
                names = [i.filename for i in z.infolist()]
            ov = zip_overview(p) or {}
            lines = [f"{ov.get('files', len(names))} files inside" + (f", mostly {ov['top_ext']}" if ov.get("top_ext") else "")]
            lines += [f"  {n}" for n in names[:max_lines]]
            if len(names) > max_lines:
                lines.append(f"  … and {len(names) - max_lines} more")
            return Peek("archive", lines)
        if ext == ".pdf":
            from pypdf import PdfReader

            r = PdfReader(str(p))
            meta = r.metadata or {}
            title = (meta.get("/Title") or "").strip() if hasattr(meta, "get") else ""
            text = (r.pages[0].extract_text() or "").strip() if r.pages else ""
            lines = [f"PDF · {len(r.pages)} page(s)" + (f" · title: {title}" if title else "")]
            lines += [ln for ln in text.splitlines() if ln.strip()][:max_lines]
            return Peek("pdf", lines)
        if ext == ".docx":
            import docx

            d = docx.Document(str(p))
            paras = [x.text.strip() for x in d.paragraphs if x.text.strip()]
            return Peek("docx", paras[:max_lines] or ["(no text)"])
        if label in ("image", "screenshot"):
            dims = _image_size(p)
            return Peek("image", [f"{dims[0]} × {dims[1]} pixels" if dims else "Image (size unknown)",
                                  "Use --open to view it in your default viewer."])
        if label in ("code", "document", "other", "junk") or ext in (".txt", ".md", ".log", ".csv", ".json"):
            with open(p, "rb") as f:
                raw = f.read(4096)
            if b"\x00" in raw[:1024]:
                return Peek("binary", ["Binary file — no text preview."])
            text = raw.decode("utf-8", errors="replace")
            return Peek("text", text.splitlines()[:max_lines] or ["(empty)"])
    except Exception as e:  # a preview must never crash the CLI
        return Peek("error", [f"Could not preview: {type(e).__name__}: {e}"])
    return Peek("none", ["No preview for this type. Use --open to open it."])
