"""Force remove: for apps whose own uninstaller can't start or fails.

The human picks the app; Linis then
1. finds its program folder (only if the folder is clearly named for the app),
   its data folders (the same checks as leftovers) and its shortcuts;
2. keeps the user's own work (Projects, Saves...) — always;
3. backs up the app's Windows "Uninstall" registry entry to ``~/.linis/backups``;
4. moves everything to the Recycle Bin as one batch (``linis undo`` restores it, and
   re-imports the registry backup), and only then deletes the registry entry.

Never: a drive root, anything inside Windows, a whole system or personal folder,
a link/junction, a folder with a code repository, Linis itself, or a Windows
part/driver/runtime. Programming tools need the app's exact name typed.

Program Files / HKLM apps need admin: a small helper (``force_helper``) does that
part after the normal Windows UAC prompt, and re-checks every path itself.
"""

from __future__ import annotations

import json
import os
import re
import struct
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import apps, audit, cleanup, recyclebin, safety, storage
from .config import Context, canonical
from .installed_apps import app_words


class ForceRefused(Exception):
    """Plain words for the user. Nothing was changed."""


@dataclass
class ForceItem:
    path: str
    size: int
    kind: str          # "program" | "data" | "shortcut"
    ok: bool           # False = will be kept
    reason: str = ""   # why kept (or "")


@dataclass
class ForcePlan:
    app: str
    program_folder: str | None
    items: list[ForceItem]
    work: list[tuple[str, int]]       # user work that will be KEPT
    registry_key: str | None
    running: list[str]                # exe paths running from its folders
    needs_admin: bool
    blocked: str | None               # hard block: never allowed
    typed_name_required: bool         # dev tools: the user types app.name exactly
    total: int                        # bytes of ok items
    too_big: list[tuple[str, int]] = field(default_factory=list)


@dataclass
class ForceResult:
    batch_id: int | None
    moved: list[tuple[str, int]]
    permanent: list[tuple[str, int]]
    skipped: list[tuple[str, str]]
    registry_removed: bool
    registry_backup: str | None
    message: str
    cancelled: bool = False           # UAC declined -> nothing changed


UAC_DECLINED = 1223
# Tests point this at a fake folder; None = %SystemRoot% (C:\Windows).
SYSTEM_ROOT: str | None = None

_UNINSTALL_KEY_RE = re.compile(
    r"^(HKLM|HKCU)\\SOFTWARE\\(WOW6432Node\\)?Microsoft\\Windows\\CurrentVersion\\Uninstall\\[^\\/]+$", re.I)
_VERSION_DIR_RE = re.compile(r"^(app-)?v?\d+(\.\d+)*([-_][0-9a-z.]+)?$", re.I)
_COMPANY_WORDS = {"inc", "ltd", "llc", "corp", "corporation", "co", "gmbh", "limited", "company",
                  "technologies", "technology", "software", "pte", "sa", "ag", "bv", "the"}
_START_MENU = Path("Microsoft") / "Windows" / "Start Menu" / "Programs"


def _size(n: int) -> str:
    f = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(f) < 1024 or unit == "TB":
            return f"{f:.0f} {unit}" if unit == "B" else f"{f:.1f} {unit}"
        f /= 1024
    return f"{f:.1f} TB"


def _nc(p: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(os.fspath(p))))


def _inside(path: str, parent: str) -> bool:
    """path is parent or inside it (case-insensitive, no link resolution)."""
    a, b = _nc(path), _nc(parent).rstrip("\\/")
    return a == b or a.startswith(b + os.sep)


def valid_registry_key(key: str | None) -> bool:
    return bool(key) and bool(_UNINSTALL_KEY_RE.match(key))


# --------------------------------------------------------------------------- #
# Hard blocks (also used by the elevated helper, which never trusts its job file)
# --------------------------------------------------------------------------- #
def _system_root() -> str:
    return SYSTEM_ROOT or os.environ.get("SystemRoot") or "C:\\Windows"


def _linis_paths(ctx: Context) -> list[str]:
    import linis

    pkg = Path(linis.__file__).resolve().parent
    out = [str(pkg.parent), str(ctx.data_dir), str(Path.home() / ".linis"), sys.prefix, sys.base_prefix]
    return [p for p in out if p]


