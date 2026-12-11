"""THE guard. Every operation that changes a file must pass through here.

Two levels of "no":

* **Hard blocks** (``SafetyVerdict.blocked``) — can never be marked, moved or
  deleted, no matter what the user types: protected repos, system folders,
  dotfolders, secrets, junctions, cloud-only files, other drives, folders...
* **Soft warnings** (``SafetyVerdict.warnings``) — never *auto-suggested*,
  but a human may still mark them by hand after seeing the warning: code
  folders without git, important-looking names, Documents, recent files.

Design notes for learning:

1. Checks run on the *un-resolved* path first (so a junction/symlink is seen
   as what it is), then on the *resolved* path (so a link pointing into a repo
   is still caught). Belt and braces.
2. Callers re-check at execution time — a file marked yesterday may be inside
   a new repo today. Never trust an earlier decision.
"""

from __future__ import annotations

import fnmatch
import os
import re
import stat
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import classifier
from .config import Context, canonical, is_within

# --------------------------------------------------------------------------- #
# Rule tables
# --------------------------------------------------------------------------- #
CODE_MARKERS = {
    "package.json", "pyproject.toml", "requirements.txt", "setup.py", "platformio.ini",
    "cargo.toml", "go.mod", "pom.xml", "build.gradle", "build.gradle.kts",
    "cmakelists.txt", "makefile", "composer.json", "gemfile", "pubspec.yaml",
}
CODE_MARKER_GLOBS = ("*.sln", "*.csproj", "*.vcxproj", "*.fsproj")

SECRET_GLOBS = (
    ".env", ".env.*", "*.env", "*.pem", "*.key", "*.pfx", "*.p12", "*.kdbx", "*.kdb",
    "id_rsa", "id_rsa.*", "id_dsa", "id_dsa.*", "id_ecdsa", "id_ecdsa.*",
    "id_ed25519", "id_ed25519.*", "*.ovpn", "wallet.dat", "*.keystore", "*.jks",
    "credentials.json", "*.gpg", "*.asc", "*.ppk",
)

IMPORTANT_WORDS = (
    "resume", "cv", "thesis", "certificate", "cert", "transcript", "passport", "diploma",
    "receipt", "contract", "birth", "license", "licence", "id card", "nbi", "tor", "psa",
)
_IMPORTANT_RE = re.compile(
    r"(?<![a-z])(" + "|".join(re.escape(w) for w in IMPORTANT_WORDS) + r")(?![a-z])", re.I
)

# Reparse tags that make a path point somewhere else.
_LINK_TAGS = {
    0xA000000C,  # IO_REPARSE_TAG_SYMLINK
    0xA0000003,  # IO_REPARSE_TAG_MOUNT_POINT (junction)
    0x8000001B,  # IO_REPARSE_TAG_APPEXECLINK
}

# OneDrive "Files On-Demand" placeholders that are not downloaded.
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
CLOUD_ONLY_MASK = FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS


class ProtectedPathError(PermissionError):
    """Raised when something tries to change a protected path."""

    def __init__(self, path: str | os.PathLike[str], reasons: list[str]):
        self.path = str(path)
        self.reasons = reasons
        super().__init__(f"Protected: {self.path} — " + "; ".join(reasons))


@dataclass
class SafetyVerdict:
    path: Path
    blocked: list[str] = field(default_factory=list)   # hard reasons
    warnings: list[str] = field(default_factory=list)  # soft reasons (human text)
    soft: set[str] = field(default_factory=set)        # codes: recent code important documents onedrive
    repo: Path | None = None
    code_folder: Path | None = None

    # Soft codes that stop a file from being *auto-suggested* (OneDrive does not).
    NO_SUGGEST = frozenset({"recent", "code", "important", "documents"})

    @property
    def suggestable(self) -> bool:
        return self.ok and not (self.soft & self.NO_SUGGEST)

    @property
    def ok(self) -> bool:
        return not self.blocked


# --------------------------------------------------------------------------- #
# Individual checks (public so the scanner/classifier can reuse them)
# --------------------------------------------------------------------------- #
def system_dirs(ctx: Context) -> list[Path]:
    drive = ctx.system_drive + "\\"
    env = os.environ
    dirs = [
        Path(env.get("SystemRoot", drive + "Windows")),
        Path(env.get("ProgramFiles", drive + "Program Files")),
        Path(env.get("ProgramFiles(x86)", drive + "Program Files (x86)")),
        Path(env.get("ProgramData", drive + "ProgramData")),
        Path(drive + "$Recycle.Bin"),
        Path(drive + "System Volume Information"),
        Path(drive + "Recovery"),
        Path(drive + "PerfLogs"),
        ctx.appdata,
    ]
    if not ctx.sandbox:
        dirs.append(canonical(Path.home()) / "AppData")
    return dirs


