"""Is something in use right now? Two read-only checks, no admin needed.

1. A process snapshot (Toolhelp32): every running program's name and .exe path.
   A program running from inside a folder, or a folder named like a running
   program, means "in use".
2. Windows Restart Manager (``RmGetList``): which programs hold given files open
   (or loaded, for DLLs).

Locked files are still caught when deleting: a file that can't be deleted is
skipped and reported. These checks just avoid touching a busy folder at all.
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from dataclasses import dataclass
from typing import Callable, Iterable

RM_GROUP = 1000          # files per Restart Manager call


@dataclass(frozen=True)
class Proc:
    pid: int
    name: str            # e.g. "Discord.exe"
    exe: str             # full path, "" if Windows won't say


# ------------------------------------------------------------------ processes
class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


def processes() -> list[Proc]:
    """Every running process this user can see (name, and exe path when allowed)."""
    if os.name != "nt":
        return []
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.OpenProcess.restype = wintypes.HANDLE
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == wintypes.HANDLE(-1).value:
        return []
    out: list[Proc] = []
    try:
        e = _PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(e)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            pid, name, exe = e.th32ProcessID, e.szExeFile, ""
            h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if h:
                buf = ctypes.create_unicode_buffer(1024)
                n = wintypes.DWORD(1024)
                if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                    exe = buf.value
                k32.CloseHandle(h)
            out.append(Proc(pid, name, exe))
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    return out


class _MODULEENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("th32ModuleID", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("GlblcntUsage", wintypes.DWORD), ("ProccntUsage", wintypes.DWORD),
                ("modBaseAddr", ctypes.c_void_p), ("modBaseSize", wintypes.DWORD), ("hModule", wintypes.HMODULE),
                ("szModule", ctypes.c_wchar * 256), ("szExePath", ctypes.c_wchar * 260)]


def loaded_modules(procs: Iterable[Proc], under: list[str]) -> list[tuple[str, str]]:
    """(module path, process name) for DLLs that running programs loaded from inside ``under``."""
    if os.name != "nt":
        return []
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    roots = [_nc(u).rstrip("\\/") + os.sep for u in under]
    out: list[tuple[str, str]] = []
    for p in procs:
        if p.pid in (0, 4):
            continue
        snap = k32.CreateToolhelp32Snapshot(0x8 | 0x10, p.pid)   # SNAPMODULE | SNAPMODULE32
        if not snap or snap == wintypes.HANDLE(-1).value:
            continue
        try:
            m = _MODULEENTRY32W()
            m.dwSize = ctypes.sizeof(m)
            ok = k32.Module32FirstW(snap, ctypes.byref(m))
            while ok:
                path = _nc(m.szExePath)
                if any(path.startswith(r) for r in roots):
                    out.append((path, p.name))
                ok = k32.Module32NextW(snap, ctypes.byref(m))
        finally:
            k32.CloseHandle(snap)
    return out


# ------------------------------------------------------------------ Restart Manager
class _RM_UNIQUE_PROCESS(ctypes.Structure):
    _fields_ = [("dwProcessId", wintypes.DWORD), ("ProcessStartTime", wintypes.FILETIME)]


class _RM_PROCESS_INFO(ctypes.Structure):
    _fields_ = [("Process", _RM_UNIQUE_PROCESS), ("strAppName", ctypes.c_wchar * 256),
                ("strServiceShortName", ctypes.c_wchar * 64), ("ApplicationType", ctypes.c_int),
                ("AppStatus", wintypes.ULONG), ("TSSessionId", wintypes.DWORD), ("bRestartable", wintypes.BOOL)]


def locking_apps(paths: list[str]) -> list[str]:
    """Names of programs holding any of ``paths`` open. [] if none (or Windows can't tell)."""
    if os.name != "nt" or not paths:
        return []
    try:
        rm = ctypes.WinDLL("rstrtmgr")
    except OSError:
        return []
    names: set[str] = set()
    for i in range(0, len(paths), RM_GROUP):
        group = paths[i:i + RM_GROUP]
        session = wintypes.DWORD()
        key = ctypes.create_unicode_buffer(64)
        if rm.RmStartSession(ctypes.byref(session), 0, key) != 0:
            return sorted(names)
        try:
            arr = (ctypes.c_wchar_p * len(group))(*group)
            if rm.RmRegisterResources(session, len(group), arr, 0, None, 0, None) != 0:
                continue
            needed, count, reasons = wintypes.UINT(0), wintypes.UINT(0), wintypes.DWORD(0)
            r = rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), None, ctypes.byref(reasons))
            if r == 234 and needed.value:  # ERROR_MORE_DATA
                info = (_RM_PROCESS_INFO * needed.value)()
                count = wintypes.UINT(needed.value)
                if rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), info,
                                ctypes.byref(reasons)) == 0:
                    for k in range(count.value):
                        names.add(info[k].strAppName or f"process {info[k].Process.dwProcessId}")
        finally:
            rm.RmEndSession(session)
    return sorted(names)


# ------------------------------------------------------------------ quick probe
_k32 = None


