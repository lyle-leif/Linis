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
import stat
import struct
import subprocess
import time
import winreg
from ctypes import wintypes
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path



def send2trash(path: str) -> None:
    """Loaded on first use: it costs about 0.2 s to import, and most commands never delete."""
    from send2trash import send2trash as real

    real(path)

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


def find_entry(original: str | os.PathLike[str], since: float = 0.0, drive: str | None = None,
               until: float | None = None) -> RecycleEntry | None:
    """Newest bin entry for ``original`` deleted at or after ``since`` (and, if given,
    at or before ``until``) that is still present."""
    original = _long(original)
    drive = drive or original.drive
    key = os.path.normcase(str(original))
    matches = [
        e for e in list_entries(drive)
        if os.path.normcase(str(_long(e.original))) == key
        and e.deleted_at >= since - 2  # FILETIME vs time.time() rounding slack
        and (until is None or e.deleted_at <= until + 2)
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


def eviction_bytes(drive: str, size: int) -> int:
    """How many bytes of *older* bin items Windows will push out (delete for good)
    to make room for an item of ``size`` bytes.

    0 if it fits in the free space — and also 0 if it can't go to the bin at all
    (bin turned off, or bigger than the whole bin): that case is "too big", not eviction.
    """
    cap = capacity(drive)
    if cap.nuke_on_delete or size > cap.max_bytes:
        return 0
    return max(0, size - cap.free_bytes)


# --------------------------------------------------------------------------- #
# Permanent deletion (only ever of things Linis itself put in / chose)
# --------------------------------------------------------------------------- #
FILE_ATTRIBUTE_READONLY = 0x1
FILE_ATTRIBUTE_DIRECTORY = 0x10
FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def is_reparse_point(path: str | os.PathLike[str]) -> bool:
    """Symlink, junction, mount point, cloud placeholder... anything that isn't a plain
    file or folder. Never follows it."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT) or stat.S_ISLNK(st.st_mode)


def entry_is_reparse(entry: os.DirEntry) -> bool:
    """Like is_reparse_point, but from what the folder listing already returned (no extra
    disk call on Windows). Unreadable counts as a link, so it is never followed."""
    try:
        if entry.is_symlink():
            return True
        return bool(getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
                    & FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return True


def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except PermissionError:
        st = os.lstat(path)
        if getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_READONLY:
            os.chmod(path, stat.S_IWRITE)  # read-only file: clear the flag, then delete
            os.unlink(path)
        else:
            raise


def remove_tree(path: str | os.PathLike[str]) -> None:
    """Delete a file or folder *permanently*, never following links.

    A link/junction found anywhere (including ``path`` itself) is removed as a link:
    whatever it points to is never touched.
    """
    path = os.fspath(path)
    st = os.lstat(path)
    attrs = getattr(st, "st_file_attributes", 0)
    is_dir = bool(attrs & FILE_ATTRIBUTE_DIRECTORY) or stat.S_ISDIR(st.st_mode)
    if attrs & FILE_ATTRIBUTE_REPARSE_POINT or stat.S_ISLNK(st.st_mode):
        (os.rmdir if is_dir else _unlink)(path)  # removes the link itself only
        return
    if not is_dir:
        _unlink(path)
        return
    with os.scandir(path) as it:
        children = [e.path for e in it]
    for child in children:
        remove_tree(child)
    os.rmdir(path)


def _owned_by_bin(entry: RecycleEntry) -> bool:
    """Is this entry really a $I/$R pair inside the user's Recycle Bin folder?"""
    info, data = Path(entry.info_path), Path(entry.data_path)
    if not (info.name.startswith("$I") and data.name == "$R" + info.name[2:]):
        return False
    if os.path.normcase(str(info.parent)) != os.path.normcase(str(data.parent)):
        return False
    try:
        home_bin = bin_dir(info.drive)
    except (OSError, subprocess.SubprocessError, IndexError):
        return False
    return os.path.normcase(str(info.parent)) == os.path.normcase(str(home_bin))


def purge(entries: list[RecycleEntry]) -> list[tuple[RecycleEntry, bool, str | None]]:
    """Permanently delete exactly these bin entries ($R file/folder, then its $I).

    Nothing else is ever touched — this is NOT "Empty Recycle Bin". Returns
    ``(entry, ok, reason)`` per entry; ``reason`` explains a skip or error.
    """
    out: list[tuple[RecycleEntry, bool, str | None]] = []
    for e in entries:
        if not _owned_by_bin(e):
            out.append((e, False, "not an item of your Recycle Bin — refused"))
            continue
        has_data, has_info = os.path.lexists(e.data_path), os.path.lexists(e.info_path)
        if not has_data and not has_info:
            out.append((e, False, "already gone from the Recycle Bin"))
            continue
        try:
            if has_data:
                remove_tree(e.data_path)
            if os.path.lexists(e.info_path):
                _unlink(str(e.info_path))
        except OSError as err:
            out.append((e, False, f"could not delete: {err.strerror or err}"))
            continue
        out.append((e, True, None))
    try:
        ctypes.windll.shell32.SHUpdateRecycleBinIcon()
    except (AttributeError, OSError):
        pass
    return out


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