def is_secret_name(name: str) -> bool:
    n = name.lower()
    return any(fnmatch.fnmatch(n, g) for g in SECRET_GLOBS)


def is_important_name(name: str) -> bool:
    stem = os.path.splitext(name)[0].replace("_", " ").replace("-", " ").replace(".", " ")
    return bool(_IMPORTANT_RE.search(stem))


def has_git(folder: Path) -> bool:
    """A repo has a ``.git`` folder — or a ``.git`` *file* (worktrees, submodules)."""
    try:
        return os.path.lexists(folder / ".git")
    except OSError:
        return False


def is_code_folder(folder: Path) -> bool:
    try:
        with os.scandir(folder) as it:
            for e in it:
                if not e.is_file(follow_symlinks=False):
                    continue
                n = e.name.lower()
                if n in CODE_MARKERS or any(fnmatch.fnmatch(n, g) for g in CODE_MARKER_GLOBS):
                    return True
    except OSError:
        return False
    return False


def find_repo(path: Path) -> Path | None:
    """Nearest ancestor (or the path itself) that is a git repo. Walks to the drive root."""
    p = path
    while True:
        if has_git(p):
            return p
        if p.parent == p:
            return None
        p = p.parent


def find_code_folder(path: Path, stop: Path | None) -> Path | None:
    """Nearest ancestor code folder, not walking above ``stop`` (the scan root)."""
    p = path if path.is_dir() else path.parent
    while True:
        if is_code_folder(p):
            return p
        if p.parent == p or (stop is not None and os.path.normcase(str(p)) == os.path.normcase(str(stop))):
            return None
        p = p.parent


def contains_repo(folder: Path, limit: int = 200_000) -> bool:
    """Does a directory contain a repo anywhere below it? (Bounded walk.)"""
    seen = 0
    for dirpath, dirnames, _ in os.walk(folder):
        seen += 1
        if seen > limit:
            return True  # too big to be sure -> assume yes (fail safe)
        if ".git" in dirnames or os.path.lexists(os.path.join(dirpath, ".git")):
            return True
    return False


