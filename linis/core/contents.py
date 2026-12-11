"""What is inside a folder or a file, in plain words. (Read-only.)

Used by ``linis storage --in <folder>``, ``linis browse`` and the chat assistant.

Safety:
- Folders: only ``os.scandir`` / ``stat`` metadata. Files are never opened while
  walking a folder, and links / junctions are never followed.
- Files: a one-line content preview comes from ``summarize.peek`` (first lines of
  text / PDF / Word, image size, zip index), but ONLY for files that pass the same
  hard rules as cleaning: never secrets, programming files, files in a protected
  project, hidden dotfolders, links, system / app folders or cloud-only OneDrive
  files. Outside the folders Linis cleans, only plain documents and media are
  previewed. Everything else gets metadata plus the reason it was not opened.
- Big folders are walked under a time budget; past it the numbers are an
  estimate from the files sampled so far (and say so).
"""

from __future__ import annotations

import json
import os
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from . import classifier, safety, storage, summarize
from .config import Context, canonical, is_within

DAY = 86400.0
MAX_LINE = 120
MIN_SAMPLE = 256  # entries always looked at, even with no time left (so an estimate means something)

NOUNS = {
    "image": ("photo", "photos"), "screenshot": ("screenshot", "screenshots"), "video": ("video", "videos"),
    "audio": ("audio file", "audio files"), "document": ("document", "documents"),
    "installer": ("installer", "installers"), "archive": ("archive", "archives"),
    "code": ("code file", "code files"), "program": ("program file", "program files"),
    "junk": ("temporary file", "temporary files"), "other": ("other file", "other files"),
}

TEMP_TEXT = "Not by Linis: use Settings > System > Storage > Temporary files"
LINK_TEXT = "link or junction (not followed)"


@dataclass
class ItemSummary:
    name: str
    path: str
    is_dir: bool
    size: int
    mtime: float
    summary: str
    files: int = 0
    folders: int = 0
    hint: str | None = None
    can_clean: str = ""
    # Extra detail (optional for callers).
    label: str = ""                      # files: classifier label
    estimated: bool = False              # folders: walk stopped at the time budget
    opened: bool = False                 # files: content was previewed
    not_opened: str | None = None        # files: why the content was not read
    confidence: str | None = None        # files: Linis's suggestion, if any
    reasons: list[str] = field(default_factory=list)
    biggest: list[tuple[str, int]] = field(default_factory=list)  # folders: 3 biggest children


# --------------------------------------------------------------------------- #
# Where is this? (cached rules shared by every item in one listing)
# --------------------------------------------------------------------------- #
class _Env:
    def __init__(self, ctx: Context | None, conn=None) -> None:
        if ctx is None:
            from .config import make_context

            ctx = make_context()
        self.ctx = ctx
        self.roots = safety.scan_roots(ctx, conn)
        self.system = [canonical(d) for d in safety.system_dirs(ctx)]
        self.temp = ctx.home / "AppData" / "Local" / "Temp"
        self._repo: dict[str, Path | None] = {}
        self._link: dict[str, bool] = {}

    def repo(self, folder: Path) -> Path | None:
        k = os.path.normcase(str(folder))
        if k not in self._repo:
            if safety.has_git(folder):
                self._repo[k] = folder
            else:
                self._repo[k] = None if folder.parent == folder else self.repo(folder.parent)
        return self._repo[k]

    def through_link(self, p: Path) -> bool:
        """Is ``p`` itself, or any folder above it, a link / junction?"""
        k = os.path.normcase(str(p))
        if k not in self._link:
            self._link[k] = safety.is_link(p) or (p.parent != p and self.through_link(p.parent))
        return self._link[k]

    def root(self, p: Path) -> Path | None:
        return next((r for r in self.roots if is_within(p, r)), None)

    def in_system(self, p: Path) -> bool:
        return any(is_within(p, d) for d in self.system)

    def dot_part(self, p: Path, root: Path | None) -> bool:
        base = root if root is not None else Path(p.anchor)
        try:
            parts = p.relative_to(base).parts if p != base else ()
        except ValueError:
            parts = p.parts[1:]
        return any(x.startswith(".") for x in parts)

    def outside_text(self, p: Path) -> str:
        if is_within(p, self.temp):
            return TEMP_TEXT
        if self.in_system(p):
            return "Not by Linis: Windows or app folder (view only)"
        return "Not by Linis: view only (outside the folders Linis cleans)"


