"""Label files by what they are: installer, archive, document, image, ...

Labels come from the extension plus a few name/location hints. No file is
opened here.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from .config import Context, is_within

ARCHIVE = {".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".zst", ".iso", ".cab"}
DOCUMENT = {
    ".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".odt", ".ods", ".odp",
    ".txt", ".md", ".rtf", ".csv", ".epub", ".pages", ".key", ".numbers",
}
IMAGE = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".heif", ".svg", ".tif", ".tiff",
         ".ico", ".raw", ".cr2", ".nef", ".arw", ".dng", ".psd", ".avif"}
VIDEO = {".mp4", ".mkv", ".mov", ".avi", ".wmv", ".webm", ".flv", ".m4v", ".3gp", ".mpg", ".mpeg", ".ts"}
AUDIO = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma"}
CODE = {".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".c", ".cpp", ".h", ".hpp", ".cs", ".go", ".rs",
        ".rb", ".php", ".html", ".css", ".scss", ".json", ".yaml", ".yml", ".toml", ".ipynb", ".sql",
        ".sh", ".ps1", ".bat", ".kt", ".swift", ".dart", ".lua", ".ino", ".vue", ".svelte"}
INSTALLER_ALWAYS = {".msi", ".msix", ".msixbundle", ".appx", ".appxbundle"}
PARTIAL = {".crdownload", ".part", ".partial", ".download", ".opdownload", ".!ut", ".tmp", ".temp"}

_INSTALLER_HINT = re.compile(r"(setup|install|installer|x64|x86|amd64|arm64|win64|win32|\bv?\d+\.\d+)", re.I)
_SCREENSHOT_HINT = re.compile(r"^(screenshot|screen shot|screen_shot|capture|snip|scrn|screen recording)", re.I)

LABELS = ("installer", "archive", "document", "image", "screenshot", "video", "audio",
          "code", "junk", "program", "other")


def label(name: str, path: str | Path, ctx: Context) -> str:
    ext = os.path.splitext(name)[1].lower()
    lower = name.lower()
    if ext in PARTIAL or lower == "thumbs.db" or lower.startswith("~$") or ext == ".dmp":
        return "junk"
    if ext in INSTALLER_ALWAYS:
        return "installer"
    if ext == ".exe":
        downloads = ctx.folders.get("Downloads")
        directly_in_downloads = downloads is not None and os.path.normcase(str(Path(path).parent)) == os.path.normcase(str(downloads))
        if directly_in_downloads or (_INSTALLER_HINT.search(name) and not saved_webpage(path)):
            return "installer"
        return "program"
    if ext in ARCHIVE:
        return "archive"
    if ext in IMAGE:
        shots = ctx.folders.get("Screenshots")
        if _SCREENSHOT_HINT.match(name) or (shots is not None and is_within(Path(path), shots)):
            return "screenshot"
        return "image"
    if ext in VIDEO:
        return "video"
    if ext in AUDIO:
        return "audio"
    if ext in DOCUMENT:
        return "document"
    if ext in CODE:
        return "code"
    return "other"


PERSONAL = {"document", "image", "screenshot", "video", "audio"}


def folder_rank(path: str | Path, ctx: Context) -> int:
    """Lower = better place to KEEP a copy (Documents/Pictures/Videos > Desktop > other > Downloads)."""
    p = Path(path)
    for name, rank in (("Documents", 0), ("Pictures", 0), ("Videos", 0), ("Desktop", 1), ("Downloads", 3)):
        f = ctx.folders.get(name)
        if f is not None and is_within(p, f):
            return rank
    return 2


_PAGE_EXTS = (".html", ".htm", ".mhtml", ".xhtml")


def webpage_folder(path: str | Path) -> Path | None:
    """The ``Page_files`` folder this file sits in (a "Save page as" resources folder), if any."""
    for parent in list(Path(path).parents)[:6]:
        low = parent.name.lower()
        if any(low.endswith(suf) and len(low) > len(suf) for suf in ("_files", ".files")):
            return parent
    return None


def saved_webpage(path: str | Path) -> Path | None:
    """If this file belongs to a page saved with "Save page as" (``Page_files/...`` next to
    ``Page.html``), return that page. Those files look like junk (``*.js.download``) or
    duplicates, but deleting them breaks the saved page."""
    folder = webpage_folder(path)
    while folder is not None:
        stem = folder.name[: -len("_files")]
        for ext in _PAGE_EXTS:
            page = folder.parent / (stem + ext)
            if page.is_file():
                return page
        folder = webpage_folder(folder)  # nested _files folders
    return None
