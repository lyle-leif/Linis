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

from . import audit, classifier, storage, recyclebin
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
    ("capcut", "Most of its size is usually YOUR video projects (User Data\\Projects), not cache. "
               "Delete old projects inside CapCut, or remove the app but keep your projects."),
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
    reg_key: str = ""                      # e.g. HKCU\Software\...\Uninstall\CapCut (for force remove)
    icon: str = ""                         # the registry's DisplayIcon ("C:\x\app.exe,0"); only shown, never run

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
            known = App.__dataclass_fields__
            apps.append(App(**{k: x for k, x in a.items() if k in known}))
        return cls(d["created_at"], apps, d.get("seconds", 0.0))


# --------------------------------------------------------------------------- #
# Reading the installed list
# --------------------------------------------------------------------------- #
def _from_registry() -> list[App]:
    import winreg

    key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    out: dict[str, App] = {}
    for hive, view, scope, prefix in (
            (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY, "machine", "HKLM\\" + key),
            (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY, "machine",
             "HKLM\\SOFTWARE\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall"),
            (winreg.HKEY_CURRENT_USER, 0, "user", "HKCU\\" + key)):
        try:
            root = winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view)
        except OSError:
            continue
        with root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                try:
                    sub = winreg.EnumKey(root, i)
                    with winreg.OpenKey(root, sub) as k:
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
                        display_icon = str(v("DisplayIcon") or "").strip()
                        if not loc:
                            icon = display_icon.split(",")[0].strip().strip('"')
                            if icon.lower().endswith(".exe") and os.path.isabs(icon):
                                loc = os.path.dirname(icon)
                        app = App(name=name, publisher=str(v("Publisher") or ""), version=str(v("DisplayVersion") or ""),
                                  install_location=loc, uninstall=str(v("UninstallString") or ""),
                                  estimated_kb=int(v("EstimatedSize", 0) or 0), scope=scope,
                                  install_date=str(v("InstallDate") or ""),
                                  system_component=bool(v("SystemComponent", 0)),
                                  reg_key=prefix + "\\" + sub, icon=display_icon)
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
                        system_component=bool(a.get("system", False)), reg_key=a.get("reg_key", ""),
                        icon=a.get("icon", "")))
    return apps


def installed(ctx: Context) -> list[App]:
    return _from_sandbox(ctx) if ctx.sandbox else _from_registry()


# --------------------------------------------------------------------------- #
# Classifying and measuring
# --------------------------------------------------------------------------- #
DEV_TOOL_REASON = "programming tool — Linis protects everything related to programming"


def is_dev_tool(app: App) -> bool:
    return bool(_DEV_APP_RE.search(app.name) or classifier._DEV_TOOL_RE.search(app.name))


def hard_block(app: App) -> str | None:
    """Never removable, not even by force: Windows parts, drivers, shared runtimes."""
    name = app.name
    if app.system_component or _SYSTEM_APP_RE.search(name) or _SYSTEM_APP_RE.search(app.publisher or "") and \
            re.search(r"driver|runtime|chipset", name, re.I):
        return "part of Windows, a driver or a shared runtime — other apps need it"
    return None


def protection(app: App) -> str | None:
    if is_dev_tool(app):
        return DEV_TOOL_REASON
    block = hard_block(app)
    if block:
        return block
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


class UninstallerMissing(Exception):
    """The registered uninstall command doesn't point at a program that exists."""


def _split_args(text: str) -> list[str]:
    """Windows command-line rules (CommandLineToArgvW), so quoting works like Explorer's."""
    text = text.strip()
    if not text:
        return []
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        f = ctypes.windll.shell32.CommandLineToArgvW
        f.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
        f.restype = ctypes.POINTER(wintypes.LPWSTR)
        n = ctypes.c_int()
        # a dummy program name first: argv[0] has different quoting rules
        argv = f("x " + text, ctypes.byref(n))
        try:
            return [argv[i] for i in range(1, n.value)]
        finally:
            ctypes.windll.kernel32.LocalFree(argv)
    return shlex.split(text, posix=False)


