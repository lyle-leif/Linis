"""Build a fake home folder full of fake files for safe testing.

The layout mirrors the real laptop: Desktop/Documents/Pictures live inside
``OneDrive``, Downloads/Videos don't, and git repos are scattered around.
Every file is small fake content — nothing here is real data.

Sandbox repos commit with a throwaway identity (``Sandbox``), never the
user's own git identity.
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import time
import zipfile
from ctypes import wintypes
from pathlib import Path

DAY = 86400.0

FAKE_INSTALLED_APPS = [
    {"name": "Discord", "publisher": "Discord Inc."},
    {"name": "Python 3.14.3 (64-bit)", "publisher": "Python Software Foundation"},
    {"name": "Microsoft Visual Studio Code (User)", "publisher": "Microsoft Corporation"},
    {"name": "Node.js", "publisher": "Node.js Foundation"},
    {"name": "Google Chrome", "publisher": "Google LLC"},
]

INSTALLED_APPS_FILE = ".sandbox_installed_apps.json"


# --------------------------------------------------------------------------- #
# Timestamps (creation time needs the Win32 API; os.utime can't set it)
# --------------------------------------------------------------------------- #
def _filetime(ts: float) -> wintypes.FILETIME:
    v = int((ts + 11644473600) * 10_000_000)
    return wintypes.FILETIME(v & 0xFFFFFFFF, v >> 32)


def set_times(path: Path, *, created: float, modified: float) -> None:
    os.utime(path, (modified, modified))
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    k32.SetFileTime.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    FILE_WRITE_ATTRIBUTES, OPEN_EXISTING, BACKUP_SEMANTICS = 0x100, 3, 0x02000000
    h = k32.CreateFileW(str(path), FILE_WRITE_ATTRIBUTES, 7, None, OPEN_EXISTING, BACKUP_SEMANTICS, None)
    if h in (None, wintypes.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        ft = _filetime(created)
        if not k32.SetFileTime(h, ctypes.byref(ft), None, None):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        k32.CloseHandle(h)


def _write(path: Path, data: bytes | str, *, age_days: float = 60) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        data = data.encode()
    path.write_bytes(data)
    ts = time.time() - age_days * DAY
    set_times(path, created=ts, modified=ts)
    return path


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=Sandbox", "-c", "user.email=sandbox@example.invalid",
         "-c", "init.defaultBranch=main", "-c", "commit.gpgsign=false", *args],
        cwd=cwd, check=True, capture_output=True,
    )


def _repo(path: Path, files: dict[str, str], remote: str | None = None) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q")
    for name, content in files.items():
        _write(path / name, content)
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", "initial commit")
    if remote:
        _git(path, "remote", "add", "origin", remote)
    return path


# --------------------------------------------------------------------------- #
# Builder
# --------------------------------------------------------------------------- #
def build_sandbox(root: str | os.PathLike[str], *, with_repos: bool = True) -> Path:
    """Create the fake home at ``root`` (must be empty or not exist)."""
    home = Path(root).resolve()
    if home.exists() and any(home.iterdir()):
        raise FileExistsError(f"Sandbox folder is not empty: {home}")
    home.mkdir(parents=True, exist_ok=True)
    from linis.core.config import SANDBOX_MARKER

    (home / SANDBOX_MARKER).write_text("Fake home folder for testing Linis. Safe to delete.\n")

    dl = home / "Downloads"
    od = home / "OneDrive"
    desktop, docs, pics = od / "Desktop", od / "Documents", od / "Pictures"
    videos = home / "Videos"

    photo = b"\xff\xd8\xff\xe0FAKEJPEG" + bytes(range(256)) * 40
    pdf = b"%PDF-1.4\n% fake report\n" + b"0" * 5000
    exe = lambda tag: b"MZ" + tag.encode() + b"\x00" * 20000  # noqa: E731

    # --- Downloads ---------------------------------------------------------
    _write(dl / "DiscordSetup.exe", exe("discord"))
    _write(dl / "python-3.14.3-amd64.exe", exe("python"))
    _write(dl / "VSCodeUserSetup-x64-1.95.0.exe", exe("vscode"))
    _write(dl / "ZetaToolSetup.exe", exe("zeta"), age_days=90)           # app not installed
    _write(dl / "big_movie.mp4.crdownload", b"\x00" * 30000)            # partial download
    _write(dl / "fresh.crdownload", b"\x00" * 1000, age_days=2)          # too recent
    _write(dl / "report.pdf", pdf)                                       # dup of Documents copy
    _write(dl / "photo.jpg", photo)                                      # dup x3
    _write(dl / "photo (1).jpg", photo)
    _write(dl / "resume.pdf", b"%PDF-1.4\n% my resume\n" + b"1" * 3000)  # important name
    _write(dl / ".env", "API_KEY=fake-sandbox-value\n")                  # secret
    _write(dl / "id_rsa", "-----BEGIN FAKE KEY-----\n")                  # secret
    _write(dl / "Thumbs.db", b"\x00" * 2048)

    # Fully extracted archive -> redundant.
    proj_files = {"README.md": "# project\n", "src/main.py": "print('hi')\n", "src/util.py": "X = 1\n"}
    with zipfile.ZipFile(dl / "project.zip", "w") as z:
        for name, content in proj_files.items():
            z.writestr(f"project/{name}", content)
    for name, content in proj_files.items():
        _write(dl / "project" / name, content)
    set_times(dl / "project.zip", created=time.time() - 60 * DAY, modified=time.time() - 60 * DAY)

    # Partially extracted archive -> NOT redundant.
    with zipfile.ZipFile(dl / "partial.zip", "w") as z:
        z.writestr("a.txt", "a\n")
        z.writestr("b.txt", "b\n")
    _write(dl / "partial" / "a.txt", "a\n")
    set_times(dl / "partial.zip", created=time.time() - 60 * DAY, modified=time.time() - 60 * DAY)

    # --- OneDrive Desktop / Documents / Pictures ---------------------------
    _write(desktop / "notes.txt", "shopping list\n")
    _write(docs / "report.pdf", pdf)
    _write(docs / "thesis.docx", b"PK\x03\x04 fake docx " + b"t" * 4000)
    _write(pics / "photo.jpg", photo)
    _write(pics / "Screenshots" / "Screenshot 2026-01-01 101010.png", b"\x89PNG fake" + b"s" * 3000)

    # Code folder WITHOUT git (S11).
    _write(desktop / "py-notes" / "pyproject.toml", "[project]\nname='py-notes'\n")
    _write(desktop / "py-notes" / "main.py", "print('notes')\n")
    _write(desktop / "py-notes" / "cache.tmp", b"\x00" * 500)

    # --- Videos --------------------------------------------------------------
    _write(videos / "old_lecture.mp4", b"\x00\x00\x00\x18ftypmp42" + b"v" * 8000, age_days=400)

    # --- Places Linis must never look ----------------------------------------
    _write(home / "AppData" / "Local" / "Temp" / "cache.tmp", b"\x00" * 100)
    _write(home / ".ssh" / "id_rsa", "-----BEGIN FAKE KEY-----\n")

    # --- Fake installed-apps list (sandbox replacement for the registry) ----
    (home / INSTALLED_APPS_FILE).write_text(json.dumps(FAKE_INSTALLED_APPS, indent=2))

    if with_repos:
        _build_repos(home, desktop)
    return home


def _build_repos(home: Path, desktop: Path) -> None:
    # Clean repo with a GitHub remote, some junk and some bloat inside.
    hello = _repo(desktop / "hello-repo", {"main.py": "print('hello')\n", ".gitignore": "node_modules/\n"},
                  remote="https://github.com/example/hello-repo.git")
    _write(hello / "junk.tmp", b"\x00" * 100)  # ignored? no — untracked, makes it dirty
    (hello / "junk.tmp").unlink()               # keep hello-repo clean
    _write(hello / "node_modules" / "pkg" / "index.js", "module.exports = 1;\n" * 200)

    # Worktree of hello-repo: has a .git FILE, not a folder.
    _git(hello, "worktree", "add", "-q", str(desktop / "hello-repo-wt"), "-b", "feature")

    # Dirty repo (uncommitted change).
    dirty = _repo(desktop / "dirty-repo", {"app.py": "v = 1\n"}, remote="git@github.com:example/dirty-repo.git")
    # A real edit: different size and a recent timestamp. (Same size + same mtime
    # would let git's stat cache think nothing changed — the "racy git" case.)
    _write(dirty / "app.py", "v = 2  # edited\n", age_days=1)

    # Repo with an unpushed commit (local bare remote stands in for GitHub).
    bare = home / "remotes" / "unpushed.git"
    bare.mkdir(parents=True)
    _git(bare, "init", "-q", "--bare")
    unpushed = _repo(desktop / "unpushed-repo", {"a.txt": "a\n"}, remote=str(bare))
    _git(unpushed, "push", "-q", "-u", "origin", "main")
    _write(unpushed / "b.txt", "b\n")
    _git(unpushed, "add", "-A")
    _git(unpushed, "commit", "-q", "-m", "local only")

    # Repo with no remote at all, at home top level like ~/Projects.
    _repo(home / "Projects" / "cosmic", {"game.py": "pass\n"})