def _broad_dirs(ctx: Context) -> list[tuple[str, str]]:
    """(folder, plain name) that may never be removed, nor anything containing them."""
    env = os.environ
    drive = (ctx.system_drive or "C:") + "\\"
    real_home = str(canonical(Path.home()))
    out: list[tuple[str, str]] = [
        (env.get("ProgramFiles", drive + "Program Files"), "Program Files"),
        (env.get("ProgramFiles(x86)", drive + "Program Files (x86)"), "Program Files (x86)"),
        (env.get("ProgramW6432", drive + "Program Files"), "Program Files"),
        (env.get("CommonProgramFiles", drive + "Program Files\\Common Files"), "Common Files"),
        (env.get("CommonProgramFiles(x86)", drive + "Program Files (x86)\\Common Files"), "Common Files"),
        (env.get("ProgramData", drive + "ProgramData"), "ProgramData"),
        (os.path.join(env.get("ProgramData", drive + "ProgramData"), _START_MENU), "the Start Menu"),
        (env.get("PUBLIC", drive + "Users\\Public"), "the Public folder"),
        (os.path.join(env.get("PUBLIC", drive + "Users\\Public"), "Desktop"), "the Public Desktop"),
        (os.path.dirname(real_home), "the Users folder"),
    ]
    for home in {str(ctx.home), real_home}:
        out += [(home, "your user folder"), (os.path.join(home, "AppData"), "AppData"),
                (os.path.join(home, "AppData", "Local"), "AppData\\Local"),
                (os.path.join(home, "AppData", "Roaming"), "AppData\\Roaming"),
                (os.path.join(home, "AppData", "LocalLow"), "AppData\\LocalLow"),
                (os.path.join(home, "AppData", "Roaming", _START_MENU), "the Start Menu"),
                (os.path.join(home, "AppData", "Local", "Programs"), "AppData\\Local\\Programs"),
                (os.path.join(home, "AppData", "Local", "Temp"), "Temp")]
        for name in ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music", "OneDrive"):
            out.append((os.path.join(home, name), name))
    for name, p in ctx.folders.items():
        out.append((str(p), name))
    if ctx.onedrive_root:
        out.append((str(ctx.onedrive_root), "OneDrive"))
    return out


def path_block(ctx: Context, path: str, *, deep: bool = True) -> str | None:
    """Why this path may NEVER be force removed (None = allowed).

    ``deep``: also walk a folder looking for a code repository inside (skip it only for
    pieces of a folder that already passed a deep check).
    """
    if not path or not os.path.isabs(path):
        return "not a full path"
    p = os.path.normpath(path)
    drive, rest = os.path.splitdrive(p)
    if not drive or rest.strip("\\/") == "":
        return "it is a whole drive"
    if p.startswith("\\\\"):
        return "it is a network path"
    for inside, name in ((_system_root(), "Windows"), (drive + "\\$Recycle.Bin", "the Recycle Bin"),
                         (drive + "\\System Volume Information", "a Windows system folder"),
                         (drive + "\\Recovery", "a Windows system folder")):
        if _inside(p, inside):
            return f"it is inside {name}"
    for d, name in _broad_dirs(ctx):
        if d and (_inside(d, p)):
            return f"it is (or contains) {name} — a whole system or personal folder"
    for d in _linis_paths(ctx):
        if _inside(p, d) or _inside(d, p):
            return "it is (or contains) Linis itself"
    if apps.is_link(p) or recyclebin.is_reparse_point(p):
        return "it is a link/junction to somewhere else — Linis never follows or removes these"
    try:
        if safety.find_repo(Path(p)):
            return "it is inside a code project (git repository) — Linis protects code"
    except OSError:
        return "it can't be checked"
    if deep and os.path.isdir(p) and (repo := apps.has_repo(p)):
        return f"it contains a code project ({repo}) — Linis protects code"
    return None


# --------------------------------------------------------------------------- #
# Shortcuts (.lnk): a small pure-Python reader, no COM
# --------------------------------------------------------------------------- #
_LNK_CLSID = bytes.fromhex("0114020000000000c000000000000046")