def _abs(path) -> Path:
    return Path(os.path.normpath(os.path.abspath(path)))  # keeps links visible


def _clip(text: str, n: int = MAX_LINE) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _pct(part: int, whole: int) -> int:
    return round(100 * part / whole) if whole else 0


# --------------------------------------------------------------------------- #
# Folders
# --------------------------------------------------------------------------- #
def _type_mix(labels: Counter, exts: Counter, nfiles: int) -> str:
    if not nfiles:
        return ""
    vague = labels["other"] + labels["program"] + labels["junk"]
    if vague * 2 >= nfiles and exts:
        top = [e if e != "(none)" else "no-extension" for e, _ in exts.most_common(2)]
        return f"mostly {' and '.join(top)} files"
    parts = []
    for lab, n in labels.most_common(3):
        one, many = NOUNS.get(lab, ("file", "files"))
        parts.append(f"{n:,} {one if n == 1 else many}")
    return ", ".join(parts)


def _age_mix(old30: int, old90: int, total: int) -> str:
    if not total:
        return ""
    if old90 and _pct(old90, total):
        return f"{_pct(old30, total)}% older than 30 days ({_pct(old90, total)}% older than 90)"
    if old30 and _pct(old30, total):
        return f"{_pct(old30, total)}% older than 30 days"
    return "all changed in the last 30 days"


def _folder(env: _Env, path: Path, budget: float, now: float | None = None) -> ItemSummary:
    now = now or time.time()
    name = path.name or str(path)
    try:
        st = os.lstat(path)
    except OSError as e:
        return ItemSummary(name, str(path), True, 0, 0.0, f"could not read: {e.strerror}", can_clean="No: unreadable")
    if env.through_link(path):
        return ItemSummary(name, str(path), True, 0, st.st_mtime, LINK_TEXT, can_clean=f"No: {LINK_TEXT}")

    deadline = time.monotonic() + max(0.0, budget)
    total = nfiles = nfolders = errors = repos = seen = 0
    old30 = old90 = 0
    labels: Counter = Counter()
    exts: Counter = Counter()
    kids: Counter = Counter()
    estimated = False
    stack: list[tuple[str, str | None, bool]] = [(str(path), None, False)]
    while stack and not estimated:
        d, top, in_git = stack.pop()
        if seen >= MIN_SAMPLE and time.monotonic() > deadline:
            estimated = True
            break
        try:
            it = os.scandir(d)
        except OSError:
            errors += 1
            continue
        with it:
            for e in it:
                seen += 1
                if not (seen & 127) and seen >= MIN_SAMPLE and time.monotonic() > deadline:
                    estimated = True
                    break
                key = top if top is not None else e.name
                try:
                    if e.name == ".git":
                        repos += 1
                    if e.is_dir(follow_symlinks=False):
                        if storage._is_link(e):
                            continue
                        nfolders += 1
                        stack.append((e.path, key, in_git or e.name == ".git"))
                        continue
                    if e.is_symlink():
                        continue
                    s = e.stat(follow_symlinks=False)
                    size = s.st_size
                    if getattr(s, "st_file_attributes", 0) & storage.SPECIAL_ATTRS:
                        size = storage.allocated_size(e.path, size)
                    total += size
                    nfiles += 1
                    kids[key] += size
                    days = (now - s.st_mtime) / DAY
                    if days >= 30:
                        old30 += size
                    if days >= 90:
                        old90 += size
                    if not in_git:
                        labels[classifier.label(e.name, e.path, env.ctx)] += 1
                        exts[os.path.splitext(e.name)[1].lower() or "(none)"] += 1
                except OSError:
                    errors += 1

    if nfiles:
        bits = [f"{nfiles:,} file{'s' if nfiles != 1 else ''}"
                + (f" in {nfolders:,} folder{'s' if nfolders != 1 else ''}" if nfolders else "")]
    elif nfolders:
        bits = [f"{nfolders:,} empty folder{'s' if nfolders != 1 else ''}"]
    else:
        bits = ["empty folder"]
    for extra in (_type_mix(labels, exts, nfiles), _age_mix(old30, old90, total)):
        if extra:
            bits.append(extra)
    biggest = [(k, v) for k, v in kids.most_common(3) if v > 0]
    if len(kids) > 1 and biggest:
        bits.append("biggest: " + ", ".join(f"{_clip(k, 24)} {summarize.size_text(v)}" for k, v in biggest))
    if errors:
        bits.append(f"{errors} unreadable")
    text = " · ".join(bits)
    if estimated:
        text += f" (estimate: sampled {nfiles:,} files)"

    # Can Linis clean here?
    repo = env.repo(path)
    root = env.root(path)
    if repo is not None:
        can = f"No: protected project ({repo.name})"
    elif root is None:
        can = env.outside_text(path)
    elif env.dot_part(path, root):
        can = "No: hidden dotfolder (protected)"
    elif repos:
        can = "Partly: Linis can clean files here, but not the protected projects inside"
    else:
        can = "Yes: Linis can clean files here"
    return ItemSummary(name, str(path), True, total, st.st_mtime, text, files=nfiles, folders=nfolders,
                       hint=storage.hint_for(str(path)), can_clean=can, estimated=estimated, biggest=biggest)