def uninstall_command(app: App, *, exists=os.path.isfile) -> list[str]:
    """The app's registered uninstaller as [program, *args].

    MSI 'modify' (/I) becomes 'remove' (/X). Registry strings are often unquoted
    (``C:\\Users\\Lyle Daniel\\...\\uninst.exe``); Windows would then try
    ``C:\\Users\\Lyle`` first. We pick the LONGEST prefix ending in .exe that exists.
    """
    cmd = app.uninstall.strip()
    m = re.match(r'(?i)^"?msiexec(\.exe)?"?\s+/[ix]\s*(\{[0-9a-f-]+\})', cmd)
    if m:
        return ["msiexec.exe", "/x", m.group(2)]
    if cmd.startswith('"'):
        end = cmd.find('"', 1)
        exe = cmd[1:end] if end > 0 else cmd[1:]
        rest = cmd[end + 1:] if end > 0 else ""
        if not exists(exe):
            raise UninstallerMissing(f"The uninstaller file is missing: {exe}")
        return [exe, *_split_args(rest)]
    best = None
    for mm in re.finditer(r"(?i)\.exe(?=\s|$)", cmd):
        cand = cmd[:mm.end()]
        if exists(cand):
            best = mm.end()
    if best is None:
        first = cmd.split()[0] if cmd.split() else cmd
        if re.fullmatch(r"(?i)[a-z0-9_.-]+\.exe", first):        # bare name on PATH, e.g. rundll32.exe
            return [first, *_split_args(cmd[len(first):])]
        raise UninstallerMissing(f"The uninstaller file is missing: {cmd}")
    return [cmd[:best], *_split_args(cmd[best:])]


def _shell_run(argv: list[str], *, wait: bool = True, verb: str = "open") -> int:
    """Start a program the way Explorer does (ShellExecuteEx): a program that needs admin
    shows the normal Windows prompt. Returns its exit code (1223 if the prompt was declined)."""
    import ctypes
    from ctypes import wintypes

    class SEI(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR),
                    ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
                    ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                    ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY), ("dwHotKey", wintypes.DWORD),
                    ("hIcon", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]

    sei = SEI()
    sei.cbSize = ctypes.sizeof(SEI)
    sei.fMask = 0x00000040 | 0x00000400            # NOCLOSEPROCESS | FLAG_NO_UI
    sei.lpVerb = verb
    sei.lpFile = argv[0]
    sei.lpParameters = subprocess.list2cmdline(argv[1:]) if len(argv) > 1 else None
    sei.lpDirectory = os.path.dirname(argv[0]) or None
    sei.nShow = 1
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(sei)):
        err = ctypes.GetLastError()
        if err == 1223:
            return 1223
        raise OSError(err, ctypes.FormatError(err))
    if not sei.hProcess:
        return 0
    try:
        if not wait:
            return 0
        ctypes.windll.kernel32.WaitForSingleObject(sei.hProcess, 0xFFFFFFFF)
        code = wintypes.DWORD()
        ctypes.windll.kernel32.GetExitCodeProcess(sei.hProcess, ctypes.byref(code))
        return code.value
    finally:
        ctypes.windll.kernel32.CloseHandle(sei.hProcess)


def _still_installed(ctx: Context, name: str) -> bool:
    return any(a.name == name for a in installed(ctx))


CANCELLED_CODES = {1602, 1223}   # MSI "user cancelled", Windows "operation cancelled"


def wait_until_gone(ctx: Context, name: str, *, timeout: float = 300.0, poll: float = 2.0,
                    sleep=time.sleep, clock=time.monotonic) -> bool:
    """Many uninstallers start a helper and exit at once: watch the registry until the app is gone."""
    deadline = clock() + timeout
    while True:
        if not _still_installed(ctx, name):
            return True
        if clock() >= deadline:
            return False
        sleep(poll)


