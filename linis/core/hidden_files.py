"""Big hidden files: what they are, how big, and what Windows' own tools can do about them (PRD S26).

Read-only. Linis never deletes a hibernation file, page file, disk image or update folder
itself: every change is one of Windows' own fixed commands, run by the admin helper
(``system_helper``) after the user's yes. This module is the contract the app, the CLI
and the chat all use:

* ``find(ctx, env=None) -> list[Hidden]`` — the rows, with only the actions valid now;
* ``ACTIONS`` — every action id; ``commands(item, action, options)`` — the exact argv lists;
* ``preflight(env, action)`` — battery / free-space checks before anything runs.

``Env`` holds everything that touches the real machine (registry, processes, power,
short read-only commands), so tests and the sandbox use a fake one. The sandbox reads
``<home>/.sandbox_system.json`` (see ``Env.sandbox``) and never runs a command.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from .config import Context
from .summarize import size_text

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# ------------------------------------------------------------------ action ids (the contract)
ACTIONS = ("hibernate_off", "hibernate_reduced", "hibernate_on", "compact_vhdx", "wsl_shutdown",
           "component_cleanup", "open_storage_settings", "open_system_protection", "reserved_off", "reserved_on",
           "measure_restore_points", "clear_delivery_opt")
ADMIN_ACTIONS = {"hibernate_off", "hibernate_reduced", "hibernate_on", "compact_vhdx", "component_cleanup",
                 "reserved_off", "reserved_on", "measure_restore_points", "clear_delivery_opt"}
OPENERS = {"open_storage_settings": "ms-settings:storagepolicies",
           "open_system_protection": "SystemPropertiesProtection.exe"}
COMPACT_OPTIONS = {"trim": "Trim first (fstrim inside Linux, then shut WSL down): usually frees more",
                   "sparse": "Auto-shrink from now on (wsl --manage --set-sparse true)"}
LOW_BATTERY = 30           # percent: admin actions are blocked below this on battery
SMALL_GAIN = 100 * 1024**2
BATTERY_LINE = "If your battery runs out during sleep, unsaved work is lost."
NO_STOP = "Can't be stopped once started."

POWER_KEY = r"SYSTEM\CurrentControlSet\Control\Power"
LXSS_KEY = r"Software\Microsoft\Windows\CurrentVersion\Lxss"


# ------------------------------------------------------------------ data
@dataclass
class Action:
    id: str
    label: str
    command: str                       # what runs, for display (exact argv joined)
    frees_estimate: int | None = None
    admin: bool = True
    undo: str = ""
    needs_free: int | None = None      # bytes C: must have free (hibernate on / reduced from off)
    stoppable: bool = False            # always False for admin actions (S26 fix 3)
    options: dict[str, str] = field(default_factory=dict)
    blocked: str | None = None         # why it can't run right now (e.g. not enough free space)


@dataclass
class Hidden:
    key: str
    name: str
    path: str | None                   # display only: the page never sends it back (S20)
    size: int | None                   # None = unknown without admin
    what: str
    tradeoff: str
    in_use: str | None = None
    actions: list[Action] = field(default_factory=list)
    note: str = ""

    def action(self, aid: str) -> Action | None:
        return next((a for a in self.actions if a.id == aid), None)

    def to_dict(self) -> dict:
        return asdict(self)


# ------------------------------------------------------------------ environment (real / sandbox / fake)
def _run(argv: list[str], timeout: float = 15) -> tuple[int, str]:
    try:
        p = subprocess.run(argv, capture_output=True, timeout=timeout, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)
    return p.returncode, decode(p.stdout) + decode(p.stderr)


def decode(b: bytes | str) -> str:
    """wsl.exe writes UTF-16LE; everything else the console code page / UTF-8."""
    if isinstance(b, str):
        return b
    if not b:
        return ""
    if b[:2] in (b"\xff\xfe", b"\xfe\xff") or (len(b) > 3 and b[1:2] == b"\x00" and b[3:4] == b"\x00"):
        try:
            return b.decode("utf-16-le").lstrip("﻿")
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8", "mbcs"):
        try:
            return b.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return b.decode("latin-1")


def _reg_get(hive: str, key: str, value: str):
    import winreg

    root = winreg.HKEY_LOCAL_MACHINE if hive == "HKLM" else winreg.HKEY_CURRENT_USER
    try:
        with winreg.OpenKey(root, key) as k:
            return winreg.QueryValueEx(k, value)[0]
    except OSError:
        return None


def _reg_subkeys(hive: str, key: str) -> list[str]:
    import winreg

    root = winreg.HKEY_LOCAL_MACHINE if hive == "HKLM" else winreg.HKEY_CURRENT_USER
    try:
        with winreg.OpenKey(root, key) as k:
            return [winreg.EnumKey(k, i) for i in range(winreg.QueryInfoKey(k)[0])]
    except OSError:
        return []


def _power() -> tuple[bool, int | None]:
    """(on battery, percent or None)."""
    import ctypes

    class SPS(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]
    s = SPS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
        return False, None
    pct = None if s.BatteryLifePercent == 255 else int(s.BatteryLifePercent)
    return s.ACLineStatus == 0, pct


def _ram() -> int:
    import ctypes

    class MS(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    m = MS()
    m.dwLength = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return int(m.ullTotalPhys)


def _root_sizes(drive: str) -> dict[str, int]:
    """Sizes of the files at the top of the drive, from the folder listing only (fix 6:
    hiberfil.sys / pagefile.sys are never opened)."""
    out: dict[str, int] = {}
    try:
        with os.scandir(drive + "\\") as it:
            for e in it:
                try:
                    if not e.is_dir(follow_symlinks=False):
                        out[e.name.lower()] = e.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
    except OSError:
        pass
    return out


def _dir_size(path: str) -> int | None:
    if not os.path.isdir(path):
        return None
    total = 0
    for dp, dns, fns in os.walk(path):
        for f in fns:
            try:
                total += os.lstat(os.path.join(dp, f)).st_size
            except OSError:
                continue
    return total


@dataclass
class Env:
    run: Callable[[list[str], float], tuple[int, str]]
    reg_get: Callable[[str, str, str], object]
    reg_subkeys: Callable[[str, str], list[str]]
    proc_names: Callable[[], set[str]]               # lowercase process names, e.g. "vmmemwsl"
    held: Callable[[str], bool]
    power: Callable[[], tuple[bool, int | None]]
    ram: Callable[[], int]
    free: Callable[[], int]
    root_sizes: Callable[[], dict[str, int]]
    dir_size: Callable[[str], int | None]
    exists: Callable[[str], bool]
    size_of: Callable[[str], int | None]
    read_text: Callable[[str], str | None]
    localappdata: str
    appdata: str
    system_root: str
    drive: str = "C:"
    sandbox: bool = False

    @classmethod
    def real(cls, ctx: Context) -> "Env":
        from . import inuse

        def names() -> set[str]:
            return {os.path.splitext(p.name)[0].lower() for p in inuse.processes()}

        def size_of(p: str) -> int | None:
            try:
                return os.stat(p).st_size
            except OSError:
                return None

        def read_text(p: str) -> str | None:
            try:
                return Path(p).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                return None
        drive = ctx.system_drive
        return cls(run=_run, reg_get=_reg_get, reg_subkeys=_reg_subkeys, proc_names=names, held=inuse.held,
                   power=_power, ram=_ram, free=lambda: shutil.disk_usage(drive + "\\").free,
                   root_sizes=lambda: _root_sizes(drive), dir_size=_dir_size, exists=os.path.exists,
                   size_of=size_of, read_text=read_text,
                   localappdata=os.environ.get("LOCALAPPDATA", str(ctx.home / "AppData" / "Local")),
                   appdata=os.environ.get("APPDATA", str(ctx.home / "AppData" / "Roaming")),
                   system_root=os.environ.get("SystemRoot", drive + "\\Windows"), drive=drive)

    @classmethod
    def sandbox(cls, ctx: Context) -> "Env":
        """Fake machine from ``<home>/.sandbox_system.json`` (all keys optional)::

            {"hiberfil": 10000000000, "pagefile": 9000000000, "hibernate": "full" | "reduced" | "off",
             "ram": 16000000000, "free": 80000000000, "power": {"battery": false, "percent": 100},
             "procs": ["vmmemwsl"], "running": ["Ubuntu"], "held": ["<relative vhdx>"],
             "distros": [{"name": "Ubuntu", "base": "wsl/ubuntu", "version": 2}],
             "docker_dir": "AppData/Local/Docker/wsl", "sparse": true, "update_downloads": 900000000}

        Paths are relative to the sandbox home; vhdx files are real (fake) files there.
        Commands are never run: ``run`` answers ``wsl --list --running`` / ``wsl --help`` only."""
        home = ctx.home
        try:
            cfg = json.loads((home / ".sandbox_system.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cfg = {}
        lad = str(home / "AppData" / "Local")
        distros = {}
        for i, d in enumerate(cfg.get("distros", [])):
            distros["{%08d-0000-0000-0000-000000000000}" % i] = {
                "BasePath": str(home / d.get("base", "")), "DistributionName": d.get("name", f"distro{i}"),
                "Version": d.get("version", 2), "VhdFileName": d.get("vhd", "ext4.vhdx")}
        hib = cfg.get("hibernate", "full")
        power_values = {"HibernateEnabled": 0 if hib == "off" else 1,
                        "HiberFileType": 1 if hib == "reduced" else 2}
        held_set = {os.path.normcase(str(home / h)) for h in cfg.get("held", [])}

        def reg_get(hive, key, value):
            if key == POWER_KEY:
                return power_values.get(value)
            if key.startswith(LXSS_KEY + "\\"):
                return distros.get(key.rsplit("\\", 1)[1], {}).get(value)
            return None

        def reg_subkeys(hive, key):
            return list(distros) if key == LXSS_KEY else []

        def run(argv, timeout=15):
            low = [a.lower() for a in argv]
            if low[:1] == ["wsl"] and "--running" in low:
                return 0, "\n".join(cfg.get("running", []))
            if low[:1] == ["wsl"] and "--help" in low:
                return 0, "--manage <Distro> --set-sparse" if cfg.get("sparse") else "--manage <Distro> --move"
            return 1, "(sandbox: not run)"

        def size_of(p):
            try:
                return os.stat(p).st_size
            except OSError:
                return None

        def read_text(p):
            try:
                return Path(p).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                return None
        roots = {k: v for k, v in (("hiberfil.sys", cfg.get("hiberfil")), ("pagefile.sys", cfg.get("pagefile")))
                 if v is not None and not (k == "hiberfil.sys" and hib == "off")}
        pw = cfg.get("power", {})
        return cls(run=run, reg_get=reg_get, reg_subkeys=reg_subkeys,
                   proc_names=lambda: {p.lower() for p in cfg.get("procs", [])},
                   held=lambda p: os.path.normcase(p) in held_set,
                   power=lambda: (bool(pw.get("battery", False)), pw.get("percent", 100)),
                   ram=lambda: int(cfg.get("ram", 16 * 1024**3)), free=lambda: int(cfg.get("free", 80 * 1024**3)),
                   root_sizes=lambda: roots,
                   dir_size=lambda p: cfg.get("update_downloads") if p.lower().endswith("download") else None,
                   exists=os.path.exists, size_of=size_of, read_text=read_text,
                   localappdata=lad, appdata=str(home / "AppData" / "Roaming"),
                   system_root=str(home / "Windows"), drive="C:", sandbox=True)


def default_env(ctx: Context) -> Env:
    return Env.sandbox(ctx) if ctx.sandbox else Env.real(ctx)


# ------------------------------------------------------------------ hibernation
def hibernate_state(env: Env, roots: dict[str, int] | None = None) -> str:
    """'off', 'reduced' or 'full'.

    Windows deletes hiberfil.sys when hibernation is off, so the file (seen in the folder
    listing) is the surest sign; ``HibernateEnabled`` is often absent (the default applies).
    Full vs reduced: ``HiberFileType`` (1 = reduced, 2 = full), else the size compared to RAM
    (full ≈ 40%, reduced ≈ 20%)."""
    roots = env.root_sizes() if roots is None else roots
    size = roots.get("hiberfil.sys")
    enabled = env.reg_get("HKLM", POWER_KEY, "HibernateEnabled")
    if size is None or enabled == 0:
        return "off"
    t = env.reg_get("HKLM", POWER_KEY, "HiberFileType")
    if t in (1, 2):
        return "reduced" if t == 1 else "full"
    return "reduced" if size < env.ram() * 0.3 else "full"


def hibernate_commands(state: str, action: str) -> list[list[str]]:
    """Fix 5: the commands follow the current state."""
    if action == "hibernate_off" and state != "off":
        return [["powercfg", "/h", "off"]]
    if action == "hibernate_reduced" and state != "reduced":
        return ([["powercfg", "/h", "on"]] if state == "off" else []) + [["powercfg", "/h", "/type", "reduced"]]
    if action == "hibernate_on" and state != "full":
        return ([["powercfg", "/h", "on"]] if state == "off" else []) + [["powercfg", "/h", "/type", "full"]]
    raise ValueError(f"{action} isn't possible while hibernation is {state}")


def _hibernation(env: Env, roots: dict[str, int]) -> Hidden | None:
    state = hibernate_state(env, roots)
    size = roots.get("hiberfil.sys") if state != "off" else 0
    ram, free = env.ram(), env.free()
    full_need, reduced_need = int(ram * 0.4), int(ram * 0.2)
    off_trade = ("Hibernate and Fast Startup are turned off, so starting the laptop takes a little longer. "
                 + BATTERY_LINE)
    red_trade = ("Fast Startup stays; the Hibernate option goes away. " + BATTERY_LINE)

    def act(aid: str, label: str, frees, undo: str, need=None) -> Action:
        cmds = hibernate_commands(state, aid)
        blocked = None
        if need is not None and free < need:
            blocked = f"needs ~{size_text(need)} free on {env.drive} (only {size_text(free)} free)"
        return Action(aid, label, " ; ".join(subprocess.list2cmdline(c) for c in cmds), frees, True, undo,
                      need, False, {}, blocked)

    actions: list[Action] = []
    if state == "full":
        actions = [act("hibernate_off", "Turn off hibernation", size, "linis system hibernate on"),
                   act("hibernate_reduced", "Make it smaller (reduced)", (size or 0) // 2,
                       "linis system hibernate on")]
        what, trade = "Windows' hibernation file: what's in memory is saved here for Hibernate and Fast Startup.", \
            f"Off: {off_trade} Reduced: {red_trade}"
    elif state == "reduced":
        actions = [act("hibernate_off", "Turn off hibernation", size, "linis system hibernate reduced"),
                   act("hibernate_on", "Turn full hibernation back on", None, "linis system hibernate reduced",
                       need=max(0, full_need - (size or 0)))]
        what, trade = "Windows' hibernation file (reduced: Fast Startup only).", f"Off: {off_trade}"
    else:
        actions = [act("hibernate_on", "Turn hibernation back on", None, "linis system hibernate off", need=full_need),
                   act("hibernate_reduced", "Turn on Fast Startup only (reduced)", None,
                       "linis system hibernate off", need=reduced_need)]
        what, trade = "Hibernation is off, so there is no hibernation file.", \
            "Turning it on uses space on C: again."
    return Hidden("hibernation", "Hibernation file", env.drive + "\\hiberfil.sys", size, what, trade,
                  None, actions, note=f"Hibernation is {state}.")


def _pagefile(env: Env, roots: dict[str, int]) -> Hidden | None:
    size = roots.get("pagefile.sys")
    if size is None:
        return None
    return Hidden("pagefile", "Page file", env.drive + "\\pagefile.sys", size,
                  "Windows uses it as extra memory when RAM is full.",
                  "Linis never changes it: Windows needs it, and apps can crash without it.")


# ------------------------------------------------------------------ disk images
@dataclass
class Vhdx:
    id: str                       # "ubuntu", "docker-desktop", "docker-data" …
    name: str
    path: str
    distro: str | None            # WSL distro name (None for Docker's data disk)
    docker: bool


def norm(path: str) -> str:
    """Fix 9: normalise ``\\\\?\\`` paths."""
    p = str(path)
    if p.startswith("\\\\?\\UNC\\"):
        p = "\\\\" + p[8:]
    elif p.startswith("\\\\?\\"):
        p = p[4:]
    return os.path.normpath(p)


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "disk"


def _docker_dirs(env: Env) -> list[str]:
    out = [os.path.join(env.localappdata, "Docker", "wsl")]
    for name in ("settings-store.json", "settings.json"):
        text = env.read_text(os.path.join(env.appdata, "Docker", name))
        if not text:
            continue
        try:
            data = json.loads(text)
        except ValueError:
            continue
        for k, v in data.items() if isinstance(data, dict) else []:
            if k.lower() in ("customwsldistrodir", "datafolder", "diskimagelocation") and isinstance(v, str) and v:
                out.append(norm(v))
    seen, uniq = set(), []
    for d in out:
        if os.path.normcase(d) not in seen:
            seen.add(os.path.normcase(d))
            uniq.append(d)
    return uniq


def discover_vhdx(env: Env) -> list[Vhdx]:
    """Only disk images Linis finds itself: registered WSL 2 distros and Docker Desktop's known files."""
    found: list[Vhdx] = []
    seen: set[str] = set()

    def add(v: Vhdx) -> None:
        k = os.path.normcase(v.path)
        if k in seen or not v.path.lower().endswith(".vhdx") or not env.exists(v.path):
            return
        seen.add(k)
        found.append(v)
    for guid in env.reg_subkeys("HKCU", LXSS_KEY):
        key = f"{LXSS_KEY}\\{guid}"
        if (env.reg_get("HKCU", key, "Version") or 2) == 1:
            continue                                         # WSL 1: no disk image
        base, name = env.reg_get("HKCU", key, "BasePath"), env.reg_get("HKCU", key, "DistributionName")
        if not base or not name:
            continue
        vhd = env.reg_get("HKCU", key, "VhdFileName") or "ext4.vhdx"
        docker = str(name).lower().startswith("docker-desktop")
        add(Vhdx(_slug(str(name)), str(name), os.path.join(norm(str(base)), str(vhd)), str(name), docker))
    for d in _docker_dirs(env):
        for rel, vid, label in ((os.path.join("disk", "docker_data.vhdx"), "docker-data", "Docker Desktop data"),
                                (os.path.join("data", "ext4.vhdx"), "docker-data", "Docker Desktop data"),
                                ("docker_data.vhdx", "docker-data", "Docker Desktop data")):
            vid2 = vid if not any(f.id == vid for f in found) else f"{vid}-{len(found)}"
            add(Vhdx(vid2, label, os.path.join(d, rel), None, True))
    return found