def is_link(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    return getattr(st, "st_reparse_tag", 0) in _LINK_TAGS


def is_locked(path: Path) -> bool:
    """Is another program holding the file open without sharing delete access?

    Opens with *zero* access rights (attributes only) and full sharing except
    delete... then asks for DELETE sharing. If that fails with a sharing
    violation, someone has it open. Nothing is read or written.
    """
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    DELETE, SHARE_ALL, OPEN_EXISTING = 0x00010000, 0x7, 3
    h = k32.CreateFileW(str(path), DELETE, SHARE_ALL, None, OPEN_EXISTING, 0x02000000, None)
    if h in (None, wintypes.HANDLE(-1).value):
        return ctypes.get_last_error() == 32  # ERROR_SHARING_VIOLATION
    k32.CloseHandle(h)
    return False


def is_cloud_only(attrs: int) -> bool:
    return bool(attrs & CLOUD_ONLY_MASK)


def is_recent(st: os.stat_result, days: int, now: float | None = None) -> bool:
    now = now or time.time()
    created = getattr(st, "st_birthtime", st.st_ctime)
    return now - max(st.st_mtime, created) < days * 86400


def scan_roots(ctx: Context, conn=None) -> list[Path]:
    roots = None
    if conn is not None:
        from .db import get_setting

        roots = get_setting(conn, "roots")
    if roots:
        from .config import dedupe_roots

        return dedupe_roots([Path(r) for r in roots])
    return ctx.default_roots()


# --------------------------------------------------------------------------- #
# The verdict
# --------------------------------------------------------------------------- #
def check_path(
    path: str | os.PathLike[str],
    ctx: Context,
    *,
    roots: list[Path] | None = None,
    recent_days: int = 14,
    for_delete: bool = True,
) -> SafetyVerdict:
    """Decide whether ``path`` may be marked / moved / deleted.

    ``for_delete=True`` (the default) also requires the path to be an existing
    regular file — Phase 1 never deletes folders.
    """
    raw = Path(os.path.normpath(os.path.abspath(path)))  # kills ".." but keeps links
    v = SafetyVerdict(path=raw)
    roots = roots if roots is not None else ctx.default_roots()

    # 1. Links anywhere on the way down (checked before resolving them).
    p = raw
    while p.parent != p:
        if is_link(p):
            v.blocked.append(f"goes through a link/junction: {p}")
            break
        p = p.parent

    real = canonical(raw)
    v.path = real

    # 2. Same drive only (each drive has its own Recycle Bin).
    if real.drive.upper() != ctx.system_drive.upper():
        v.blocked.append(f"not on the system drive {ctx.system_drive}")

    # 3. System folders.
    for d in system_dirs(ctx):
        if is_within(real, canonical(d)):
            v.blocked.append(f"inside a system folder: {d}")
            break

    # 4. Must be inside a scan root.
    root = next((r for r in roots if is_within(real, r)), None)
    if root is None:
        v.blocked.append("outside the folders Linis is allowed to clean")
    else:
        # 5. Dotfolders / dotfiles below the root (.git, .ssh, .config, .venv...).
        rel = real.relative_to(root) if real != root else Path()
        parents = rel.parts[:-1] if for_delete else rel.parts
        if any(part.startswith(".") for part in parents):
            v.blocked.append("inside a hidden dotfolder")
        if any(part.lower() == ".git" for part in rel.parts):
            v.blocked.append("inside .git")

    # 6. Protected repos: inside one (walk up to the drive root, both paths).
    repo = find_repo(real if real.is_dir() else real.parent) or find_repo(raw if raw.is_dir() else raw.parent)
    if repo is not None:
        v.repo = repo
        v.blocked.append(f"inside protected project: {repo}")

    # 7. Secrets.
    if is_secret_name(real.name):
        v.blocked.append("looks like a secret (keys, .env, password DB)")

    # 7b. Programming files: source, configs, and developer-tool setup files (never removable).
    reason = classifier.programming_reason(real.name, real)
    if reason is not None and not (real.is_dir() if real.exists() else False):
        v.blocked.append(f"{reason} — Linis protects everything related to programming")

    # 8. Existence / type / cloud state.
    try:
        st = os.stat(real)
    except FileNotFoundError:
        v.blocked.append("file no longer exists")
        st = None
    except OSError as e:
        v.blocked.append(f"cannot read file info: {e.strerror}")
        st = None

    if st is not None:
        if stat.S_ISDIR(st.st_mode):
            if for_delete:
                v.blocked.append("is a folder (Linis only removes files)")
            # Only walk the tree when nothing else already blocks it (it can be slow).
            if not v.blocked and contains_repo(real):
                v.blocked.append("folder contains a protected project")
        elif not stat.S_ISREG(st.st_mode):
            v.blocked.append("not a regular file")
        attrs = getattr(st, "st_file_attributes", 0)
        if is_cloud_only(attrs):
            v.blocked.append("OneDrive cloud-only file (Undo could not restore it)")

        # ---- soft warnings ------------------------------------------------
        if is_recent(st, recent_days):
            v.soft.add("recent")
            v.warnings.append(f"created or modified in the last {recent_days} days")
        # Never touch a cloud-only placeholder: opening one can trigger a download.
        if not stat.S_ISDIR(st.st_mode) and not is_cloud_only(attrs) and is_locked(real):
            v.soft.add("recent")
            v.warnings.append("currently open in another program")

    code = find_code_folder(real, root) if root is not None and v.repo is None else None
    if code is not None:
        v.code_folder = code
        v.soft.add("code")
        v.warnings.append(f"inside a code folder without git: {code.name}")
    if is_important_name(real.name):
        v.soft.add("important")
        v.warnings.append("name looks important (resume, thesis, receipt...)")
    docs = ctx.folders.get("Documents")
    if docs is not None and is_within(real, docs):
        v.soft.add("documents")
        v.warnings.append("in Documents")
    if ctx.onedrive_root is not None and is_within(real, ctx.onedrive_root):
        v.soft.add("onedrive")
        v.warnings.append("synced to OneDrive — deleting also removes the cloud copy")

    return v


def assert_deletable(path: str | os.PathLike[str], ctx: Context, **kw) -> SafetyVerdict:
    """Raise ``ProtectedPathError`` unless the path passes every hard check."""
    v = check_path(path, ctx, **kw)
    if v.blocked:
        raise ProtectedPathError(v.path, v.blocked)
    return v


def assert_safe_destination(folder: str | os.PathLike[str], ctx: Context) -> Path:
    """Where ``linis move`` may put a file: an existing folder, not protected."""
    raw = Path(os.path.normpath(os.path.abspath(folder)))
    real = canonical(raw)
    reasons: list[str] = []
    if not real.is_dir():
        reasons.append("destination folder does not exist")
    if find_repo(real) is not None:
        reasons.append("destination is inside a protected project")
    for d in system_dirs(ctx):
        if is_within(real, canonical(d)):
            reasons.append(f"destination is a system folder: {d}")
            break
    if any(part.startswith(".") for part in real.relative_to(real.anchor).parts):
        reasons.append("destination is inside a hidden dotfolder")
    p = raw
    while p.parent != p:
        if is_link(p):
            reasons.append("destination goes through a link/junction")
            break
        p = p.parent
    if real.drive.upper() != ctx.system_drive.upper():
        reasons.append(f"destination is not on {ctx.system_drive}")
    if reasons:
        raise ProtectedPathError(real, reasons)
    return real