def _cstr(data: bytes, pos: int, wide: bool) -> str:
    if pos <= 0 or pos >= len(data):
        return ""
    if wide:
        end = pos
        while end + 1 < len(data) and data[end:end + 2] != b"\0\0":
            end += 2
        return data[pos:end].decode("utf-16-le", errors="replace")
    end = data.find(b"\0", pos)
    raw = data[pos:end if end >= 0 else len(data)]
    try:
        return raw.decode("mbcs")
    except (LookupError, UnicodeDecodeError):
        return raw.decode("latin-1")


def lnk_targets(path: str | os.PathLike[str]) -> list[str]:
    """Paths a shortcut points at: LinkInfo's local path, plus its relative path,
    working folder and icon file (any of them inside the program folder counts)."""
    try:
        with open(path, "rb") as f:
            data = f.read(256 * 1024)
    except OSError:
        return []
    out: list[str] = []
    try:
        if len(data) < 0x4C or struct.unpack_from("<I", data, 0)[0] != 0x4C or data[4:20] != _LNK_CLSID:
            return []
        flags = struct.unpack_from("<I", data, 0x14)[0]
        pos = 0x4C
        if flags & 0x1:                                   # HasLinkTargetIDList
            pos += 2 + struct.unpack_from("<H", data, pos)[0]
        if flags & 0x2:                                   # HasLinkInfo
            size, hsize, li_flags, _vol, lbp, _cnrl, cps = struct.unpack_from("<7I", data, pos)
            if li_flags & 0x1:                            # VolumeIDAndLocalBasePath
                if hsize >= 0x24:
                    lbpu, cpsu = struct.unpack_from("<2I", data, pos + 28)
                    target = _cstr(data, pos + lbpu, True) + (_cstr(data, pos + cpsu, True) if cpsu else "")
                else:
                    target = _cstr(data, pos + lbp, False) + (_cstr(data, pos + cps, False) if cps else "")
                if target:
                    out.append(target)
            pos += size
        wide = bool(flags & 0x80)
        for bit in (0x4, 0x8, 0x10, 0x20, 0x40):          # name, relpath, workdir, args, icon
            if not flags & bit:
                continue
            count = struct.unpack_from("<H", data, pos)[0]
            pos += 2
            n = count * 2 if wide else count
            raw = data[pos:pos + n]
            pos += n
            s = raw.decode("utf-16-le", errors="replace") if wide else raw.decode("latin-1")
            if bit == 0x8 and s:
                out.append(os.path.normpath(os.path.join(os.path.dirname(os.fspath(path)), s)))
            elif bit in (0x10, 0x40) and s:
                out.append(os.path.expandvars(s.split(",")[0].strip().strip('"')))
    except struct.error:
        pass
    return list(dict.fromkeys(t for t in out if t and os.path.isabs(t)))


def _shortcut_roots(ctx: Context) -> tuple[list[str], list[str]]:
    """(desktops: top level only, start menus: recursive). Sandbox: only inside the sandbox."""
    desktops = [str(ctx.folders.get("Desktop", ctx.home / "Desktop")), str(ctx.home / "Desktop")]
    menus = [str(ctx.home / "AppData" / "Roaming" / _START_MENU)]
    if not ctx.sandbox:
        public = os.environ.get("PUBLIC", (ctx.system_drive or "C:") + "\\Users\\Public")
        desktops.append(os.path.join(public, "Desktop"))
        menus.append(os.path.join(os.environ.get("ProgramData", "C:\\ProgramData"), _START_MENU))
    dedupe = lambda xs: list({_nc(x): x for x in xs if os.path.isdir(x)}.values())  # noqa: E731
    return dedupe(desktops), dedupe(menus)