def held(path: str) -> bool:
    """True if another program holds ``path`` so that it couldn't be deleted now.

    Asks Windows for a DELETE handle while sharing everything (read-only probe: the
    handle is closed at once, nothing is changed). A sharing violation or access denied
    means a program has it open without allowing deletion, e.g. a loaded DLL."""
    global _k32
    if os.name != "nt":
        return False
    if _k32 is None:
        _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _k32.CreateFileW.restype = wintypes.HANDLE
        _k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    DELETE, SHARE_ALL, OPEN_EXISTING = 0x00010000, 7, 3
    FLAGS = 0x02000000 | 0x00200000            # BACKUP_SEMANTICS | OPEN_REPARSE_POINT (never follow links)
    h = _k32.CreateFileW(path, DELETE, SHARE_ALL, None, OPEN_EXISTING, FLAGS, None)
    if h in (None, wintypes.HANDLE(-1).value):
        return ctypes.get_last_error() in (5, 32)   # access denied, sharing violation
    _k32.CloseHandle(h)
    return False


# ------------------------------------------------------------------ the check used by temp cleanup
def _nc(p: str) -> str:
    return os.path.normcase(os.path.normpath(p))


class InUse:
    """Answers "is this folder/file in use?" for one cleanup run.

    ``procs`` and ``rm`` can be replaced (tests, sandbox): ``rm(paths) -> [app names]``.
    """

    GENERIC = {"svchost", "conhost", "system", "idle", "registry", "explorer", "dllhost", "runtimebroker",
               "python", "pythonw", "cmd", "powershell", "pwsh", "bash", "node", "setup", "install", "update",
               "linis", "linis-cli", "temp", "tmp", "msiexec"}

    def __init__(self, procs: Iterable[Proc] | None = None,
                 rm: Callable[[list[str]], list[str]] | None = None, *, max_files: int = 2000,
                 probe: Callable[[str], bool] | None = None,
                 modules: list[tuple[str, str]] | None = None, roots: list[str] | None = None) -> None:
        real = procs is None
        self.procs = list(processes() if procs is None else procs)
        # DLLs loaded from the cleaned folders (real runs only; tests pass ``modules``).
        if modules is None:
            modules = loaded_modules(self.procs, roots) if real and roots else []
        self._mods = [(_nc(m), n) for m, n in modules]
        self.rm = locking_apps if rm is None else rm
        # The quick probe filters files before the (slow) Restart Manager names the program.
        # With a fake ``rm`` and no ``probe`` (tests), every file goes straight to ``rm``.
        self.probe = probe if probe is not None else (held if rm is None else None)
        self.max_files = max_files
        self._exe = [(_nc(p.exe), p.name) for p in self.procs if p.exe]
        self._names = {os.path.splitext(p.name)[0].lower(): p.name for p in self.procs}

    def by_process(self, path: str) -> str | None:
        """Cheap check: a program running from inside ``path``, or named like it."""
        p = _nc(path)
        for exe, name in self._exe:
            if exe == p or exe.startswith(p + os.sep):
                return f"{name} is running from here"
        for mod, name in self._mods:
            if mod == p or mod.startswith(p + os.sep):
                return f"{name} has a file from here loaded"
        stem = os.path.splitext(os.path.basename(p))[0].lower()
        if stem and stem not in self.GENERIC and stem in self._names:
            return f"{self._names[stem]} is running (same name)"
        return None

    def open_in_many(self, groups: list[list[str]], *, cancel=None) -> dict[int, str]:
        """Restart Manager over many items at once: {group index: reason} for the busy ones.
        Files are asked about RM_GROUP at a time; only a group with a hit is split further."""
        flat = [(k, f) for k, files in enumerate(groups) for f in files[: self.max_files] if f]
        out: dict[int, str] = {}
        if self.probe is not None:
            hits: list[tuple[int, str]] = []
            for k, f in flat:
                if cancel is not None and cancel():
                    return out
                if k not in {h for h, _ in hits[-1:]} and self.probe(f):
                    hits.append((k, f))
            for k, f in hits:
                if k not in out:
                    apps = self.rm([f])
                    out[k] = ("open in " + ", ".join(apps[:3])) if apps else "a program has a file open"
            return out

        def probe(chunk: list[tuple[int, str]]) -> None:
            if not chunk or (cancel is not None and cancel()):
                return
            owners = {k for k, _ in chunk}
            if owners <= set(out):
                return
            apps = self.rm([f for _, f in chunk])
            if not apps:
                return
            if len(owners) == 1:
                out[next(iter(owners))] = "open in " + ", ".join(apps[:3])
                return
            mid = len(chunk) // 2
            probe(chunk[:mid])
            probe(chunk[mid:])

        for i in range(0, len(flat), RM_GROUP):
            probe(flat[i:i + RM_GROUP])
        return out

    def why(self, path: str, files: list[str] | None = None) -> str | None:
        """A reason if ``path`` (file or folder) is in use, else None.
        ``files``: the files inside (newest first); only the first ``max_files`` are asked about."""
        w = self.by_process(path)
        if w is not None:
            return w
        targets = (files if files is not None else [path])[: self.max_files]
        targets = [t for t in targets if t]
        if self.probe is not None:
            targets = [t for t in targets if self.probe(t)][:20]
        if targets:
            apps = self.rm(targets)
            if apps:
                return "open in " + ", ".join(apps[:3])
        return None
