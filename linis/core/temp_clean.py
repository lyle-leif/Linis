"""Old temporary files: find them (read-only), then delete only the ones the user picked (PRD S24).

Roots: the user's own Temp folder, plus ``C:\\Windows\\Temp`` only when the user turns
on the ``temp_windows`` setting (deleted through the admin helper, ``temp_helper``).

Hard guardrails, whatever the settings say:
* links and junctions are never followed or removed;
* anything in use is skipped (``inuse.InUse``), and a file that won't delete is reported;
* every item is checked again right before it is deleted (still there, still old,
  still inside its root, not a link, ``cleanup._hard_refusal``, not Linis's own data);
* the page sends item ids, never paths (S20); ``safety.check_path`` is not loosened.

Permanent deletion is the default (the user confirms with a button that shows the
size and says it can't be undone). ``destination="recycle"`` uses the Recycle Bin and
asks before anything too big would be deleted for good.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from . import audit, cleanup, db, recyclebin
from .config import Context, canonical, is_within
from .inuse import InUse

DAY = 86400
DAY_CHOICES = (1, 3, 7, 30, 0)          # 0 = everything that isn't in use
DESTINATIONS = ("permanent", "recycle")
AUTO_CHOICES = ("off", "weekly")
LABEL = "Old temporary files"
PLAN_FILE = "temp_plan.json"
SUMMARY_FILE = "temp_summary.json"        # the few numbers the Overview needs, without parsing the plan
PLAN_OPEN_FILES = 8                     # newest files per item asked about while planning (all again at delete time)
MAX_ITEMS = 150000                      # items kept in a plan (biggest first); the rest are summed only

# Owner guesses for the "biggest sources" strip: (lowercase name fragment, owner).
OWNERS: tuple[tuple[str, str], ...] = (
    ("vs_", "Visual Studio installer"), ("vstelem", "Visual Studio telemetry"), ("vsix", "VS Code / Visual Studio extensions"),
    ("msedge", "Microsoft Edge"), ("upd-edge", "Microsoft Edge update"), ("edge_", "Microsoft Edge"),
    ("chrome", "Google Chrome"), ("google", "Google"), ("docker", "Docker Desktop"), ("nvidia", "NVIDIA"),
    ("epson", "Epson"), ("discord", "Discord"), ("spotify", "Spotify"), ("steam", "Steam"), ("teams", "Microsoft Teams"),
    ("onedrive", "OneDrive"), ("office", "Microsoft Office"), ("wps", "WPS Office"), ("zoom", "Zoom"),
    ("capcut", "CapCut"), ("roblox", "Roblox"), ("python", "Python"), ("pip-", "pip"), ("npm-", "npm"),
    ("node", "Node.js"), ("pytest-of", "pytest"), ("claude", "Claude"), ("cursor", "Cursor"), ("code", "VS Code"),
    ("dotnet", ".NET"), ("nuget", "NuGet"), ("msi", "Windows Installer"), ("ns", "Installer (NSIS)"),
    ("is-", "Installer (Inno Setup)"), (".tmp", "Temporary file"), ("wct", "Windows"), ("mcafee", "McAfee"),
)


# ------------------------------------------------------------------ settings
def settings(conn) -> dict:
    def get(k, default):
        v = db.get_setting(conn, k)
        return default if v is None else v
    days = get("temp_older_days", 7)
    dest = get("temp_destination", "permanent")
    return {"older_days": days if days in DAY_CHOICES else 7,
            "destination": dest if dest in DESTINATIONS else "permanent",
            "never": [str(p) for p in get("temp_never", []) or []],
            "always": [str(p) for p in get("temp_always", []) or []],
            "windows": bool(get("temp_windows", False)),
            "auto": get("temp_auto", "off") if get("temp_auto", "off") in AUTO_CHOICES else "off"}


def set_setting(conn, key: str, value) -> dict:
    """Validated settings change. Keys: older_days, destination, never, always, windows, auto."""
    if key == "older_days":
        v = int(value)
        if v not in DAY_CHOICES:
            raise ValueError("older_days must be one of 1, 3, 7, 30, or 0 (everything not in use)")
        db.set_setting(conn, "temp_older_days", v)
    elif key == "destination":
        if value not in DESTINATIONS:
            raise ValueError("destination must be 'permanent' or 'recycle'")
        db.set_setting(conn, "temp_destination", value)
    elif key in ("never", "always"):
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            raise ValueError(f"{key} must be a list of folder paths")
        db.set_setting(conn, f"temp_{key}", value)
    elif key == "windows":
        db.set_setting(conn, "temp_windows", bool(value is True or str(value).lower() in ("true", "1", "on", "yes")))
    elif key == "auto":
        if value not in AUTO_CHOICES:
            raise ValueError("auto must be 'off' or 'weekly'")
        db.set_setting(conn, "temp_auto", value)
    else:
        raise KeyError(f"Unknown temp setting: {key}")
    return settings(conn)


def _add_to_list(conn, key: str, path: str) -> dict:
    s = settings(conn)
    lst = [p for p in s[key] if os.path.normcase(p) != os.path.normcase(path)] + [path]
    return set_setting(conn, key, lst)


def add_never(conn, path: str) -> dict:
    return _add_to_list(conn, "never", path)


def remove_never(conn, path: str) -> dict:
    s = settings(conn)
    return set_setting(conn, "never", [p for p in s["never"] if os.path.normcase(p) != os.path.normcase(path)])


# ------------------------------------------------------------------ roots
def user_temp(ctx: Context) -> Path:
    return ctx.home / "AppData" / "Local" / "Temp"


def windows_temp(ctx: Context) -> Path:
    if ctx.sandbox:
        return ctx.home / "Windows" / "Temp"
    return Path(os.environ.get("SystemRoot", ctx.system_drive + "\\Windows")) / "Temp"


def roots(ctx: Context, conn, *, include_windows: bool | None = None) -> list[Path]:
    win = settings(conn)["windows"] if include_windows is None else include_windows
    out = [user_temp(ctx)]
    if win:
        out.append(windows_temp(ctx))
    return [r for r in out if r.is_dir()]


# ------------------------------------------------------------------ data
@dataclass
class TempItem:
    id: int
    path: str
    root: str                 # which Temp root it is in
    top: str                  # top-level folder/file name inside the root (its "source")
    size: int
    files: int
    newest: float             # newest mtime/ctime inside
    owner: str = ""
    is_dir: bool = False
    selected: bool = True


@dataclass
class Source:
    name: str                 # top-level name inside the root
    owner: str
    size: int = 0             # everything in it
    old_bytes: int = 0        # what this plan can clean
    items: int = 0


@dataclass
class TempPlan:
    created_at: float
    days: int
    roots: list[str]
    items: list[TempItem] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    total_bytes: int = 0      # everything in the roots
    total_files: int = 0
    old_bytes: int = 0        # sum of items
    new_bytes: int = 0        # newer than the cutoff: left alone
    in_use_bytes: int = 0
    never_bytes: int = 0
    in_use: list[dict] = field(default_factory=list)    # [{"name", "why", "size"}]
    links: int = 0            # links/junctions skipped
    errors: int = 0           # folders that couldn't be read
    seconds: float = 0.0
    cancelled: bool = False
    truncated: int = 0        # items beyond MAX_ITEMS (summed in old_bytes, not listed)

    @property
    def cutoff(self) -> float:
        return cutoff_for(self.days, self.created_at)

    def by_id(self) -> dict[int, TempItem]:
        return {i.id: i for i in self.items}

    def to_dict(self) -> dict:
        d = asdict(self)
        d["cutoff"] = self.cutoff
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "TempPlan":
        d = dict(d)
        d.pop("cutoff", None)
        d["items"] = [TempItem(**i) for i in d.get("items", [])]
        d["sources"] = [Source(**s) for s in d.get("sources", [])]
        return cls(**d)


def cutoff_for(days: int, now: float | None = None) -> float:
    now = time.time() if now is None else now
    return now + 60 if days == 0 else now - days * DAY


def owner_guess(name: str, procs_by_stem: dict[str, str] | None = None) -> str:
    n = name.lower()
    stem = os.path.splitext(n)[0]
    if procs_by_stem and stem in procs_by_stem:
        return procs_by_stem[stem]
    for frag, who in OWNERS:
        if frag in n:
            return who
    return ""


# File-name hints for folders with random names (1opimmzi, p2rr0bio …): only names, never contents.
FILE_HINTS: tuple[tuple[str, str], ...] = (
    ("microsoft.visualstudio", "Visual Studio"), ("vs_installer", "Visual Studio installer"),
    ("msedge", "Microsoft Edge"), ("chrome", "Google Chrome"), ("docker", "Docker Desktop"),
    ("nvidia", "NVIDIA"), ("python", "Python"), ("node.exe", "Node.js"), ("electron", "an Electron app"),
    ("onedrive", "OneDrive"), ("teams", "Microsoft Teams"), ("office", "Microsoft Office"),
    ("dotnet", ".NET"), ("windowsdesktop", ".NET"), ("ffmpeg", "a video app"), ("capcut", "CapCut"),
    ("steam", "Steam"), ("discord", "Discord"), ("zoom", "Zoom"), ("wps", "WPS Office"),
)


def _owner_from_files(node: "_Node") -> str:
    names = " ".join(os.path.basename(f).lower() for _, f in node.newest_files)
    for frag, who in FILE_HINTS:
        if frag in names:
            return who + " (from file names)"
    return ""


def save(ctx: Context, plan: TempPlan) -> None:
    ctx.data_dir.mkdir(parents=True, exist_ok=True)
    (ctx.data_dir / PLAN_FILE).write_text(json.dumps(plan.to_dict()), encoding="utf-8")
    _save_summary(ctx, plan)


def _save_summary(ctx: Context, plan: TempPlan) -> None:
    try:
        (ctx.data_dir / SUMMARY_FILE).write_text(json.dumps(
            {"old_bytes": plan.old_bytes, "total_bytes": plan.total_bytes, "days": plan.days,
             "when": plan.created_at, "from": "plan"}), encoding="utf-8")
    except OSError:
        pass


def _saved_summary(ctx: Context) -> dict | None:
    """The summary file, unless the plan was written after it (or either is missing)."""
    try:
        path = ctx.data_dir / SUMMARY_FILE
        if path.stat().st_mtime_ns < (ctx.data_dir / PLAN_FILE).stat().st_mtime_ns:
            return None
        d = json.loads(path.read_text(encoding="utf-8"))
        return {k: d[k] for k in ("old_bytes", "total_bytes", "days", "when", "from")}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def load(ctx: Context) -> TempPlan | None:
    try:
        return TempPlan.from_dict(json.loads((ctx.data_dir / PLAN_FILE).read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, KeyError):
        return None


# ------------------------------------------------------------------ walking
def _is_link(path: str, st: os.stat_result | None = None) -> bool:
    try:
        st = st or os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _ftime(st: os.stat_result) -> float:
    c = getattr(st, "st_birthtime", None) or st.st_ctime
    return max(st.st_mtime, c)


@dataclass
class _Node:
    path: str
    is_dir: bool
    size: int = 0
    files: int = 0
    newest: float = 0.0
    links: int = 0
    errors: int = 0
    children: list["_Node"] = field(default_factory=list)
    newest_files: list[tuple[float, str]] = field(default_factory=list)  # up to N newest files (for in-use)


_KEEP_NEWEST = 64


def _walk(path: str, *, cancel: Callable[[], bool] | None, tick: Callable[[], None] | None,
          cutoff: float | None = None, entry: os.DirEntry | None = None, keep: bool = True) -> _Node | None:
    """Sizes and newest times of a file/folder tree, without following links. None = link/unreadable.
    ``entry``: its directory entry, whose stat Windows already gave us (no extra call per file)."""
    try:
        st = entry.stat(follow_symlinks=False) if entry is not None else os.lstat(path)
    except OSError:
        return None
    if _is_link(path, st):
        return None
    if not stat.S_ISDIR(st.st_mode):
        t = _ftime(st)
        return _Node(path, False, st.st_size, 1, t, newest_files=[(t, path)])
    node = _Node(path, True, newest=0.0)
    try:
        with os.scandir(path) as it:
            entries = list(it)
    except OSError:
        node.errors += 1
        node.newest = _ftime(st)
        return node
    seen = False
    for e in entries:
        if cancel is not None and cancel():
            break
        child = _walk(e.path, cancel=cancel, tick=tick, cutoff=cutoff, entry=e, keep=keep)
        if tick is not None:
            tick()
        if child is None:
            node.links += 1
            continue
        seen = True
        if keep:
            node.children.append(child)
        node.size += child.size
        node.files += child.files
        node.links += child.links
        node.errors += child.errors
        node.newest = max(node.newest, child.newest)
        node.newest_files.extend(child.newest_files)
        if len(node.newest_files) > _KEEP_NEWEST * 2:
            node.newest_files.sort(reverse=True)
            del node.newest_files[_KEEP_NEWEST:]
    if not seen:
        node.newest = _ftime(st)       # an empty folder: its own times
    node.newest_files.sort(reverse=True)
    del node.newest_files[_KEEP_NEWEST:]
    if cutoff is not None and node.newest < cutoff and node.links == 0:
        node.children = []             # all old: it goes as one piece, the parts aren't needed (saves memory)
    return node


def _old_subtrees(node: _Node, cutoff: float) -> list[_Node]:
    """All-old pieces of a tree: the whole node if it is all old, else its all-old parts."""
    if node.newest < cutoff and node.links == 0:
        return [node]
    if not node.is_dir:
        return []
    out: list[_Node] = []
    for c in node.children:
        out.extend(_old_subtrees(c, cutoff))
    return out


def _inside_any(path: str, folders: list[str]) -> bool:
    p = os.path.normcase(os.path.abspath(path))
    for f in folders:
        f = os.path.normcase(os.path.abspath(f))
        if p == f or p.startswith(f.rstrip("\\/") + os.sep):
            return True
    return False


def _contains_any(path: str, folders: list[str]) -> bool:
    p = os.path.normcase(os.path.abspath(path)).rstrip("\\/") + os.sep
    return any(os.path.normcase(os.path.abspath(f)).startswith(p) for f in folders)


def _protected(ctx: Context) -> list[str]:
    """Never touched: Linis's own data folder (and the sandbox marker)."""
    return [str(ctx.data_dir)]