def find_shortcuts(ctx: Context, program_folder: str, *, limit: int = 5000) -> list[str]:
    """.lnk files (or whole Start Menu subfolders holding only its shortcuts) pointing into the folder."""
    def points_in(lnk: str) -> bool:
        return any(_inside(t, program_folder) for t in lnk_targets(lnk))

    found: list[str] = []
    desktops, menus = _shortcut_roots(ctx)
    for d in desktops:
        try:
            for e in os.scandir(d):
                if e.name.lower().endswith(".lnk") and e.is_file(follow_symlinks=False) and points_in(e.path):
                    found.append(e.path)
        except OSError:
            continue
    seen = 0
    for root in menus:
        stack = [(root, 0)]
        while stack and seen < limit:
            folder, depth = stack.pop()
            try:
                entries = list(os.scandir(folder))
            except OSError:
                continue
            mine, other = [], 0
            for e in entries:
                seen += 1
                try:
                    if apps.is_link(e.path):
                        other += 1
                    elif e.is_dir(follow_symlinks=False):
                        other += 1
                        if depth < 3:
                            stack.append((e.path, depth + 1))
                    elif e.name.lower().endswith(".lnk") and points_in(e.path):
                        mine.append(e.path)
                    elif e.name.lower() != "desktop.ini":
                        other += 1
                except OSError:
                    other += 1
            if mine and depth > 0 and other == 0:
                found.append(folder)           # Start Menu\Programs\Zeta holds only Zeta's shortcuts
            else:
                found += mine
    # a folder found above may have been reached after its own .lnk files were listed
    folders = [f for f in found if os.path.isdir(f)]
    return [f for f in found if not any(f != d and _inside(f, d) for d in folders)]


# --------------------------------------------------------------------------- #
# Plan
# --------------------------------------------------------------------------- #
def _match_words(app: apps.App) -> set[str]:
    words = set(app_words(app.name))
    words |= {w for w in re.split(r"[^a-z0-9]+", (app.publisher or "").lower()) if w}
    return {w for w in words if len(w) >= 3 and not w.isdigit() and w not in apps._GENERIC
            and w not in _COMPANY_WORDS}


def _named_for(component: str, app: apps.App) -> bool:
    n = apps._norm(component)
    if not n:
        return False
    if any(w in n for w in _match_words(app)):
        return True
    return len(n) >= 4 and n in apps._norm(app.name)


def _candidate_folder(app: apps.App) -> str | None:
    if app.install_location:
        return os.path.normpath(os.path.abspath(app.install_location.strip().strip('"')))
    if not app.uninstall:
        return None
    try:
        exe = apps.uninstall_command(app)[0]
    except (apps.UninstallerMissing, IndexError, ValueError, OSError):
        return None
    d = os.path.dirname(exe)
    return os.path.normpath(d) if d and os.path.isabs(d) else None


def _accept_program_folder(cand: str, app: apps.App) -> str | None:
    """The folder, its parent (for versioned folders like WPS Office\\12.1.0), or None."""
    name = os.path.basename(cand)
    parent = os.path.dirname(cand)
    if _VERSION_DIR_RE.match(name):
        return parent if _named_for(os.path.basename(parent), app) else None
    if _named_for(name, app):
        return cand
    if name.lower() in apps._GENERIC or name.lower() in ("bin", "app", "apps", "current", "application"):
        return cand if _named_for(os.path.basename(parent), app) else None
    return None


def _measure(p: str) -> int:
    try:
        return storage.measure(p)[0] if os.path.isdir(p) else os.lstat(p).st_size
    except OSError:
        return 0


def _registry_key(ctx: Context, app: apps.App) -> str | None:
    """The app's Uninstall key as Windows lists it NOW (an older cached report may lack it)."""
    key = (app.reg_key or "").strip()
    try:
        now = apps.installed(ctx)
    except OSError:
        return key if valid_registry_key(key) else None   # can't tell: a failed backup stops everything later
    if valid_registry_key(key) and any((a.reg_key or "").lower() == key.lower() for a in now):
        return key
    same = [a.reg_key for a in now if a.name == app.name and valid_registry_key(a.reg_key)]
    return same[0] if len(same) == 1 else None


# Inside a PROGRAM folder only these count as the user's work: names like Video, Templates,
# Library or Music there are nearly always the app's own built-in files.
_PROGRAM_WORK_RE = re.compile(r"^(projects?|user ?projects?|drafts?|saves?|save ?games?|saved ?games|"
                              r"backups?|exports?|workspaces?|my ?documents)$", re.I)


def _program_work(folder: str) -> list[tuple[str, int]]:
    found: list[str] = []
    for path, name, _depth in apps._walk_dirs(folder, 3):
        if _PROGRAM_WORK_RE.match(name) and not any(_inside(path, f) for f in found):
            found.append(path)
    out = [(f, _measure(f)) for f in found]
    return [(f, s) for f, s in out if s > 0]


