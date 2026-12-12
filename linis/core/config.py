"""Where things are: home folder, scan roots, Linis' own data folder.

Two modes:

* **Real mode** — paths come from Windows "known folders" (this matters on this
  laptop because Desktop/Documents/Pictures are redirected into OneDrive).
* **Sandbox mode** — ``--sandbox DIR`` or ``LINIS_SANDBOX=DIR``. A fake home
  folder built by ``scripts/make_sandbox.py``. Every path, including Linis' own
  database, lives inside it, so development never touches real files.
"""

from __future__ import annotations

import ctypes
import os
import uuid
from dataclasses import dataclass, field
from pathlib import Path

APP_DIR_NAME = ".linis"
SANDBOX_ENV = "LINIS_SANDBOX"
SANDBOX_MARKER = ".linis-sandbox"  # file at the top of every sandbox


def is_foreign_sandbox(folder: str | os.PathLike[str], home: Path) -> bool:
    """A sandbox folder that is not the one we're running in — skip it entirely."""
    folder = Path(folder)
    return os.path.normcase(str(folder)) != os.path.normcase(str(home)) and (folder / SANDBOX_MARKER).is_file()

# Windows Known Folder IDs (KNOWNFOLDERID).
_KNOWN_FOLDERS = {
    "Downloads": "{374DE290-123F-4565-9164-B4D7E9A1D7F5}",
    "Desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "Documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "Pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    "Videos": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}",
}

# Defaults for user-editable rules (stored in the settings table, see db.py).
DEFAULT_SETTINGS: dict[str, object] = {
    "roots": None,  # None = use the default known folders
    "installer_age_days": 30,
    "recent_days": 14,
    "large_file_mb": 500,
    "large_file_age_days": 180,
    "big_batch_bytes": 5 * 1024**3,
    "big_batch_files": 200,
    "ollama_model": "auto",  # "auto" = best installed (llm.PREFERRED_MODELS)
    "ollama_url": "http://localhost:11434",
    "vision_model": "auto",  # screenshots: "auto" = qwen2.5vl:3b etc. if installed, "off" = text only
    "agent_max_steps": 6,  # tool-call rounds per question for the chat assistant
    # Old temporary files (temp_clean, PRD S24)
    "temp_older_days": 7,          # 1, 3, 7, 30, or 0 = everything not in use
    "temp_destination": "permanent",   # or "recycle"
    "temp_never": [],              # folders never touched
    "temp_always": [],             # folders cleaned at any age (still never while in use)
    "temp_windows": False,         # also C:\\Windows\\Temp (admin prompt)
    "temp_auto": "off",            # "weekly" = Task Scheduler runs Linis --auto-clean
}


def canonical(path: str | os.PathLike[str]) -> Path:
    """Absolute, normalised path with long names (no ``LYLEDA~1`` 8.3 forms).

    ``realpath`` also resolves symlinks/junctions. That's fine for *roots*;
    safety checks look at the un-resolved path separately.
    """
    return Path(os.path.realpath(os.path.abspath(path)))


def _known_folder(guid_str: str) -> Path | None:
    """Ask Windows for a known folder path (handles OneDrive redirection)."""

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_ulong),
            ("Data2", ctypes.c_ushort),
            ("Data3", ctypes.c_ushort),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    try:
        guid = GUID.from_buffer_copy(uuid.UUID(guid_str).bytes_le)
        out = ctypes.c_wchar_p()
        shell32 = ctypes.windll.shell32
        if shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out)) != 0:
            return None
        try:
            return Path(out.value) if out.value else None
        finally:
            ctypes.windll.ole32.CoTaskMemFree(out)
    except (AttributeError, OSError):
        return None


@dataclass(frozen=True)
class Context:
    """Everything a Linis operation needs to know about *where* it runs."""

    home: Path
    sandbox: bool
    folders: dict[str, Path]  # Downloads, Desktop, Documents, Pictures, Videos, Screenshots
    onedrive_root: Path | None
    system_drive: str  # e.g. "C:"
    data_dir: Path = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "data_dir", self.home / APP_DIR_NAME)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "linis.db"

    @property
    def audit_path(self) -> Path:
        return self.data_dir / "audit.log"

    @property
    def appdata(self) -> Path:
        return self.home / "AppData"

    def default_roots(self) -> list[Path]:
        names = ["Downloads", "Desktop", "Documents", "Pictures", "Screenshots", "Videos"]
        return dedupe_roots([self.folders[n] for n in names if n in self.folders])


def dedupe_roots(roots: list[Path]) -> list[Path]:
    """Drop missing roots and roots nested inside another root (Pictures\\Screenshots)."""
    out: list[Path] = []
    for r in sorted({canonical(r) for r in roots}, key=lambda p: len(p.parts)):
        if not r.is_dir():
            continue
        if any(is_within(r, o) for o in out):
            continue
        out.append(r)
    return out


def is_within(path: Path, parent: Path) -> bool:
    """Case-insensitive 'path is parent or inside parent' (Windows semantics)."""
    p = os.path.normcase(str(path))
    q = os.path.normcase(str(parent)).rstrip("\\/")
    return p == q or p.startswith(q + os.sep)


def make_context(sandbox: str | os.PathLike[str] | None = None) -> Context:
    sandbox = sandbox or os.environ.get(SANDBOX_ENV) or None
    if sandbox:
        home = canonical(sandbox)
        if not home.is_dir():
            raise FileNotFoundError(f"Sandbox folder does not exist: {home}")
        onedrive = home / "OneDrive"
        folders: dict[str, Path] = {}
        for name in ("Desktop", "Documents", "Pictures"):
            redirected = onedrive / name
            folders[name] = redirected if redirected.is_dir() else home / name
        folders["Downloads"] = home / "Downloads"
        folders["Videos"] = home / "Videos"
        folders["Screenshots"] = folders["Pictures"] / "Screenshots"
        return Context(
            home=home,
            sandbox=True,
            folders={k: canonical(v) for k, v in folders.items()},
            onedrive_root=canonical(onedrive) if onedrive.is_dir() else None,
            system_drive=home.drive.upper(),
        )

    home = canonical(Path.home())
    folders = {}
    for name, guid in _KNOWN_FOLDERS.items():
        folders[name] = _known_folder(guid) or home / name
    folders["Screenshots"] = folders["Pictures"] / "Screenshots"
    od = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer")
    return Context(
        home=home,
        sandbox=False,
        folders={k: canonical(v) for k, v in folders.items()},
        onedrive_root=canonical(od) if od and Path(od).is_dir() else None,
        system_drive=os.environ.get("SystemDrive", "C:").upper(),
    )