# ------------------------------------------------------------------ plan
def plan(ctx: Context, conn, *, days: int | None = None, include_windows: bool | None = None,
         progress: Callable[[int, int, str], None] | None = None, cancel: Callable[[], bool] | None = None,
         inuse: InUse | None = None, now: float | None = None) -> TempPlan:
    """Read-only: what in Temp is old enough to go, grouped by source. Saved for execute()."""
    t0 = time.time()
    s = settings(conn)
    days = s["older_days"] if days is None else int(days)
    if days not in DAY_CHOICES:
        raise ValueError("days must be one of 1, 3, 7, 30, or 0")
    now = time.time() if now is None else now
    cut = cutoff_for(days, now)
    rts = roots(ctx, conn, include_windows=include_windows)
    p = TempPlan(created_at=now, days=days, roots=[str(r) for r in rts])
    inuse = inuse if inuse is not None else InUse(roots=[str(r) for r in rts])
    procs_by_stem = {os.path.splitext(pr.name)[0].lower(): os.path.splitext(pr.name)[0] for pr in inuse.procs}
    never = s["never"] + _protected(ctx)
    always = s["always"]

    tops: list[tuple[Path, os.DirEntry]] = []
    for r in rts:
        try:
            with os.scandir(r) as it:
                tops.extend((r, e) for e in it)
        except OSError:
            p.errors += 1
    n = len(tops)
    items: list[TempItem] = []
    candidates: list[tuple[_Node, Path, str, Source]] = []
    sources: dict[tuple[str, str], Source] = {}
    for i, (root, e) in enumerate(tops, 1):
        if cancel is not None and cancel():
            p.cancelled = True
            break
        if progress is not None:
            progress(i, n, e.name)
        node = _walk(e.path, cancel=cancel, tick=None, cutoff=None if _inside_any(e.path, always) else cut, entry=e)
        if node is None:
            p.links += 1
            continue
        p.total_bytes += node.size
        p.total_files += node.files
        p.links += node.links
        p.errors += node.errors
        src = sources.get((str(root), e.name))
        if src is None:
            who = owner_guess(e.name, procs_by_stem) or _owner_from_files(node)
            src = sources[(str(root), e.name)] = Source(e.name, who, node.size)
        if _inside_any(e.path, never) or _contains_any(e.path, _protected(ctx)):
            p.never_bytes += node.size
            continue
        forced = _inside_any(e.path, always)
        pieces = [node] if forced and node.links == 0 else _old_subtrees(node, cut)
        old_here = sum(x.size for x in pieces)
        p.new_bytes += node.size - old_here
        for x in pieces:
            if _contains_any(x.path, never) or _inside_any(x.path, never):
                p.never_bytes += x.size
                continue
            why = inuse.by_process(x.path)
            if why is not None:
                p.in_use_bytes += x.size
                p.in_use.append({"name": os.path.relpath(x.path, root), "why": why, "size": x.size})
                continue
            candidates.append((x, root, e.name, src))
    # Open files: one Restart Manager pass over every candidate (fast when nothing is open).
    if progress is not None and candidates:
        progress(n, n, "checking which files are open…")
    busy = inuse.open_in_many([[f for _, f in x.newest_files[:PLAN_OPEN_FILES]] for x, *_ in candidates],
                              cancel=cancel)
    for k, (x, root, top, src) in enumerate(candidates):
        if k in busy:
            p.in_use_bytes += x.size
            p.in_use.append({"name": os.path.relpath(x.path, root), "why": busy[k], "size": x.size})
            continue
        items.append(TempItem(0, x.path, str(root), top, x.size, x.files, x.newest, src.owner, x.is_dir))
        src.old_bytes += x.size
        src.items += 1
        p.old_bytes += x.size
    items.sort(key=lambda it: -it.size)
    if len(items) > MAX_ITEMS:
        p.truncated = len(items) - MAX_ITEMS
        dropped = items[MAX_ITEMS:]
        items = items[:MAX_ITEMS]
        p.old_bytes -= sum(d.size for d in dropped)
        for d in dropped:
            sources[(d.root, d.top)].old_bytes -= d.size
            sources[(d.root, d.top)].items -= 1
    for k, it in enumerate(items, 1):
        it.id = k
    p.items = items
    p.sources = sorted(sources.values(), key=lambda x: -x.size)[:40]
    p.in_use.sort(key=lambda d: -d["size"])
    p.in_use = p.in_use[:50]
    p.seconds = time.time() - t0
    audit.log(ctx, "temp_plan", days=days, roots=p.roots, items=len(items), old_bytes=p.old_bytes,
              new_bytes=p.new_bytes, in_use_bytes=p.in_use_bytes, cancelled=p.cancelled)
    return p


