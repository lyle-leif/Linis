"""App Manager: which installed apps use your space, and a safe way to uninstall them.

Read-only, except ``uninstall``:
- The app list comes from Windows' ``Uninstall`` registry keys (read-only).
- Sizes are measured on disk (``storage.measure``: never opens files, never
  follows links): the install folder plus the app's data/cache folders in
  AppData (Local, Roaming, LocalLow) and ProgramData.
- ``uninstall`` never deletes anything itself. After the human's y it starts
  the app's OWN official uninstaller (the same one Settings > Apps runs), and
  the user clicks through it. Linis then checks the registry to see if the app
  is gone and lists leftover folders, with advice — it does not delete them.
- Programming tools are protected (S12) and Windows/driver/runtime components
  are never offered for uninstall.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import audit, classifier, storage
from .config import Context
from .installed_apps import PUBLISHERS, app_words

CACHE_NAME = "apps.json"

# Programming tools: protected like every programming-related thing (S12).
_DEV_APP_RE = re.compile(
    r"visual studio|jetbrains|intellij|pycharm|webstorm|clion|rider|android studio|\bgit\b|github|"
    r"docker|python|node\.?js|\bjava\b|\bjdk\b|openjdk|postgres|mysql|mongodb|\bwsl\b|windows subsystem|"
    r"windows sdk|software development kit|\bsdk\b|cmake|arduino|platformio|anaconda|miniconda|rustup|\bgo programming|"
    r"postman|dbeaver|notepad\+\+|sublime|cursor|windsurf|antigravity|\bunity\b|unreal|xampp|ollama|wireshark|"
    r"t3 ?code|copilot|aider|\bclaude\b|codex",
    re.I)
# Windows itself, drivers and shared runtimes: other apps need them. Never offered.
_SYSTEM_APP_RE = re.compile(
    r"microsoft visual c\+\+|redistributable|\.net (framework|runtime|desktop)|\bruntime\b|webview2|directx|"
    r"\bdriver|chipset|nvidia|intel\(r\)|\bintel\b|realtek|\bamd\b|radeon|synaptics|\belan\b|touchpad|bluetooth|"
    r"firmware|\bbios\b|windows (update|health|pc health|app runtime|subsystem for android)|update health tools|"
    r"microsoft edge|microsoft update|vcredist|bonjour|audio driver|dolby|waves maxx|thunderbolt|asus|lenovo vantage|"
    r"dell (support|update)|hp support|myasus|armoury",
    re.I)

DATA_ROOTS = ("AppData/Local", "AppData/Roaming", "AppData/LocalLow")
# App-specific advice (matched on the app's name).
APP_HINTS = (
    ("capcut", "Most of its size is cache and project media. Clear the cache in CapCut > Settings first."),
    ("mcafee", "Antivirus. If you remove it, Windows Security (built in, free) protects you automatically."),
    ("google play games", "Its game disk files are mostly empty space; uninstalling frees less than they look."),
    ("steam", "Game libraries are big. Uninstall single games inside Steam instead."),
    ("epic games", "Uninstall single games inside the Epic launcher instead."),
    ("discord", "Its cache refills itself; clearing it gives little lasting space."),
    ("teams", "If you don't use Microsoft Teams, it can go."),
    ("onedrive", "Removing OneDrive stops syncing; your files stay online."),
)


@dataclass
class App:
    name: str
    publisher: str = ""
    version: str = ""
    install_location: str = ""
    uninstall: str = ""
    estimated_kb: int = 0
    scope: str = "machine"                 # machine | user
    install_date: str = ""
    system_component: bool = False
    install_size: int = 0                  # measured on disk
    data: list[tuple[str, int]] = field(default_factory=list)  # (folder, size) in AppData / ProgramData
    last_active: float | None = None       # newest change in its data folders
    protected: str | None = None           # why Linis won't offer to uninstall it
    hint: str | None = None

    @property
    def data_size(self) -> int:
        return sum(s for _, s in self.data)

    @property
    def total(self) -> int:
        return self.install_size + self.data_size

    @property
    def can_uninstall(self) -> bool:
        return self.protected is None and bool(self.uninstall)


@dataclass
class AppsReport:
    created_at: float
    apps: list[App]
    seconds: float = 0.0

    def to_json(self) -> str:
        return json.dumps({"created_at": self.created_at, "seconds": self.seconds,
                           "apps": [asdict(a) for a in self.apps]})

    @classmethod
    def from_json(cls, text: str) -> "AppsReport":
        d = json.loads(text)
        apps = []
        for a in d["apps"]:
            a["data"] = [tuple(x) for x in a.get("data", [])]
            apps.append(App(**a))
        return cls(d["created_at"], apps, d.get("seconds", 0.0))


# --------------------------------------------------------------------------- #
# Reading the installed list
# --------------------------------------------------------------------------- #
def _from_registry() -> list[App]:
    import winreg

    key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    out: dict[str, App] = {}
    for hive, view, scope in ((winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY, "machine"),
                              (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY, "machine"),
                              (winreg.HKEY_CURRENT_USER, 0, "user")):
        try:
            root = winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view)
        except OSError:
            continue
        with root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                try:
                    with winreg.OpenKey(root, winreg.EnumKey(root, i)) as k:
                        def v(name, default=""):
                            try:
                                return winreg.QueryValueEx(k, name)[0]
                            except OSError:
                                return default
                        name = str(v("DisplayName") or "").strip()
                        if not name or v("ParentKeyName") or str(v("ReleaseType")).lower() in (
                                "update", "hotfix", "security update"):
                            continue
                        loc = str(v("InstallLocation") or "").strip().strip('"')
                        if not loc:
                            icon = str(v("DisplayIcon") or "").split(",")[0].strip().strip('"')
                            if icon.lower().endswith(".exe") and os.path.isabs(icon):
                                loc = os.path.dirname(icon)
                        app = App(name=name, publisher=str(v("Publisher") or ""), version=str(v("DisplayVersion") or ""),
                                  install_location=loc, uninstall=str(v("UninstallString") or ""),
                                  estimated_kb=int(v("EstimatedSize", 0) or 0), scope=scope,
                                  install_date=str(v("InstallDate") or ""),
                                  system_component=bool(v("SystemComponent", 0)))
                        prev = out.get(name.lower())
                        if prev is None or (not prev.uninstall and app.uninstall):
                            out[name.lower()] = app
                except OSError:
                    continue
    return list(out.values())


def _from_sandbox(ctx: Context) -> list[App]:
    f = ctx.home / ".sandbox_installed_apps.json"
    if not f.is_file():
        return []
    apps = []
    for a in json.loads(f.read_text()):
        loc = a.get("install_location", "")
        if loc and not os.path.isabs(loc):
            loc = str(ctx.home / loc)
        apps.append(App(name=a["name"], publisher=a.get("publisher", ""), version=a.get("version", ""),
                        install_location=loc, uninstall=a.get("uninstall", ""),
                        estimated_kb=a.get("size_kb", 0), scope=a.get("scope", "user"),
                        system_component=bool(a.get("system", False))))
    return apps


def installed(ctx: Context) -> list[App]:
    return _from_sandbox(ctx) if ctx.sandbox else _from_registry()


# --------------------------------------------------------------------------- #
# Classifying and measuring
# --------------------------------------------------------------------------- #
def protection(app: App) -> str | None:
    name = app.name
    if _DEV_APP_RE.search(name) or classifier._DEV_TOOL_RE.search(name):
        return "programming tool — Linis protects everything related to programming"
    if app.system_component or _SYSTEM_APP_RE.search(name) or _SYSTEM_APP_RE.search(app.publisher or "") and \
            re.search(r"driver|runtime|chipset", name, re.I):
        return "part of Windows, a driver or a shared runtime — other apps need it"
    if not app.uninstall:
        return "it has no uninstaller registered"
    return None


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


_GENERIC = {"apps", "app", "office", "update", "updater", "tools", "tool", "data", "files", "common", "system",
            "windows", "service", "services", "player", "desktop", "studio", "software", "program", "programs",
            "version", "for", "the", "and", "x64", "x86", "bit", "user", "setup", "client", "home", "pro", "free"}


def _keys(app: App) -> list[str]:
    """Folder names this app's data may live under: 'discord', 'capcut', 'chrome', 'operagx'..."""
    words = [w for w in app_words(app.name) if not w.isdigit() and w not in _GENERIC]
    keys = []
    if words:
        keys.append(_norm(words[0]))
        if len(words) > 1:
            keys.append(_norm("".join(words[:2])))
    return [k for k in dict.fromkeys(keys) if len(k) >= 4]