def uninstall(ctx: Context, app: App, *, runner=None, wait: bool = True, timeout: float = 300.0,
              poll: float = 2.0, sleep=time.sleep, allow_dev_tool: bool = False) -> UninstallResult:
    """Start the app's official uninstaller. Call ONLY after the human confirmed (the CLI asks y/N).

    ``runner`` is for tests; in sandbox mode no real program is ever started. After the
    uninstaller returns, the registry is polled for up to ``timeout`` seconds.
    """
    if app.protected and not (allow_dev_tool and app.protected == DEV_TOOL_REASON):
        return UninstallResult(False, message=f"Linis won't uninstall {app.name}: {app.protected}.")
    if not app.uninstall:
        return UninstallResult(False, message=f"{app.name} has no uninstaller. Use Settings > Apps, "
                                              "or Force remove.")
    try:
        # sandbox: fake apps have fake paths, and real uninstallers are never started anyway
        cmd = uninstall_command(app, exists=(lambda p: True) if ctx.sandbox else os.path.isfile)
    except UninstallerMissing as e:
        audit.log(ctx, "uninstall_failed", app=app.name, error=str(e))
        return UninstallResult(False, message=f"{e}. Nothing was changed. You can Force remove {app.name}.")
    audit.log(ctx, "uninstall_start", app=app.name, command=subprocess.list2cmdline(cmd))
    if runner is None:
        if ctx.sandbox:
            return UninstallResult(False, message="Sandbox mode: real uninstallers are never started.")

        def runner(c):
            return _shell_run(c, wait=wait)
    try:
        code = runner(cmd)
    except OSError as e:
        audit.log(ctx, "uninstall_failed", app=app.name, error=str(e))
        return UninstallResult(False, message=f"Couldn't start the uninstaller ({e}). Nothing was changed. "
                                              f"You can Force remove {app.name}, or use Settings > Apps.")
    if code in CANCELLED_CODES:
        gone = not _still_installed(ctx, app.name)
        if not gone:
            audit.log(ctx, "uninstall_done", app=app.name, exit_code=code, gone=False)
            return UninstallResult(True, False, f"The uninstaller was cancelled. {app.name} is still installed; "
                                                "nothing was changed.")
    else:
        gone = wait_until_gone(ctx, app.name, timeout=timeout if wait else 0, poll=poll, sleep=sleep)
    leftovers = [(f, storage.measure(f)[0]) for f, _ in app.data if os.path.isdir(f)]
    leftovers = [(f, s) for f, s in leftovers if s > 0]
    audit.log(ctx, "uninstall_done", app=app.name, exit_code=code, gone=gone,
              leftovers=[f for f, _ in leftovers])
    msg = (f"{app.name} was uninstalled." if gone else
           f"{app.name} is still installed (the uninstaller was cancelled, is still open, or needs a restart).")
    return UninstallResult(True, gone, msg, leftovers)


def still_installed(ctx: Context, name: str) -> bool:
    return _still_installed(ctx, name)


# --------------------------------------------------------------------------- #
# Leftovers: what may be removed after an uninstall (or as "clear cache")
# --------------------------------------------------------------------------- #
# Folders that hold the user's own work: never removed silently, always shown first.
WORK_RE = re.compile(r"^(projects?|drafts?|documents?|my ?documents|saves?|save ?games?|saved ?games|backups?|"
                     r"exports?|videos?|pictures?|photos?|music|recordings?|templates|user ?projects?|"
                     r"workspaces?|library)$", re.I)
# Folders that are only cache: safe to clear while the app is closed.
CACHE_RE = re.compile(r"^(cache|caches|code ?cache|gpu ?cache|shader ?cache|dawncache|grshadercache|"
                      r"graphitedawncache|.*_cache|cache_.*|.*cache|cache.*|temp|tmp|logs?|crashpad|"
                      r"crash ?reports?|crashes|dumps?)$", re.I)
_REPO_MARKERS = (".git", ".hg", ".svn")
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_NEVER = {"packages", "microsoft", "temp", "programs", "google", "mozilla", "nvidia", "intel", "amd",
          "windows", "common files", "package cache", "crashdumps", "d3dscache"}


def is_link(path: str) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT) or os.path.islink(path)


def _walk_dirs(root: str, max_depth: int = 5):
    """(path, name, depth) of folders under root, never following links. Bounded."""
    stack = [(root, 0)]
    seen = 0
    while stack:
        d, depth = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            try:
                if not e.is_dir(follow_symlinks=False) or recyclebin.entry_is_reparse(e):
                    continue
            except OSError:
                continue
            seen += 1
            if seen > 20000:
                return
            yield e.path, e.name, depth + 1
            if depth + 1 < max_depth:
                stack.append((e.path, depth + 1))