def running_distros(env: Env) -> set[str]:
    code, out = env.run(["wsl", "--list", "--running", "--quiet"], 10)
    if code != 0:
        return set()
    return {line.strip().lower() for line in out.replace("\x00", "").splitlines() if line.strip()}


def sparse_supported(env: Env) -> bool:
    code, out = env.run(["wsl", "--help"], 10)
    return "--set-sparse" in out.replace("\x00", "")


def vhdx_in_use(env: Env, v: Vhdx, *, procs: set[str] | None = None, running: set[str] | None = None) -> str | None:
    """Fix 2: held open, its distro running, vmmem/vmmemWSL running (+ Docker Desktop for Docker).
    wslservice alone never blocks."""
    if env.held(v.path):
        return "the disk is in use (WSL or Docker is running)"
    running = running_distros(env) if running is None else running
    if v.distro and v.distro.lower() in running:
        return f"WSL is running {v.distro}"
    if v.docker and any(r.startswith("docker-desktop") for r in running):
        return "Docker Desktop is running: quit it first"
    procs = env.proc_names() if procs is None else procs
    if v.docker and "docker desktop" in procs:
        return "Docker Desktop is running: quit it first"
    if {"vmmem", "vmmemwsl"} & procs:
        return "WSL is running"
    return None


def compact_commands(v: Vhdx, options: dict | None = None) -> list[list[str]]:
    """The exact commands for compacting (display + helper). diskpart's script is written by the helper."""
    o = options or {}
    cmds: list[list[str]] = []
    if o.get("trim") and v.distro and not v.docker:
        cmds += [["wsl", "-d", v.distro, "-u", "root", "fstrim", "-av"], ["wsl", "--shutdown"]]
    cmds.append(["diskpart", "/s", f"<script: select vdisk file=\"{v.path}\" / attach vdisk readonly / "
                                   "compact vdisk / detach vdisk>"])
    if o.get("sparse") and v.distro and not v.docker:
        cmds.append(["wsl", "--manage", v.distro, "--set-sparse", "true"])
    return cmds


