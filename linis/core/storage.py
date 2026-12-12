"""``linis storage``: where is the disk space going? (Read-only.)

Linis only *cleans* your personal folders, but most of a full disk is usually
somewhere else: app caches, temp files, game data. This module measures that.

Safety (PRD S13):
- Only ``os.scandir`` / ``stat`` / ``GetCompressedFileSizeW`` are used: file contents are never read.
- Sizes are the space *actually used on disk* (sparse and compressed files count only what they
  occupy). A logical size can be far bigger: e.g. Google Play Games shows 86 GB but uses ~5 GB.
- Nothing here can delete, move or change anything. Hints are plain text that
  point to Windows' own tools or the app's own settings.
- Links and junctions are never followed.
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .config import Context

REPARSE = 0x400
AGE_BUCKETS = ("< 7 days", "7-30 days", "30-90 days", "> 90 days")
CACHE_NAME = "storage.json"

# (lowercase path fragment, advice). Text only: Linis never acts on these.
HINTS: tuple[tuple[str, str], ...] = (
    ("appdata\\local\\temp", "Temporary files. Clean them with Settings > System > Storage > Temporary files "
                            "(Windows skips files in use) or turn on Storage Sense."),
    ("local\\google", "Chrome data and Google Play Games on PC. Look inside with:  linis storage --in <this folder>"),
    ("google\\play games", "Google Play Games on PC (Android emulator). Its disk files are mostly empty space, "
                           "so uninstalling frees less than they look. Uninstall from Settings > Apps if unused."),
    ("appdata\\local\\capcut", "CapCut cache and projects. Clear the cache in CapCut's settings, or uninstall."),
    ("programdata\\mcafee", "McAfee data. Windows already includes Defender, so you can uninstall McAfee if unused."),
    ("local\\npm-cache", "npm download cache. Safe to clear: run  npm cache clean --force"),
    ("local\\docker", "Docker disk images. Run  docker system prune  (or use Docker Desktop > Troubleshoot > Clean)."),
    ("programs\\dockerdesktop", "Docker Desktop app."),
    (".ollama", "Downloaded Ollama models. See them with  ollama list  and remove one with  ollama rm <name>"),
    ("hiberfil.sys", "Hibernation file. Turn hibernation off or make it smaller in Big hidden files (linis system)."),
    ("pagefile.sys", "Windows virtual memory file. Leave it (Big hidden files explains it)."),
    ("ext4.vhdx", "A WSL/Docker disk image. It never shrinks by itself: compact it in Big hidden files (linis system)."),
    ("docker_data.vhdx", "Docker Desktop's disk image. Clear Docker in Caches, then compact it in Big hidden files."),
    ("$recycle.bin", "Your Recycle Bin: where Linis puts cleaned files. Empty it to really free the space."),
    ("c:\\windows", "Windows itself. Leave it."),
    ("microsoft visual studio", "Visual Studio. The Visual Studio Installer can remove workloads you don't use."),
    ("local\\packages", "Microsoft Store apps and their data. Uninstall apps you don't use from Settings > Apps."),
    ("local\\claude-data", "Claude app data."),
    ("local\\pip", "pip download cache. Safe to clear:  pip cache purge"),
    ("local\\yarn", "Yarn cache. Safe to clear:  yarn cache clean"),
    ("\\.gradle", "Gradle cache. Re-downloaded when needed."),
    ("\\.cache", "Tool caches (re-created when needed)."),
    ("\\downloads", "Your Downloads. Linis can clean this: run  linis scan  then  linis quick"),
    ("\\videos", "Your videos. Linis can find duplicates here: linis dupes"),
    ("microsoft office", "Microsoft Office."),
)


@dataclass
class Entry:
    path: str
    size: int
    files: int = 0
    hint: str | None = None


@dataclass
class Section:
    title: str
    path: str
    total: int
    entries: list[Entry] = field(default_factory=list)


@dataclass
class TempReport:
    path: str
    total: int = 0
    files: int = 0
    by_age: dict[str, int] = field(default_factory=dict)

    @property
    def old_bytes(self) -> int:
        return self.by_age.get("30-90 days", 0) + self.by_age.get("> 90 days", 0)


@dataclass
class StorageReport:
    created_at: float
    sandbox: bool
    drive_total: int | None
    drive_used: int | None
    sections: list[Section] = field(default_factory=list)
    temp: TempReport | None = None
    seconds: float = 0.0
    errors: int = 0

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, text: str) -> "StorageReport":
        d = json.loads(text)
        d["sections"] = [Section(s["title"], s["path"], s["total"], [Entry(**e) for e in s["entries"]])
                         for s in d["sections"]]
        d["temp"] = TempReport(**d["temp"]) if d.get("temp") else None
        return cls(**d)


def hint_for(path: str) -> str | None:
    """Advice for this folder. Only the LAST parts of the path count, so a folder that merely
    sits inside e.g. ``Temp`` doesn't inherit Temp's advice."""
    parts = [p for p in path.replace("/", "\\").lower().split("\\") if p]
    tail = "\\".join(parts[-3:])
    for fragment, text in HINTS:
        if tail.endswith(fragment.strip("\\")) or (len(parts) <= 2 and fragment in "\\".join(parts)):
            return text
    return None


# --------------------------------------------------------------------------- #
# Measuring
# --------------------------------------------------------------------------- #
if os.name == "nt":
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.GetCompressedFileSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    _k32.GetCompressedFileSizeW.restype = wintypes.DWORD

    def allocated_size(path: str, logical: int) -> int:
        """Bytes this file really occupies on disk (sparse / compressed / cloud placeholders are smaller)."""
        hi = wintypes.DWORD(0)
        lo = _k32.GetCompressedFileSizeW(path, ctypes.byref(hi))
        if lo == 0xFFFFFFFF and ctypes.get_last_error() != 0:
            return logical
        return (hi.value << 32) + lo
else:  # pragma: no cover
    def allocated_size(path: str, logical: int) -> int:
        return logical


# Files whose real size can differ from the logical one: sparse, compressed, or OneDrive placeholders.
SPECIAL_ATTRS = 0x200 | 0x800 | 0x1000 | 0x40000 | 0x400000


def _is_link(entry: os.DirEntry) -> bool:
    try:
        if entry.is_symlink():
            return True
        return bool(getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0) & REPARSE)
    except OSError:
        return True


def measure(path: str | os.PathLike[str], *, age_buckets: bool = False, now: float | None = None):
    """Total size, file count and (optionally) size per age bucket. Never follows links."""
    now = now or time.time()
    total = files = errors = 0
    ages: Counter = Counter()
    p = str(path)
    try:
        st = os.lstat(p)
    except OSError:
        return 0, 0, ages, 1
    if os.path.isfile(p) or not os.path.isdir(p):
        return allocated_size(p, st.st_size), 1, ages, 0
    if getattr(st, "st_file_attributes", 0) & REPARSE:
        return 0, 0, ages, 0
    stack = [p]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if not _is_link(e):
                                stack.append(e.path)
                        elif not e.is_symlink():
                            s = e.stat(follow_symlinks=False)
                            size = s.st_size
                            if getattr(s, "st_file_attributes", 0) & SPECIAL_ATTRS:
                                size = allocated_size(e.path, size)  # only these need the slower exact lookup
                            total += size
                            files += 1
                            if age_buckets:
                                days = (now - s.st_mtime) / 86400
                                ages[AGE_BUCKETS[0] if days < 7 else AGE_BUCKETS[1] if days < 30
                                     else AGE_BUCKETS[2] if days < 90 else AGE_BUCKETS[3]] += size
                    except OSError:
                        errors += 1
        except OSError:
            errors += 1
    return total, files, ages, errors


def _kids(path: Path, skip: frozenset[str] = frozenset()) -> list[Path]:
    try:
        return [Path(e.path) for e in os.scandir(path) if e.name.lower() not in skip]
    except OSError:
        return []


def leaf_paths(ctx: Context) -> list[Path]:
    """The folders measured separately; bigger folders are summed from these."""
    home = ctx.home
    appdata = home / "AppData"
    leaves: list[Path] = []
    if not ctx.sandbox:
        root = Path(ctx.system_drive + "\\")
        leaves += _kids(root, frozenset({"users", "program files", "program files (x86)", "programdata"}))
        leaves += _kids(root / "Users", frozenset({home.name.lower()}))
        for name in ("Program Files", "Program Files (x86)", "ProgramData"):
            leaves += _kids(root / name)
    leaves += _kids(home, frozenset({"appdata"}))
    leaves += _kids(appdata, frozenset({"local", "roaming"}))
    for sub in ("Local", "Roaming"):
        leaves += _kids(appdata / sub)
    return leaves


def _key(p: Path | str) -> str:
    return os.path.normcase(str(p))


def build_report(ctx: Context, progress=None, now: float | None = None) -> StorageReport:
    now = now or time.time()
    started = time.time()
    temp_dir = _key(ctx.home / "AppData" / "Local" / "Temp")
    leaves = leaf_paths(ctx)
    sizes: dict[str, int] = {}
    counts: dict[str, int] = {}
    temp = TempReport(path=str(ctx.home / "AppData" / "Local" / "Temp"))
    errors = 0
    stop = _key(Path(ctx.system_drive + "\\")) if not ctx.sandbox else None

    def work(leaf: Path):
        return leaf, measure(leaf, age_buckets=_key(leaf) == temp_dir, now=now)

    done = 0
    with ThreadPoolExecutor(max_workers=16) as pool:
        for leaf, (size, nfiles, ages, errs) in pool.map(work, leaves):
            errors += errs
            node = leaf
            while True:
                k = _key(node)
                sizes[k] = sizes.get(k, 0) + size
                counts[k] = counts.get(k, 0) + nfiles
                if node.parent == node or (stop and k == stop):
                    break
                node = node.parent
            if _key(leaf) == temp_dir:
                temp.total, temp.files = size, nfiles
                temp.by_age = {b: ages.get(b, 0) for b in AGE_BUCKETS}
            done += 1
            if progress:
                progress(done, len(leaves), str(leaf))

    def section(title: str, path: Path, top: int = 40) -> Section | None:
        if not path.is_dir():
            return None
        kids = [k for k in _kids(path) if _key(k) in sizes]
        kids.sort(key=lambda k: -sizes[_key(k)])
        entries = [Entry(str(k), sizes[_key(k)], counts.get(_key(k), 0), hint_for(str(k))) for k in kids[:top]]
        return Section(title, str(path), sizes.get(_key(path), sum(e.size for e in entries)), entries)

    home, appdata = ctx.home, ctx.home / "AppData"
    wanted = [("Your profile", home), ("AppData\\Local (app data and caches)", appdata / "Local"),
              ("AppData\\Roaming (app settings)", appdata / "Roaming")]
    if not ctx.sandbox:
        root = Path(ctx.system_drive + "\\")
        wanted = [("Whole drive", root)] + wanted + [
            ("Program Files", root / "Program Files"), ("Program Files (x86)", root / "Program Files (x86)"),
            ("ProgramData", root / "ProgramData")]
    sections = [s for s in (section(t, p) for t, p in wanted) if s is not None]

    total = used = None
    if not ctx.sandbox:
        try:
            u = shutil.disk_usage(ctx.system_drive + "\\")
            total, used = u.total, u.used
        except OSError:
            pass
    return StorageReport(time.time(), ctx.sandbox, total, used, sections, temp if temp.files else None,
                         time.time() - started, errors)


# --------------------------------------------------------------------------- #
# Cache (so the slow measurement isn't repeated every time)
# --------------------------------------------------------------------------- #
def cache_path(ctx: Context) -> Path:
    return ctx.data_dir / CACHE_NAME


def save(ctx: Context, report: StorageReport) -> None:
    ctx.data_dir.mkdir(parents=True, exist_ok=True)
    cache_path(ctx).write_text(report.to_json(), encoding="utf-8")


def load(ctx: Context) -> StorageReport | None:
    try:
        return StorageReport.from_json(cache_path(ctx).read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def children(path: str | os.PathLike[str], top: int = 40) -> Section:
    """Sizes of everything directly inside ``path`` (for ``linis storage --in``). Read-only."""
    p = Path(path)
    kids = _kids(p)
    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(lambda k: (k, measure(k)), kids))
    entries = [Entry(str(k), r[0], r[1], hint_for(str(k))) for k, r in results]
    entries.sort(key=lambda e: -e.size)
    return Section(p.name or str(p), str(p), sum(e.size for e in entries), entries[:top])