# ------------------------------------------------------------------ execute
@dataclass
class CleanResult:
    batch_id: int | None = None
    destination: str = "permanent"
    deleted: list[tuple[str, int]] = field(default_factory=list)     # gone for good (path, bytes)
    recycled: list[tuple[str, int]] = field(default_factory=list)    # in the Recycle Bin
    partial: list[tuple[str, int, int]] = field(default_factory=list)  # (path, bytes removed, files left)
    skipped: list[tuple[str, str]] = field(default_factory=list)     # (path, why)
    locked_files: int = 0
    bytes_removed: int = 0
    bytes_freed: int = 0      # real: drive free space after - before
    free_after: int = 0
    cancelled: bool = False
    declined: bool = False    # recycle mode: the user said no to deleting what doesn't fit

    @property
    def message(self) -> str:
        from .summarize import size_text

        if self.declined:
            return "Nothing was deleted."
        parts = []
        if self.deleted or self.partial:
            parts.append(f"Deleted {size_text(self.bytes_removed - sum(s for _, s in self.recycled))} for good")
        if self.recycled:
            parts.append(f"moved {size_text(sum(s for _, s in self.recycled))} to the Recycle Bin")
        head = (", ".join(parts) + ".") if parts else "Nothing was removed."
        if self.bytes_freed > 0:
            head += f" Freed {size_text(self.bytes_freed)}"
            head += f" (C: now {size_text(self.free_after)} free)." if self.free_after else "."
        if self.locked_files:
            head += f" {self.locked_files} file(s) in use were left."
        if self.skipped:
            head += f" {len(self.skipped)} item(s) skipped."
        if self.cancelled:
            head += " Stopped early."
        return head