def _disks(env: Env) -> list[Hidden]:
    out: list[Hidden] = []
    procs, running = env.proc_names(), running_distros(env)
    sparse = None
    for v in discover_vhdx(env):
        busy = vhdx_in_use(env, v, procs=procs, running=running)
        opts: dict[str, str] = {}
        if v.distro and not v.docker:
            opts["trim"] = COMPACT_OPTIONS["trim"]
            if sparse is None:
                sparse = sparse_supported(env)
            if sparse:
                opts["sparse"] = COMPACT_OPTIONS["sparse"]
        compact = Action("compact_vhdx", "Compact the disk", " ; ".join(subprocess.list2cmdline(c)
                         for c in compact_commands(v)), None, True,
                         "Nothing to undo: compacting only gives back unused space.", None, False, opts,
                         busy)
        actions = [compact]
        if busy and ("WSL" in busy or "in use" in busy):
            actions.append(Action("wsl_shutdown", "Shut down WSL", "wsl --shutdown", None, False,
                                  "Start your Linux apps again afterwards.", None, True))
        note = ("Clear Docker in Caches first (docker system prune) so there is space to give back."
                if v.docker else "Delete what you don't need inside Linux first so there is space to give back.")
        out.append(Hidden(f"vhdx:{v.id}", f"{v.name} disk", v.path, env.size_of(v.path),
                          "A virtual disk that grows as Linux/Docker writes files and never shrinks by itself.",
                          f"{NO_STOP} Don't start Docker/WSL until this finishes.", busy, actions, note))
    return out