def plan(ctx: Context, app: apps.App, report: apps.AppsReport | None = None) -> ForcePlan:
    """What Force remove would do for this app. Reads only; changes nothing."""
    report = report if report is not None else apps.load(ctx)
    fp = ForcePlan(app=app.name, program_folder=None, items=[], work=[], registry_key=None, running=[],
                   needs_admin=False, blocked=None, typed_name_required=apps.is_dev_tool(app), total=0)
    block = apps.hard_block(app)
    if block:
        fp.blocked = block
        return fp

    cand = _candidate_folder(app)
    if cand and os.path.lexists(cand):
        why = path_block(ctx, cand)
        if why:
            fp.blocked = f"its program folder ({cand}) can't be removed: {why}"
            return fp
        prog = _accept_program_folder(cand, app)
        if prog and prog != cand:
            why = path_block(ctx, prog)
            if why:
                fp.blocked = f"its program folder ({prog}) can't be removed: {why}"
                return fp
        fp.program_folder = prog
    prog = fp.program_folder

    # Program folder: everything except the user's own work inside it.
    if prog and os.path.isdir(prog):
        work = _program_work(prog)
        fp.work += work
        for p in apps.split_around(prog, [w for w, _ in work]):
            why = path_block(ctx, p, deep=False)
            fp.items.append(ForceItem(p, _measure(p), "program", why is None, why or ""))

    # Data folders: the same checks as leftovers; user work is always kept.
    for lo in apps.removal_targets(ctx, app, report=report):
        if prog and _inside(lo.path, prog):
            continue                                   # already covered by the program folder
        if not lo.ok:
            fp.items.append(ForceItem(lo.path, lo.size, "data", False, lo.reason))
            continue
        fp.work += lo.work
        keep = [w for w, _ in lo.work]
        if prog and _inside(prog, lo.path):
            keep.append(prog)                          # AppData\Local\Zeta holds Apps (the program)
        pieces = apps.split_around(lo.path, keep) if keep else [lo.path]
        for p in pieces:
            why = path_block(ctx, p, deep=False)
            size = _measure(p)
            if size > 0 or os.path.isdir(p):
                fp.items.append(ForceItem(p, size, "data", why is None, why or ""))

    # Shortcuts that point into the program folder.
    if prog:
        for s in find_shortcuts(ctx, prog):
            why = path_block(ctx, s, deep=False)
            fp.items.append(ForceItem(s, _measure(s), "shortcut", why is None, why or ""))

    fp.registry_key = _registry_key(ctx, app)
    ok = [i for i in fp.items if i.ok]
    fp.total = sum(i.size for i in ok)
    fp.needs_admin = any(not _inside(i.path, str(ctx.home)) for i in ok) or \
        (fp.registry_key or "").upper().startswith("HKLM")
    folders = [i.path for i in ok if i.kind != "shortcut"]
    if prog:
        folders.append(prog)
    fp.running = [exe for _, exe in apps.running_in(folders)] if folders else []
    caps: dict[str, recyclebin.BinCapacity] = {}
    for i in ok:
        drive = Path(i.path).drive.upper() or ctx.system_drive
        cap = caps.get(drive) or caps.setdefault(drive, recyclebin.capacity(drive))
        if cap.nuke_on_delete or i.size > cap.max_bytes:
            fp.too_big.append((i.path, i.size))
    return fp