def summarize_folder(path, *, time_budget: float = 2.0, ctx: Context | None = None) -> ItemSummary:
    """Size on disk, file/folder counts, type mix, age mix and biggest items of a folder.

    Metadata only; links are never followed. Stops at ``time_budget`` seconds and then
    says "(estimate: sampled N files)"."""
    p = _abs(path)
    env = _Env(ctx)
    if p.exists() and not p.is_dir() and not safety.is_link(p):
        return _file(env, None, p, do_peek=False)
    return _folder(env, p, time_budget)


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #
def _peek_line(pk: summarize.Peek) -> str:
    lines = [ln.strip() for ln in pk.lines if ln.strip()]
    if pk.kind == "binary":
        return "binary data (no text)"
    if pk.kind == "error":
        return "could not preview"
    if pk.kind == "image":
        return lines[0] if lines and "unknown" not in lines[0] else ""
    if pk.kind == "archive":
        return lines[0] if lines else ""
    if pk.kind == "pdf":
        head = lines[0] if lines else "PDF"
        return head + (f': "{_clip(lines[1], 50)}"' if len(lines) > 1 else "")
    if pk.kind in ("text", "docx"):
        if not lines or lines == ["(empty)"]:
            return "empty"
        return f'starts: "{_clip(lines[0], 60)}"'
    return ""


def _why_not(env: _Env, p: Path, label: str, attrs: int) -> tuple[str | None, str | None]:
    """(reason the file may not be cleaned, reason its content may not be opened)."""
    name = p.name
    root = env.root(p)
    hard = None
    if env.through_link(p):
        hard = "link or junction (not followed)"
    elif (repo := env.repo(p.parent)) is not None:
        hard = f"inside a protected project ({repo.name})"
    elif safety.is_secret_name(name):
        hard = "looks like a secret (keys, .env, passwords)"
    elif (pr := classifier.programming_reason(name, p)) is not None:
        hard = pr.split(" (")[0] + " (protected)"
    elif safety.is_cloud_only(attrs):
        hard = "cloud-only OneDrive file (opening it would download it)"
    elif env.dot_part(p.parent, root) or (root is not None and name.startswith(".")):
        hard = "in a hidden dotfolder (protected)"
    if hard is not None:
        return f"No: {hard}", hard
    if root is None:
        outside = env.outside_text(p)
        if env.in_system(p) or is_within(p, env.temp):
            return outside, "Windows / app file"
        if label not in classifier.PERSONAL:
            return outside, "outside your folders and not a photo, video or document"
        return outside, None
    return "Yes: Linis can clean it", None