def has_repo(folder: str, max_depth: int = 6) -> str | None:
    """A code repository (.git/.hg/.svn) somewhere inside: then the folder is never removed (S12)."""
    for m in _REPO_MARKERS:
        if os.path.exists(os.path.join(folder, m)):
            return folder
    n = 0
    for path, name, _ in _walk_dirs(folder, max_depth):
        n += 1
        if name.lower() in _REPO_MARKERS:
            return os.path.dirname(path)
        if n >= 19999:
            return folder + " (too many folders to check — assumed)"
    return None


def user_work(folder: str, skip: str = "") -> list[tuple[str, int]]:
    """Subfolders that look like the user's own work (Projects, Drafts, Saves...), with sizes.
    ``skip``: the program folder (its built-in 'Templates' etc. are not the user's work)."""
    found: list[str] = []
    sk = os.path.normcase(skip.rstrip("\\/")) if skip else ""
    for path, name, _ in _walk_dirs(folder, 4):
        np_ = os.path.normcase(path)
        if sk and (np_ == sk or np_.startswith(sk + os.sep)):
            continue
        rel_parts = os.path.relpath(path, folder).split(os.sep)[:-1]
        if any(CACHE_RE.match(part) for part in rel_parts):
            continue   # Cache\music is cache, not the user's music
        if WORK_RE.match(name) and not any(path.startswith(f + os.sep) for f in found):
            found.append(path)
    out = [(f, storage.measure(f)[0]) for f in found]
    return [(f, s) for f, s in out if s > 0]


def split_around(folder: str, keep: list[str]) -> list[str]:
    """Paths to remove so that everything in ``folder`` goes EXCEPT the ``keep`` folders."""
    nk = [os.path.normcase(os.path.normpath(k)) for k in keep]
    nf = os.path.normcase(os.path.normpath(folder))
    if not any(k.startswith(nf + os.sep) for k in nk):
        return [] if nf in nk else [folder]
    out: list[str] = []
    for e in _safe_scandir(folder):
        ne = os.path.normcase(os.path.normpath(e.path))
        if ne in nk:
            continue
        if any(k.startswith(ne + os.sep) for k in nk):
            out += split_around(e.path, keep)
        else:
            out.append(e.path)
    return out


def cache_folders(folder: str) -> list[tuple[str, int]]:
    """Cache-only subfolders (Cache, Code Cache, GPUCache, temp, logs...), never inside user work."""
    found: list[str] = []
    work = [f for f, _ in user_work(folder)]
    if CACHE_RE.match(os.path.basename(folder.rstrip("\\/"))):
        return [(folder, storage.measure(folder)[0])]
    for path, name, _ in _walk_dirs(folder, 5):
        if any(path.startswith(f + os.sep) or path == f for f in found + work):
            continue
        if CACHE_RE.match(name):
            found.append(path)
    out = [(f, storage.measure(f)[0]) for f in found]
    return [(f, s) for f, s in out if s > 0]