# --------------------------------------------------------------------------- #
# Registry: backup, delete, import (reg.exe, list args, no shell). Sandbox: fake.
# --------------------------------------------------------------------------- #
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class RegExe:
    """The real Windows registry through reg.exe. Never used in sandbox mode."""

    def _run(self, args: list[str]) -> bool:
        try:
            r = subprocess.run(["reg", *args], capture_output=True, timeout=60, creationflags=_NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            return False
        return r.returncode == 0

    def export(self, key: str, file: str) -> bool:
        if not valid_registry_key(key):
            return False
        return self._run(["export", key, file, "/y", "/reg:64"]) and os.path.isfile(file)

    def delete(self, key: str) -> bool:
        if not valid_registry_key(key):
            return False
        return self._run(["delete", key, "/f", "/reg:64"])

    def import_(self, file: str) -> bool:
        return self._run(["import", file, "/reg:64"])


class SandboxReg:
    """Sandbox 'registry': the sandbox's ``.sandbox_installed_apps.json`` (an app's
    entry there IS its Uninstall key). Never touches the real registry."""

    def __init__(self, ctx: Context):
        self.file = ctx.home / ".sandbox_installed_apps.json"

    def _load(self) -> list[dict]:
        try:
            return json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def export(self, key: str, file: str) -> bool:
        entry = next((a for a in self._load() if str(a.get("reg_key", "")).lower() == key.lower()), None)
        if entry is None:
            return False
        Path(file).parent.mkdir(parents=True, exist_ok=True)
        Path(file).write_text(json.dumps({"key": key, "entry": entry}), encoding="utf-8")
        return True

    def delete(self, key: str) -> bool:
        data = self._load()
        keep = [a for a in data if str(a.get("reg_key", "")).lower() != key.lower()]
        if len(keep) == len(data):
            return False
        self.file.write_text(json.dumps(keep), encoding="utf-8")
        return True

    def import_(self, file: str) -> bool:
        try:
            backup = json.loads(Path(file).read_text(encoding="utf-8"))
            key, entry = backup["key"], backup["entry"]
        except (OSError, ValueError, KeyError, TypeError):
            return False
        data = [a for a in self._load() if str(a.get("reg_key", "")).lower() != key.lower()]
        self.file.write_text(json.dumps(data + [entry]), encoding="utf-8")
        return True


def default_reg(ctx: Context):
    return SandboxReg(ctx) if ctx.sandbox else RegExe()


def import_backup(ctx: Context, file: str, hklm: bool) -> bool:
    """Re-import a registry backup (Undo). HKLM needs admin: the normal Windows prompt."""
    if ctx.sandbox:
        return SandboxReg(ctx).import_(file)
    if hklm:
        try:
            return apps._shell_run(["reg", "import", file, "/reg:64"], verb="runas") == 0
        except OSError:
            return False
    return RegExe().import_(file)


def backups_dir(ctx: Context) -> Path:
    return ctx.data_dir / "backups"


def jobs_dir(ctx: Context) -> Path:
    return ctx.data_dir / "jobs"


def sidecar_path(ctx: Context, batch_id: int) -> Path:
    return backups_dir(ctx) / f"batch-{batch_id}.json"


def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")[:40] or "app"


def _unique(folder: Path, name: str, ext: str) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    n = 1
    while True:
        p = folder / (f"{stamp}-{name}{ext}" if n == 1 else f"{stamp}-{name}-{n}{ext}")
        if not os.path.lexists(p) and not os.path.lexists(p.with_name(p.stem + ".result.json")):
            return p
        n += 1


def should_delete_key(program_paths: list[str], done: set[str], had_items: bool) -> bool:
    """Delete the Uninstall entry only when the app is really gone: every piece of its
    program folder moved (or, with no program folder, something moved / nothing to move)."""
    done_n = {_nc(p) for p in done}
    if program_paths:
        return all(_nc(p) in done_n for p in program_paths)
    return bool(done_n) or not had_items


# --------------------------------------------------------------------------- #
# Run
# --------------------------------------------------------------------------- #
def _default_elevate(ctx: Context, reg):
    if ctx.sandbox:
        def run_in_process(job: str) -> int:
            from . import force_helper
            return force_helper.main([job], ctx=ctx, reg=reg)
        return run_in_process

    def elevate(job: str) -> int:
        exe = sys.executable
        w = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.basename(exe).lower() == "python.exe" and os.path.isfile(w):
            exe = w
        return apps._shell_run([exe, "-m", "linis.core.force_helper", job], verb="runas")
    return elevate


def _message(app: str, moved, permanent, skipped, registry_removed: bool, key: str | None) -> str:
    parts = []
    if moved:
        parts.append(f"moved {_size(sum(s for _, s in moved))} to the Recycle Bin")
    if permanent:
        parts.append(f"deleted {_size(sum(s for _, s in permanent))} permanently")
    if not parts:
        head = f"Nothing of {app} was moved."
    else:
        head = f"Force removed {app}: " + " and ".join(parts) + "."
    tail = []
    if registry_removed:
        tail.append("Windows no longer lists it (the entry was backed up).")
    elif key:
        tail.append("Windows still lists it (its entry was not removed).")
    if skipped:
        tail.append(f"{len(skipped)} item(s) were kept.")
    if moved:
        tail.append("Undo puts everything back.")
    return " ".join([head, *tail])


def _write_sidecar(ctx: Context, conn, batch_id: int, backup: str, key: str) -> None:
    """Undo finds the registry backup here (the batches table has no column for it)."""
    row = conn.execute("SELECT started_at FROM batches WHERE id = ?", (batch_id,)).fetchone()
    f = sidecar_path(ctx, batch_id)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"reg_backup": backup, "hklm": key.upper().startswith("HKLM"), "key": key,
                             "started_at": row[0] if row else None, "imported": False}), encoding="utf-8")