def data_candidates(ctx: Context) -> dict[str, list[str]]:
    """normalized folder name -> folder paths in AppData / ProgramData (one level, plus publisher subfolders)."""
    roots = [ctx.home / r for r in DATA_ROOTS]
    if not ctx.sandbox:
        roots.append(Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")))
    out: dict[str, list[str]] = {}

    def add(p: str, name: str) -> None:
        out.setdefault(_norm(name), []).append(p)

    for root in roots:
        try:
            entries = list(os.scandir(root))
        except OSError:
            continue
        for e in entries:
            try:
                if not e.is_dir(follow_symlinks=False) or e.name.lower() in ("temp", "packages", "microsoft"):
                    continue
            except OSError:
                continue
            add(e.path, e.name)
            if _norm(e.name) in PUBLISHERS or len(e.name) <= 12:   # Google\Chrome, JetBrains\..., Opera Software\...
                try:
                    for c in os.scandir(e.path):
                        if c.is_dir(follow_symlinks=False):
                            add(c.path, c.name)
                except OSError:
                    pass
    return out


def _assign_data(apps: list[App], cands: dict[str, list[str]]) -> dict[int, list[str]]:
    """Give each data folder to at most one app: the one whose name matches it best."""
    owner: dict[str, tuple[int, int]] = {}   # folder -> (app index, key length)
    for i, app in enumerate(apps):
        if app.protected and "Windows" in app.protected:
            continue
        for k in _keys(app):
            for folder in cands.get(k, []):
                if app.install_location and os.path.normcase(folder).startswith(
                        os.path.normcase(app.install_location.rstrip("\\/")) + os.sep):
                    continue   # already counted in the install size
                prev = owner.get(folder)
                if prev is None or len(k) > prev[1]:
                    owner[folder] = (i, len(k))
    by_app: dict[int, list[str]] = {}
    for folder, (i, _) in owner.items():
        # Don't count a folder whose parent was also given to the same app.
        by_app.setdefault(i, []).append(folder)
    for i, folders in by_app.items():
        folders.sort(key=len)
        keep: list[str] = []
        for f in folders:
            if not any(os.path.normcase(f).startswith(os.path.normcase(k) + os.sep) for k in keep):
                keep.append(f)
        by_app[i] = keep
    return by_app


def _newest_mtime(folder: str) -> float | None:
    best = None
    try:
        for e in os.scandir(folder):
            try:
                m = e.stat(follow_symlinks=False).st_mtime
            except OSError:
                continue
            best = m if best is None or m > best else best
    except OSError:
        return None
    return best


def _hint(app: App) -> str | None:
    low = app.name.lower()
    return next((h for k, h in APP_HINTS if k in low), None)


def build_report(ctx: Context, progress=None) -> AppsReport:
    t0 = time.time()
    apps = installed(ctx)
    for a in apps:
        a.protected = protection(a)
        a.hint = _hint(a)
    owned = _assign_data(apps, data_candidates(ctx))

    jobs: list[tuple[App, str, str]] = []   # (app, kind, folder)
    for i, a in enumerate(apps):
        loc = a.install_location
        if loc and os.path.isdir(loc) and len(Path(loc).parts) > 2:   # never measure C:\ or C:\Program Files itself
            jobs.append((a, "install", loc))
        for f in owned.get(i, []):
            jobs.append((a, "data", f))

    def work(job):
        a, kind, folder = job
        return job, storage.measure(folder)[0]

    done = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        for (a, kind, folder), size in pool.map(work, jobs):
            if kind == "install":
                a.install_size = size
            elif size > 0:
                a.data.append((folder, size))
            done += 1
            if progress:
                progress(done, len(jobs))
    for a in apps:
        # Apps installed INSIDE their own data folder (AppData\Local\X): don't count it twice.
        if a.install_location and a.install_size:
            inst = os.path.normcase(a.install_location.rstrip("\\/"))
            fixed = []
            for f, size in a.data:
                nf = os.path.normcase(f.rstrip("\\/"))
                if inst == nf or inst.startswith(nf + os.sep):
                    size = max(0, size - a.install_size)
                if size > 0:
                    fixed.append((f, size))
            a.data = fixed
        if not a.install_size and a.estimated_kb:
            a.install_size = a.estimated_kb * 1024   # the uninstaller's own estimate
        a.data.sort(key=lambda x: -x[1])
        stamps = [m for f, _ in a.data if (m := _newest_mtime(f))]
        a.last_active = max(stamps) if stamps else None
    apps.sort(key=lambda a: -a.total)
    return AppsReport(time.time(), apps, time.time() - t0)


def cache_path(ctx: Context) -> Path:
    return ctx.data_dir / CACHE_NAME


def save(ctx: Context, report: AppsReport) -> None:
    ctx.data_dir.mkdir(parents=True, exist_ok=True)
    cache_path(ctx).write_text(report.to_json(), encoding="utf-8")


def load(ctx: Context) -> AppsReport | None:
    try:
        return AppsReport.from_json(cache_path(ctx).read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def find(report: AppsReport, query: str) -> list[App]:
    q = query.lower().strip()
    exact = [a for a in report.apps if a.name.lower() == q]
    if exact:
        return exact
    return [a for a in report.apps if q in a.name.lower() or (q and _norm(q) in _norm(a.name))]


# --------------------------------------------------------------------------- #
# Uninstall (the app's own uninstaller, after the human's y)
# --------------------------------------------------------------------------- #
@dataclass
class UninstallResult:
    started: bool
    gone: bool = False
    message: str = ""
    leftovers: list[tuple[str, int]] = field(default_factory=list)


def uninstall_command(app: App) -> list[str] | str:
    """The app's registered uninstaller. MSI 'modify' (/I) is turned into 'remove' (/X)."""
    cmd = app.uninstall.strip()
    m = re.match(r'(?i)^"?msiexec(\.exe)?"?\s+/[ix]\s*(\{[0-9a-f-]+\})', cmd)
    if m:
        return ["msiexec.exe", "/x", m.group(2)]
    return cmd   # passed to CreateProcess as written in the registry


def _still_installed(ctx: Context, name: str) -> bool:
    return any(a.name == name for a in installed(ctx))


def uninstall(ctx: Context, app: App, *, runner=None, wait: bool = True) -> UninstallResult:
    """Start the app's official uninstaller. Call ONLY after the human confirmed (the CLI asks y/N).

    ``runner`` is for tests; in sandbox mode no real program is ever started.
    """
    if app.protected:
        return UninstallResult(False, message=f"Linis won't uninstall {app.name}: {app.protected}.")
    if not app.uninstall:
        return UninstallResult(False, message=f"{app.name} has no uninstaller. Use Settings > Apps.")
    cmd = uninstall_command(app)
    audit.log(ctx, "uninstall_start", app=app.name, command=cmd if isinstance(cmd, str) else " ".join(cmd))
    if runner is None:
        if ctx.sandbox:
            return UninstallResult(False, message="Sandbox mode: real uninstallers are never started.")

        def runner(c):
            p = subprocess.Popen(c, shell=False)
            return p.wait() if wait else 0
    try:
        code = runner(cmd)
    except OSError as e:
        audit.log(ctx, "uninstall_failed", app=app.name, error=str(e))
        return UninstallResult(False, message=f"Couldn't start the uninstaller ({e}). Use Settings > Apps instead.")
    gone = not _still_installed(ctx, app.name)
    leftovers = [(f, storage.measure(f)[0]) for f, _ in app.data if os.path.isdir(f)]
    leftovers = [(f, s) for f, s in leftovers if s > 0]
    audit.log(ctx, "uninstall_done", app=app.name, exit_code=code, gone=gone,
              leftovers=[f for f, _ in leftovers])
    msg = (f"{app.name} was uninstalled." if gone else
           f"{app.name} is still installed (the uninstaller was cancelled or needs a restart).")
    return UninstallResult(True, gone, msg, leftovers)


def _split(cmd: str) -> list[str]:  # kept for callers that want argv (not used by CreateProcess path)
    return shlex.split(cmd, posix=False)