# ------------------------------------------------------------------ Windows Update & extras
def _windows_rows(env: Env) -> list[Hidden]:
    rows: list[Hidden] = []
    dl = os.path.join(env.system_root, "SoftwareDistribution", "Download")
    dl_size = env.dir_size(dl)
    if dl_size is not None:
        rows.append(Hidden("update_downloads", "Windows Update downloads", dl, dl_size,
                           "Update files Windows already downloaded.",
                           "Windows cleans these itself; its Temporary files page lets you do it now.",
                           actions=[Action("open_storage_settings", "Open Windows' Temporary files page",
                                           OPENERS["open_storage_settings"], None, False, "", None, True)]))
    rows.append(Hidden("component_store", "Windows component store (WinSxS)", None, None,
                       "Older copies of Windows components kept after updates.",
                       f"Old updates can't be uninstalled afterwards. Takes several minutes. {NO_STOP}",
                       actions=[Action("component_cleanup", "Clean up old components",
                                       "dism.exe /Online /Cleanup-Image /StartComponentCleanup", None, True,
                                       "Can't be undone (old updates can no longer be removed).")]))
    rows.append(Hidden("reserved_storage", "Reserved storage", None, None,
                       "Space Windows keeps aside so updates always have room (often about 7 GB).",
                       "Off: updates may fail when C: is nearly full.",
                       actions=[Action("reserved_off", "Turn reserved storage off",
                                       "dism.exe /Online /Set-ReservedStorageState /State:Disabled", None, True,
                                       "linis system reserved on"),
                                Action("reserved_on", "Turn reserved storage on",
                                       "dism.exe /Online /Set-ReservedStorageState /State:Enabled", None, True,
                                       "linis system reserved off")],
                       note="Linis checks the current state first (DISM /Get-ReservedStorageState)."))
    rows.append(Hidden("restore_points", "Restore points", None, None,
                       "Snapshots Windows keeps so you can roll the system back.",
                       "Linis only measures them; change them in System Protection.",
                       actions=[Action("measure_restore_points", "Measure (admin, read-only)",
                                       "vssadmin list shadowstorage", None, True, "Nothing changes."),
                                Action("open_system_protection", "Open System Protection",
                                       OPENERS["open_system_protection"], None, False, "", None, True)]))
    rows.append(Hidden("delivery_opt", "Delivery Optimization cache", None, None,
                       "Update pieces Windows shares with other PCs.",
                       "Windows downloads them again if it needs them.",
                       actions=[Action("clear_delivery_opt", "Clear it",
                                       "powershell -NoProfile -Command Delete-DeliveryOptimizationCache -Force",
                                       None, True, "Nothing to undo; Windows refills it as needed.")]))
    return rows