def run(ctx: Context, conn, app: apps.App, *, typed_name: str = "", confirm_delete: bool = False,
        report: apps.AppsReport | None = None, elevate=None, reg=None) -> ForceResult:
    """Force remove after the human confirmed. Re-plans itself; raises ForceRefused (nothing changed)."""
    p = plan(ctx, app, report)
    if p.blocked:
        audit.log(ctx, "force_refused", app=app.name, reason=p.blocked)
        raise ForceRefused(f"Linis won't force remove {app.name}: {p.blocked}. Nothing was changed.")
    if p.running:
        names = ", ".join(sorted({os.path.basename(e) for e in p.running}))
        audit.log(ctx, "force_refused", app=app.name, reason="running", processes=p.running[:10])
        raise ForceRefused(f"{app.name} is running ({names}). Close it first, then try again. Nothing was changed.")
    if p.typed_name_required and typed_name.strip() != app.name:
        audit.log(ctx, "force_refused", app=app.name, reason="dev tool, name not typed")
        raise ForceRefused(f"{app.name} is a programming tool. Type its exact name ({app.name}) to force "
                           "remove it. Nothing was changed.")
    ok = [i for i in p.items if i.ok]
    if not ok and not p.registry_key:
        audit.log(ctx, "force_refused", app=app.name, reason="nothing to do")
        raise ForceRefused(f"Linis found nothing of {app.name} that it may remove. Nothing was changed.")
    too_big = {_nc(x) for x, _ in p.too_big}
    allow = {i.path for i in ok if _nc(i.path) in too_big} if confirm_delete else set()
    todo = [i for i in ok if _nc(i.path) not in too_big or i.path in allow]
    not_confirmed = [(i.path, "too big for the Recycle Bin — it would be deleted permanently (not confirmed)")
                     for i in ok if _nc(i.path) in too_big and i.path not in allow]
    if ok and not todo:
        raise ForceRefused(f"Everything left of {app.name} is too big for the Recycle Bin, so it would be deleted "
                           "permanently. Confirm with the typed word delete to remove it. Nothing was changed.")
    program_paths = [i.path for i in ok if i.kind == "program"]
    reg = reg if reg is not None else default_reg(ctx)
    key = p.registry_key
    backup = str(_unique(backups_dir(ctx), _safe_name(app.name), ".reg")) if key else None
    label = f"{app.name} (force removed)"
    audit.log(ctx, "force_start", app=app.name, items=[i.path for i in todo], allow_permanent=sorted(allow),
              registry_key=key, needs_admin=p.needs_admin, kept=[(i.path, i.reason) for i in p.items if not i.ok],
              work_kept=[w for w, _ in p.work])

    if p.needs_admin:
        return _run_elevated(ctx, conn, app, p, todo, allow, not_confirmed, program_paths, key, backup, label,
                             elevate if elevate is not None else _default_elevate(ctx, reg))

    if key:
        backups_dir(ctx).mkdir(parents=True, exist_ok=True)
        if not reg.export(key, backup):
            audit.log(ctx, "force_refused", app=app.name, reason="registry backup failed", key=key)
            raise ForceRefused(f"Linis couldn't back up {app.name}'s Windows Uninstall entry, so it stopped. "
                               "Nothing was changed.")
        audit.log(ctx, "force_registry_backup", app=app.name, key=key, file=backup)
    res = cleanup.recycle_paths(ctx, conn, [(i.path, i.size) for i in todo], label=label, allow_permanent=allow)
    done = {x for x, _ in res.moved} | {x for x, _ in res.permanent}
    removed = False
    if key and should_delete_key(program_paths, done, bool(todo)):
        removed = bool(reg.delete(key))
        audit.log(ctx, "force_registry_delete", app=app.name, key=key, ok=removed)
        if removed:
            _write_sidecar(ctx, conn, res.batch_id, backup, key)
    skipped = res.skipped + not_confirmed
    msg = _message(app.name, res.moved, res.permanent, skipped, removed, key)
    audit.log(ctx, "force_done", app=app.name, batch_id=res.batch_id, moved=len(res.moved),
              moved_bytes=res.moved_bytes, permanent=len(res.permanent), skipped=len(skipped),
              registry_removed=removed, registry_backup=backup)
    return ForceResult(res.batch_id, res.moved, res.permanent, skipped, removed, backup, msg)