def _free(ctx: Context, path: str) -> int:
    try:
        return shutil.disk_usage(Path(path).anchor or (ctx.system_drive + "\\")).free
    except OSError:
        return 0


def refuse(ctx: Context, path: str, root: str, cutoff: float | None,
           known: dict | None = None) -> tuple[str | None, _Node | None]:
    """Re-check one item right before deleting it. (reason, walked tree)."""
    if not os.path.lexists(path):
        return "no longer exists", None
    if _is_link(path):
        return "is a link/junction — never followed or removed", None
    known = {} if known is None else known      # real locations of the fixed folders, see _hard_refusal

    def fixed(folder) -> Path:
        if str(folder) not in known:
            known[str(folder)] = canonical(folder)
        return known[str(folder)]

    real, r = canonical(path), fixed(root)
    if not is_within(real, r) or real == r:
        return "is not inside its Temp folder any more", None
    if _inside_any(path, _protected(ctx)) or _contains_any(path, _protected(ctx)):
        return "is Linis's own data", None
    if is_within(r, fixed(user_temp(ctx))):
        why = cleanup._hard_refusal(ctx, real, known)
        if why is not None:
            return why, None
    node = _walk(path, cancel=None, tick=None, keep=False)    # totals only: a big folder stays small in memory
    if node is None:
        return "is a link/junction — never followed or removed", None
    if node.links:
        return "contains links/junctions — left alone", None
    if cutoff is not None and node.newest >= cutoff:
        return "changed since the scan (newer than the cutoff)", None
    return None, node


