"""Recycle Bin: send files there, find them again, restore them, check capacity.

How the Windows Recycle Bin stores a deleted file (Vista and later):

    C:\\$Recycle.Bin\\<your SID>\\$IABC123.txt   <- small "info" file
    C:\\$Recycle.Bin\\<your SID>\\$RABC123.txt   <- the actual file, renamed

The ``$I`` file layout (version 2, Windows 10+), little-endian:

    offset 0   int64   version (2)
    offset 8   int64   original size in bytes
    offset 16  int64   deletion time (FILETIME: 100ns ticks since 1601-01-01 UTC)
    offset 24  int32   path length in characters (including the trailing NUL)
    offset 28  utf-16  original full path

Version 1 (Vista/7/8) has a fixed 520-byte path at offset 24 instead.

``send2trash`` can put files in the bin but cannot take them out again. Restoring
is just moving ``$R…`` back to the original path and removing ``$I…`` — that's
what Explorer's "Restore" does too.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import struct
import subprocess
import time
import winreg
from ctypes import wintypes
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from send2trash import send2trash

_EPOCH_DIFF = 11644473600  # seconds between 1601-01-01 and 1970-01-01


@dataclass(frozen=True)
class RecycleEntry:
    info_path: Path      # $I...
    data_path: Path      # $R...
    original: Path
    size: int
    deleted_at: float    # unix seconds


@dataclass(frozen=True)
class BinCapacity:
    max_bytes: int
    used_bytes: int
    nuke_on_delete: bool  # True = bin disabled, files are deleted permanently
    source: str           # where max_bytes came from

    @property
    def free_bytes(self) -> int:
        return max(0, self.max_bytes - self.used_bytes)


class RecycleError(OSError):
    pass


# --------------------------------------------------------------------------- #
# Locating the bin
# --------------------------------------------------------------------------- #
@lru_cache(maxsize=1)
def current_sid() -> str:
    out = subprocess.run(
        ["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, check=True
    ).stdout.strip()
    return out.rsplit(",", 1)[1].strip().strip('"')


def bin_dir(drive: str) -> Path:
    return Path(f"{drive.rstrip(':').upper()}:\\$Recycle.Bin") / current_sid()


# --------------------------------------------------------------------------- #
# $I parsing
# --------------------------------------------------------------------------- #
def parse_info_file(info_path: Path) -> RecycleEntry | None:
    try:
        data = info_path.read_bytes()
    except OSError:
        return None
    if len(data) < 24:
        return None
    version, size, filetime = struct.unpack_from("<qqq", data, 0)
    if version == 2:
        (nchars,) = struct.unpack_from("<i", data, 24)
        raw = data[28 : 28 + nchars * 2]
    elif version == 1:
        raw = data[24 : 24 + 520]
    else:
        return None
    original = raw.decode("utf-16-le", errors="replace").split("\x00", 1)[0]
    if not original:
        return None
    deleted_at = filetime / 10_000_000 - _EPOCH_DIFF
    data_path = info_path.with_name("$R" + info_path.name[2:])
    return RecycleEntry(info_path, data_path, Path(original), size, deleted_at)


def list_entries(drive: str = "C:") -> list[RecycleEntry]:
    d = bin_dir(drive)
    out: list[RecycleEntry] = []
    try:
        with os.scandir(d) as it:
            for e in it:
                if e.name.startswith("$I"):
                    entry = parse_info_file(Path(e.path))
                    if entry is not None:
                        out.append(entry)
    except FileNotFoundError:
        pass
    return out


VERIFY_TIMEOUT = 3.0  # seconds to wait for the bin's record of a recycled file


def _long(path: str | os.PathLike[str]) -> Path:
    """Absolute path with 8.3 short names (``LYLEDA~1``) expanded, as the bin stores it.
    Works for paths that no longer exist (the existing part is resolved)."""
    return Path(os.path.realpath(os.path.abspath(path)))


def find_entry(original: str | os.PathLike[str], since: float = 0.0, drive: str | None = None) -> RecycleEntry | None:
    """Newest bin entry for ``original`` deleted at or after ``since`` (still present)."""
    original = _long(original)
    drive = drive or original.drive
    key = os.path.normcase(str(original))
    matches = [
        e for e in list_entries(drive)
        if os.path.normcase(str(_long(e.original))) == key
        and e.deleted_at >= since - 2  # FILETIME vs time.time() rounding slack
        and os.path.lexists(e.data_path)
    ]
    return max(matches, key=lambda e: e.deleted_at, default=None)


# --------------------------------------------------------------------------- #
# Recycle / restore
# --------------------------------------------------------------------------- #
def recycle(path: str | os.PathLike[str]) -> RecycleEntry:
    """Send one file to the bin and *prove* it landed there.

    If it can't be found in the bin afterwards, raise — the caller must stop
    the batch, because Windows may have deleted it permanently.
    """
    path = _long(path)  # the bin records long names: C:\Users\Lyle Daniel, not LYLEDA~1
    before = time.time()
    send2trash(str(path))
    if path.exists():
        raise RecycleError(f"File still exists after recycling: {path}")
    # Windows sometimes writes the bin's $I record a moment after the move returns
    # (seen ~1 in 150 recycles, ~0.1 s late). Wait briefly before calling it lost.
    entry = find_entry(path, since=before)
    deadline = time.monotonic() + VERIFY_TIMEOUT
    while entry is None and time.monotonic() < deadline:
        time.sleep(0.05)
        entry = find_entry(path, since=before)
    if entry is None:
        raise RecycleError(f"File left its folder but was not found in the Recycle Bin: {path}")
    return entry


def restore_target(original: Path) -> Path:
    """Original path, or ``name (restored).ext`` / ``name (restored 2).ext`` if taken."""
    if not os.path.lexists(original):
        return original
    stem, suffix = original.stem, original.suffix
    n = 1
    while True:
        tag = "restored" if n == 1 else f"restored {n}"
        candidate = original.with_name(f"{stem} ({tag}){suffix}")
        if not os.path.lexists(candidate):
            return candidate
        n += 1


def restore(entry: RecycleEntry) -> Path:
    if not os.path.lexists(entry.data_path):
        raise RecycleError(f"No longer in the Recycle Bin (emptied?): {entry.original}")
    dest = restore_target(entry.original)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(entry.data_path), str(dest))
    try:
        entry.info_path.unlink()
    except OSError:
        pass
    return dest


# --------------------------------------------------------------------------- #
# Capacity (S3: a file too big for the bin would be deleted permanently)
# --------------------------------------------------------------------------- #
class _SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]


def _volume_guid(drive: str) -> str | None:
    buf = ctypes.create_unicode_buffer(64)
    root = f"{drive.rstrip(':').upper()}:\\"
    if not ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(root, buf, len(buf)):
        return None
    v = buf.value  # \\?\Volume{guid}\
    start, end = v.find("{"), v.find("}")
    return v[start : end + 1] if start != -1 and end != -1 else None


def bin_used_bytes(drive: str) -> int:
    info = _SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(info)
    root = f"{drive.rstrip(':').upper()}:\\"
    if ctypes.windll.shell32.SHQueryRecycleBinW(root, ctypes.byref(info)) != 0:
        # Fall back to summing $R files we can see.
        return sum(e.size for e in list_entries(drive))
    return int(info.i64Size)


def capacity(drive: str = "C:") -> BinCapacity:
    guid = _volume_guid(drive)
    max_mb = nuke = None
    if guid:
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                rf"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume\{guid}",
            ) as k:
                max_mb = winreg.QueryValueEx(k, "MaxCapacity")[0]
                nuke = winreg.QueryValueEx(k, "NukeOnDelete")[0]
        except OSError:
            pass
    if max_mb is not None:
        max_bytes, source = int(max_mb) * 1024 * 1024, "registry"
    else:
        # Windows default is roughly 5% of the volume. Be conservative.
        total = shutil.disk_usage(f"{drive.rstrip(':')}:\\").total
        max_bytes, source = int(total * 0.05), "default-estimate"
    return BinCapacity(max_bytes, bin_used_bytes(drive), bool(nuke), source)


# --------------------------------------------------------------------------- #
# Storage Sense (can auto-empty the bin -> Undo would stop working)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class StorageSense:
    enabled: bool
    recycle_days: int  # 0 = never auto-empty

    @property
    def empties_bin(self) -> bool:
        return self.enabled and self.recycle_days > 0


def storage_sense() -> StorageSense:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\StorageSense\Parameters\StoragePolicy",
        ) as k:
            def q(name: str, default: int = 0) -> int:
                try:
                    return int(winreg.QueryValueEx(k, name)[0])
                except OSError:
                    return default

            return StorageSense(enabled=q("01") == 1, recycle_days=q("08"))
    except OSError:
        return StorageSense(enabled=False, recycle_days=0)