# ------------------------------------------------------------------ public
def find(ctx: Context, env: Env | None = None) -> list[Hidden]:
    env = env or default_env(ctx)
    roots = env.root_sizes()
    rows: list[Hidden] = []
    for r in (_hibernation(env, roots), _pagefile(env, roots)):
        if r is not None:
            rows.append(r)
    rows += _disks(env)
    rows += _windows_rows(env)
    return rows


def by_key(rows: list[Hidden], key: str) -> Hidden | None:
    return next((r for r in rows if r.key == key), None)


def vhdx_for(env: Env, key: str) -> Vhdx | None:
    if not key.startswith("vhdx:"):
        return None
    return next((v for v in discover_vhdx(env) if f"vhdx:{v.id}" == key), None)


def validate(rows: list[Hidden], key: str, action: str, options: dict | None = None) -> tuple[Hidden, Action]:
    """The page/CLI/chat send key + action id + option names only. Raises ValueError otherwise."""
    if not isinstance(key, str) or not isinstance(action, str) or action not in ACTIONS:
        raise ValueError("Unknown action.")
    row = by_key(rows, key)
    if row is None:
        raise ValueError("Unknown item.")
    act = row.action(action)
    if act is None:
        raise ValueError(f"'{action}' isn't available for {row.name} right now.")
    for k in (options or {}):
        if k not in act.options:
            raise ValueError(f"Unknown option: {k}")
    if act.blocked:
        raise ValueError(act.blocked)
    if action == "compact_vhdx" and row.in_use:
        raise ValueError(f"{row.name}: {row.in_use}")
    return row, act


def preflight(env: Env, action: str) -> dict:
    """Fix 4: {ok, warning, block}. Admin actions are blocked below 30% on battery."""
    if action not in ADMIN_ACTIONS:
        return {"ok": True, "warning": None, "block": None}
    on_battery, pct = env.power()
    if on_battery and pct is not None and pct < LOW_BATTERY:
        return {"ok": False, "warning": None,
                "block": f"Battery is at {pct}%. Plug in the charger first (needs at least {LOW_BATTERY}%)."}
    warn = (f"You're on battery ({pct}%). Plugging in is safer: this can't be stopped once started."
            if on_battery else None)
    return {"ok": True, "warning": warn, "block": None}


def total_known(rows: list[Hidden]) -> int:
    """Bytes the Overview can mention: things Linis can actually act on (not the page file)."""
    return sum(r.size or 0 for r in rows if r.key != "pagefile" and r.actions and any(a.admin for a in r.actions)
               and r.key != "update_downloads")