def delete_tree(path: str, *, cancel: Callable[[], bool] | None = None,
                on_file: Callable[[str, int], None] | None = None) -> tuple[int, int, bool]:
    """Delete a file or folder bottom-up, one file at a time. Never follows links.
    Returns (bytes removed, files that couldn't be deleted, cancelled)."""
    removed, left = 0, 0

    def unlink(p: str) -> bool:
        nonlocal removed, left
        try:
            st = os.lstat(p)
        except OSError:
            return True
        if _is_link(p, st):
            left += 1
            return False
        try:
            os.unlink(p)
        except PermissionError:
            try:
                os.chmod(p, stat.S_IWRITE)
                os.unlink(p)
            except OSError:
                left += 1
                return False
        except OSError:
            left += 1
            return False
        removed += st.st_size
        if on_file is not None:
            on_file(p, st.st_size)
        return True

    try:
        st = os.lstat(path)
    except OSError:
        return 0, 0, False
    if _is_link(path, st):
        return 0, 1, False
    if not stat.S_ISDIR(st.st_mode):
        if cancel is not None and cancel():
            return 0, 0, True
        unlink(path)
        return removed, left, False

    stack: list[tuple[str, bool]] = [(path, False)]
    while stack:
        d, done = stack.pop()
        if done:
            try:
                os.rmdir(d)
            except OSError:
                pass
            continue
        stack.append((d, True))
        try:
            with os.scandir(d) as it:
                entries = list(it)
        except OSError:
            left += 1
            continue
        for e in entries:
            if cancel is not None and cancel():
                return removed, left, True
            try:
                est = os.lstat(e.path)
            except OSError:
                continue
            if _is_link(e.path, est):
                left += 1          # never follow; leave it (and so its folder) in place
                continue
            if stat.S_ISDIR(est.st_mode):
                stack.append((e.path, False))
            else:
                unlink(e.path)
    return removed, left, False