def _data_roots(ctx: Context) -> list[str]:
    roots = [str(ctx.home / r) for r in DATA_ROOTS]
    if not ctx.sandbox:
        roots.append(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    return [os.path.normcase(os.path.normpath(r)) for r in roots]


def _vendor_parent(folder: str, app: App) -> bool:
    """AppData\\Local\\ByteDance (the publisher's folder) — not the app's own subfolder."""
    name = _norm(os.path.basename(folder.rstrip("\\/")))
    pub = [w for w in re.split(r"[^a-z0-9]+", (app.publisher or "").lower()) if w]
    app_name = _norm("".join(app_words(app.name)[:2]))
    if name in PUBLISHERS:
        return True
    full = _norm("".join(app_words(app.name)))
    if pub and name in (_norm(pub[0]), _norm("".join(pub[:2]))) and name != full:
        return True   # AppData\\Local\\Lenovo for "Lenovo Now": Vantage, Legion... live there too
    # "Zeta\\Video Editor": the app's own folder is a child, so this is the publisher's parent.
    words = app_words(app.name)
    own = {_norm("".join(words)), _norm("".join(words[1:])), _norm("".join(words[:2]))} - {name, ""}
    return any(_norm(c.name) in own for c in _safe_scandir(folder) if c.is_dir())


@dataclass
class Leftover:
    path: str
    size: int
    ok: bool = True
    reason: str = ""                # why it is kept
    work: list[tuple[str, int]] = field(default_factory=list)   # the user's own work inside


def removal_targets(ctx: Context, app: App, *, cache_only: bool = False,
                    report: "AppsReport | None" = None) -> list[Leftover]:
    """Folders Linis may remove for this app, each re-measured now and checked.

    Only the app's OWN data folders (from the report), only inside AppData / ProgramData,
    never a root, a vendor parent, a link, a folder with a code repository, or a folder
    another installed app also uses.
    """
    roots = _data_roots(ctx)
    others = [a for a in (report.apps if report else []) if a.name != app.name]
    other_keys = {k for a in others for k in _keys(a)}

    def check(f: str, *, as_cache: bool) -> Leftover:
        nf = os.path.normcase(os.path.normpath(f))
        lo = Leftover(f, storage.measure(f)[0])
        parent_root = next((r for r in roots if nf.startswith(r + os.sep)), None)
        if parent_root is None:
            lo.ok, lo.reason = False, "outside AppData/ProgramData"
        elif nf in roots or os.path.basename(nf) in _NEVER and os.path.dirname(nf) == parent_root:
            lo.ok, lo.reason = False, "a shared Windows folder"
        elif is_link(f):
            lo.ok, lo.reason = False, "a link to somewhere else"
        elif not as_cache and _vendor_parent(f, app):
            lo.ok, lo.reason = False, "the publisher's folder (other apps may use it)"
        elif (repo := has_repo(f)):
            lo.ok, lo.reason = False, f"it contains a code project ({repo}) — Linis protects code"
        elif not as_cache and (other := next((c.name for c in _safe_scandir(f)
                                               if c.is_dir() and _norm(c.name) in other_keys), None)):
            lo.ok, lo.reason = False, f"another installed app keeps data in it ({other})"
        return lo

    out: list[Leftover] = []
    for f in [f for f, _ in app.data if os.path.isdir(f)]:
        lo = check(f, as_cache=False)           # the app's own folder must pass every check first
        if not cache_only:
            if lo.ok:
                lo.work = user_work(f, skip=app.install_location)
            if lo.size > 0 or not lo.ok:
                out.append(lo)
            continue
        if not lo.ok:
            out.append(lo)                       # shown as kept, its caches are not touched
            continue
        for c, _ in cache_folders(f):
            clo = check(c, as_cache=True)
            if clo.size > 0 or not clo.ok:
                out.append(clo)
    out.sort(key=lambda x: -x.size)
    return out


def _safe_scandir(folder: str) -> list:
    try:
        return [e for e in os.scandir(folder) if not is_link(e.path)]
    except OSError:
        return []


# --------------------------------------------------------------------------- #
# Running programs (no new dependency: Win32 API through ctypes)
# --------------------------------------------------------------------------- #
def _process_paths() -> list[tuple[int, str]]:
    import ctypes
    from ctypes import wintypes

    psapi, k32 = ctypes.WinDLL("psapi"), ctypes.WinDLL("kernel32")
    arr = (wintypes.DWORD * 4096)()
    needed = wintypes.DWORD()
    if not psapi.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(needed)):
        return []
    out = []
    for pid in arr[: needed.value // ctypes.sizeof(wintypes.DWORD)]:
        h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            continue
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                out.append((int(pid), buf.value))
        finally:
            k32.CloseHandle(h)
    return out


def running_in(folders: list[str], processes=None) -> list[tuple[int, str]]:
    """Programs running from inside these folders (they'd lock files and break mid-delete)."""
    procs = processes if processes is not None else _process_paths()
    keys = [os.path.normcase(os.path.normpath(f)) + os.sep for f in folders if f]
    return [(pid, exe) for pid, exe in procs if any(os.path.normcase(exe).startswith(k) for k in keys)]


def app_folders(app: App) -> list[str]:
    return [f for f in [app.install_location, *[f for f, _ in app.data]] if f]


def _split(cmd: str) -> list[str]:  # kept for callers that want argv (not used by CreateProcess path)
    return shlex.split(cmd, posix=False)