def _run_elevated(ctx, conn, app, p, todo, allow, not_confirmed, program_paths, key, backup, label,
                  elevate) -> ForceResult:
    jobs_dir(ctx).mkdir(parents=True, exist_ok=True)
    backups_dir(ctx).mkdir(parents=True, exist_ok=True)
    job = _unique(jobs_dir(ctx), _safe_name(app.name), ".json")
    result_file = job.with_name(job.stem + ".result.json")
    for f in (job, result_file):
        if f.exists():
            f.unlink()
    job.write_text(json.dumps({
        "version": 1, "app": app.name, "label": label,
        "paths": [[i.path, i.size, i.kind] for i in todo],
        "program_paths": program_paths,
        "allow_permanent": sorted(allow),
        "registry_key": key, "reg_backup": backup,
        "sandbox": str(ctx.home) if ctx.sandbox else None,
    }, indent=1), encoding="utf-8")
    audit.log(ctx, "force_elevate", app=app.name, job=str(job))
    try:
        code = elevate(str(job))
    except OSError as e:
        audit.log(ctx, "force_elevate_failed", app=app.name, error=str(e))
        raise ForceRefused(f"Linis couldn't start its admin helper ({e}). Nothing was changed.") from e
    if code == UAC_DECLINED:
        audit.log(ctx, "force_cancelled", app=app.name, reason="admin prompt declined")
        return ForceResult(None, [], [], [], False, None, "You declined the admin prompt. Nothing was changed.",
                           cancelled=True)
    try:
        out = json.loads(result_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        audit.log(ctx, "force_elevate_failed", app=app.name, exit_code=code, error="no result")
        return ForceResult(None, [], [], [], False, None,
                           f"The admin helper stopped without a report (exit code {code}). Check the Recycle Bin "
                           f"and the app list; run Force remove again to see what is left.")
    if out.get("error"):
        audit.log(ctx, "force_refused", app=app.name, reason="helper refused", error=out["error"])
        raise ForceRefused(f"{out['error']} Nothing was changed.")
    moved = [tuple(m) for m in out.get("moved", [])]
    permanent = [(a, int(b)) for a, b in out.get("permanent", [])]
    skipped = [(a, b) for a, b in out.get("skipped", [])]
    rec = cleanup.record_external_batch(ctx, conn, label, moved, permanent, skipped)
    removed = bool(out.get("registry_removed"))
    used_backup = out.get("reg_backup") or None
    if removed and used_backup:
        _write_sidecar(ctx, conn, rec.batch_id, used_backup, key)
    skipped = rec.skipped + not_confirmed
    msg = _message(app.name, rec.moved, rec.permanent, skipped, removed, key)
    audit.log(ctx, "force_done", app=app.name, batch_id=rec.batch_id, moved=len(rec.moved),
              moved_bytes=rec.moved_bytes, permanent=len(rec.permanent), skipped=len(skipped),
              registry_removed=removed, registry_backup=used_backup, elevated=True)
    return ForceResult(rec.batch_id, rec.moved, rec.permanent, skipped, removed, used_backup, msg)