def execute(ctx: Context, conn, plan_: TempPlan, ids: list[int], destination: str | None = None, *,
            ask_overflow: Callable[[int], bool] | None = None,
            progress: Callable[[int, int, str], None] | None = None,
            cancel: Callable[[], bool] | None = None, inuse: InUse | None = None,
            label: str = LABEL, elevate: Callable | None = None,
          on_check: Callable[[int, int], None] | None = None) -> CleanResult:
    """Delete (or recycle) only the picked items of ``plan_``, each re-checked first."""
    destination = destination or settings(conn)["destination"]
    if destination not in DESTINATIONS:
        raise ValueError("destination must be 'permanent' or 'recycle'")
    res = CleanResult(destination=destination)
    by_id = plan_.by_id()
    wanted = [x for x in (ids or []) if isinstance(x, int) and not isinstance(x, bool)]   # ids only, never paths
    picked = [by_id[i] for i in dict.fromkeys(wanted) if i in by_id]
    if not picked:
        return res
    cut = plan_.cutoff
    never = settings(conn)["never"]
    inuse = inuse if inuse is not None else InUse(roots=list(plan_.roots))

    # Windows\Temp items go to the admin helper (they are refused by _hard_refusal here).
    win_root = canonical(windows_temp(ctx))
    in_win = {root: canonical(root) == win_root for root in {it.root for it in picked}}   # once per root, not per item
    win_items = [it for it in picked if in_win[it.root]]
    mine = [it for it in picked if not in_win[it.root]]

    free_before = _free(ctx, str(user_temp(ctx)))
    started = time.time()
    batch_id = conn.execute("INSERT INTO batches(started_at, status, label) VALUES (?, 'running', ?)",
                            (started, label)).lastrowid
    conn.commit()
    res.batch_id = batch_id
    audit.log(ctx, "temp_clean_start", batch_id=batch_id, items=len(picked), destination=destination,
              bytes=sum(i.size for i in picked), label=label)

    def record(path: str, size: int, status: str, note: str | None = None, deleted_at=None, purged_at=None):
        conn.execute("INSERT INTO batch_items(batch_id, path, size, deleted_at, status, note, purged_at) "
                     "VALUES (?,?,?,?,?,?,?)", (batch_id, path, size, deleted_at, status, note, purged_at))
        conn.commit()

    def skip(it: TempItem, why: str) -> None:
        res.skipped.append((it.path, why))
        record(it.path, it.size, "skipped", why)

    # ---- check everything first (recycle mode needs the real sizes to decide about overflow)
    ready: list[tuple[TempItem, _Node]] = []
    known: dict = {}
    for k, it in enumerate(mine):
        if cancel is not None and cancel():
            res.cancelled = True
            ready, win_items = [], []
            break
        if on_check:
            on_check(k, len(mine))
        if _inside_any(it.path, never):
            skip(it, "is in your Never touch list")
            continue
        why, node = refuse(ctx, it.path, it.root, cut, known)
        if why is None:
            w = inuse.by_process(it.path)
            if w is not None:
                why = f"in use: {w}"
        if why is not None:
            skip(it, why)
            continue
        ready.append((it, node))
    if on_check and not res.cancelled:
        on_check(len(mine), len(mine))        # now asking Windows which files are open
    busy = inuse.open_in_many([[f for _, f in nd.newest_files] for _, nd in ready], cancel=cancel)
    if busy:
        for k in sorted(busy):
            skip(ready[k][0], f"in use: {busy[k]}")
        ready = [r for k, r in enumerate(ready) if k not in busy]

    if destination == "recycle" and ready:
        cap = recyclebin.capacity(ctx.system_drive)
        too_big = [(it, nd) for it, nd in ready if cap.nuke_on_delete or nd.size > cap.max_bytes]
        total = sum(nd.size for _, nd in ready)
        over = sum(nd.size for _, nd in too_big) + max(0, total - sum(nd.size for _, nd in too_big) - cap.max_bytes)
        if over > 0:
            ok = bool(ask_overflow(over)) if ask_overflow is not None else False
            if not ok:
                res.declined = True
                for it, _ in ready:
                    skip(it, "not deleted: it doesn't fit in the Recycle Bin and you said no")
                ready = []
                win_items = []
        if ready:
            big_ids = {it.id for it, _ in too_big}
            fits = [(it, nd) for it, nd in ready if it.id not in big_ids]
            fit_total, recycle_now, perm_later = 0, [], list(too_big)
            for it, nd in sorted(fits, key=lambda x: x[1].size):
                if fit_total + nd.size <= cap.max_bytes:
                    recycle_now.append((it, nd))
                    fit_total += nd.size
                else:
                    perm_later.append((it, nd))
            n = len(ready)
            k = 0
            for it, nd in recycle_now:
                if cancel is not None and cancel():
                    res.cancelled = True
                    break
                k += 1
                if progress:
                    progress(k, n, os.path.basename(it.path))
                try:
                    entry = recyclebin.recycle(it.path)
                except (OSError, recyclebin.RecycleError) as e:
                    skip(it, f"locked or in use — {getattr(e, 'strerror', None) or e}")
                    continue
                res.recycled.append((it.path, nd.size))
                res.bytes_removed += nd.size
                record(it.path, nd.size, "recycled", deleted_at=entry.deleted_at)
                audit.log(ctx, "recycle", batch_id=batch_id, path=it.path, size=nd.size, label=label)
            ready = [] if res.cancelled else perm_later      # what didn't fit: permanent, as agreed

    n = len(ready)
    for k, (it, nd) in enumerate(ready, 1):
        if cancel is not None and cancel():
            res.cancelled = True
            break
        if progress:
            progress(k, n, os.path.basename(it.path))
        removed, left, stopped = delete_tree(it.path, cancel=cancel)
        res.bytes_removed += removed
        res.locked_files += left
        now = time.time()
        if left == 0 and not os.path.lexists(it.path):
            res.deleted.append((it.path, removed))
            record(it.path, removed, "deleted_permanently", "old temporary file", purged_at=now)
        elif removed:
            res.partial.append((it.path, removed, left))
            record(it.path, removed, "deleted_permanently",
                   f"old temporary file — {left} file(s) in use were left", purged_at=now)
        else:
            skip(it, f"in use — {left} file(s) couldn't be deleted" if left else "nothing could be deleted")
        if removed:
            audit.log(ctx, "delete_permanently", batch_id=batch_id, path=it.path, size=removed,
                      reason="old temporary file", left=left)
        if stopped:
            res.cancelled = True
            break

    if win_items and not res.cancelled:
        from . import temp_helper

        h = temp_helper.run(ctx, conn, win_items, cut, batch_id=batch_id, elevate=elevate)
        res.bytes_removed += h.get("bytes", 0)
        res.locked_files += h.get("locked", 0)
        for path, size in h.get("deleted", []):
            res.deleted.append((path, size))
        for path, why in h.get("skipped", []):
            res.skipped.append((path, why))

    res.free_after = _free(ctx, str(user_temp(ctx)))
    res.bytes_freed = max(0, res.free_after - free_before) if not ctx.sandbox else res.bytes_removed - \
        sum(s for _, s in res.recycled)
    done = len(res.deleted) + len(res.partial) + len(res.recycled)
    status = "done" if not res.skipped and not res.partial and not res.cancelled else ("partial" if done else "failed")
    conn.execute("UPDATE batches SET finished_at = ?, status = ?, file_count = ?, total_bytes = ? WHERE id = ?",
                 (time.time(), status, done, res.bytes_removed, batch_id))
    conn.commit()
    audit.log(ctx, "temp_clean_done", batch_id=batch_id, destination=destination, deleted=len(res.deleted),
              recycled=len(res.recycled), partial=len(res.partial), skipped=len(res.skipped),
              bytes_removed=res.bytes_removed, bytes_freed=res.bytes_freed, cancelled=res.cancelled)
    return res


def summary(ctx: Context) -> dict:
    """Cheap numbers for the Overview: from the last plan, else from the storage report."""
    saved = _saved_summary(ctx)
    if saved is not None:
        return saved
    p = load(ctx)
    if p is not None:
        _save_summary(ctx, p)
        return {"old_bytes": p.old_bytes, "total_bytes": p.total_bytes, "days": p.days,
                "when": p.created_at, "from": "plan"}
    try:
        from . import storage

        rep = storage.load(ctx)
        if rep and rep.temp:
            return {"old_bytes": rep.temp.old_bytes, "total_bytes": rep.temp.total, "days": 30,
                    "when": rep.created_at, "from": "storage"}
    except Exception:  # noqa: BLE001 - the Overview must never fail because of this
        pass
    return {"old_bytes": 0, "total_bytes": 0, "days": 7, "when": None, "from": None}