def _file(env: _Env, conn, p: Path, *, st: os.stat_result | None = None, do_peek: bool = True,
          now: float | None = None) -> ItemSummary:
    now = now or time.time()
    try:
        st = st or os.lstat(p)
    except OSError as e:
        return ItemSummary(p.name, str(p), False, 0, 0.0, f"could not read: {e.strerror}", can_clean="No: unreadable")
    attrs = getattr(st, "st_file_attributes", 0)
    size = st.st_size
    if attrs & storage.SPECIAL_ATTRS:
        size = storage.allocated_size(str(p), size)
    label = classifier.label(p.name, p, env.ctx)
    can, why = _why_not(env, p, label, attrs)

    confidence, reasons = None, []
    if conn is not None:
        try:
            row = conn.execute(
                "SELECT s.confidence, s.reasons FROM files f LEFT JOIN suggestions s ON s.file_id = f.id "
                "WHERE f.path = ?", (str(p),)).fetchone()
        except Exception:
            row = None
        if row is not None and row[0]:
            confidence = row[0]
            try:
                reasons = [str(r) for r in json.loads(row[1] or "[]")]
            except ValueError:
                reasons = []

    head = [summarize.LABEL_NAMES.get(label, "File"), summarize.size_text(size), summarize.age_text(now - st.st_mtime)]
    content, opened = "", False
    if why is None and do_peek:
        content = _peek_line(summarize.peek(p, label, cloud_only=False, max_lines=3))
        opened = True
    elif why is not None:
        content = f"not opened: {why}"
    sugg = f"Linis suggests removing ({confidence}): {reasons[0] if reasons else ''}".rstrip(": ") if confidence else ""
    text = " · ".join(head)
    if content and sugg:  # share the line: content first (up to ~45 chars), then the suggestion
        content = _clip(content, max(20, min(len(content), 45, MAX_LINE - len(text) - 40)))
        sugg = _clip(sugg, max(30, MAX_LINE - len(text) - len(content) - 6))
    if content:
        text += " · " + _clip(content, max(12, MAX_LINE - len(text) - 3))
    if sugg:
        text += " · " + sugg
    return ItemSummary(p.name, str(p), False, size, st.st_mtime, _clip(text), hint=None, can_clean=can,
                       label=label, opened=opened, not_opened=why, confidence=confidence, reasons=reasons)


def summarize_file(path, *, ctx: Context | None = None, conn=None, peek: bool = True) -> ItemSummary:
    """Size, age, type, Linis's suggestion (if scanned) and a one-line content preview.

    The content is only previewed when the file passes the safety rules (see module doc);
    otherwise the summary says why it was not opened. ``peek=False``: metadata only."""
    p = _abs(path)
    env = _Env(ctx, conn)
    if p.is_dir() and not safety.is_link(p):
        return _folder(env, p, 2.0)
    return _file(env, conn, p, do_peek=peek)


# --------------------------------------------------------------------------- #
# A whole folder listing
# --------------------------------------------------------------------------- #
def list_with_summaries(path, *, ctx: Context | None = None, conn=None, limit: int | None = None,
                        time_budget: float = 6.0) -> list[ItemSummary]:
    """Every folder and file directly inside ``path``, each with a summary.

    Folders first, then files, each biggest first. With ``limit``, only the ``limit``
    biggest items overall are kept (so big files still show next to many folders).
    Folders share the time budget; file previews stop when it runs out (the
    file is then listed with metadata only)."""
    p = _abs(path)
    env = _Env(ctx, conn)
    start = time.monotonic()
    deadline = start + time_budget
    try:
        with os.scandir(p) as it:
            entries = list(it)
    except OSError:
        return []

    links: list[ItemSummary] = []
    dirs: list[os.DirEntry] = []
    files: list[tuple[os.DirEntry, os.stat_result]] = []
    for e in entries:
        try:
            if storage._is_link(e):
                st = e.stat(follow_symlinks=False)
                links.append(ItemSummary(e.name, e.path, True, 0, st.st_mtime, LINK_TEXT,
                                         can_clean=f"No: {LINK_TEXT}"))
            elif e.is_dir(follow_symlinks=False):
                dirs.append(e)
            else:
                files.append((e, e.stat(follow_symlinks=False)))
        except OSError:
            continue

    workers = 8
    per = max(0.05, time_budget * 0.9 * workers / max(workers, len(dirs)))

    def do_dir(e: os.DirEntry) -> ItemSummary:
        return _folder(env, Path(e.path), max(0.02, min(per, deadline - time.monotonic())))

    files.sort(key=lambda x: -x[1].st_size)
    if limit is not None:
        files = files[:limit]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(do_dir, e) for e in dirs]
        file_items = [_file(env, conn, Path(e.path), st=st, do_peek=time.monotonic() < deadline)
                      for e, st in files]
        dir_items = [f.result() for f in futs] + links

    items = dir_items + file_items
    if limit is not None:
        keep = {id(x) for x in sorted(items, key=lambda x: -x.size)[:limit]}
        items = [x for x in items if id(x) in keep]
    folders_out = sorted((x for x in items if x.is_dir), key=lambda x: -x.size)
    files_out = sorted((x for x in items if not x.is_dir), key=lambda x: -x.size)
    return folders_out + files_out
