"""Project Guard: find every coding project and report its git health.

* Walks the whole home folder (folders only), stopping at the first repo in
  each branch. Repos are protected by ``safety.py`` no matter what this module
  reports — this module is about *showing* you their state.
* Also records **code folders without git** (S11) so you can see which
  projects have no backup.
* Git is called through its CLI, read-only:
  - ``GIT_OPTIONAL_LOCKS=0`` stops ``git status`` from refreshing the index
    (which would be a write).
  - ``core.fsmonitor=false`` stops a repo's config from launching a helper.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from . import safety
from .config import Context, canonical, is_foreign_sandbox, is_within
from .scanner import SKIP_DIRS

BLOAT_DIRS = {
    "node_modules", ".venv", "venv", "env", "target", "build", "dist", "__pycache__",
    ".next", ".nuxt", ".gradle", ".pio", "bin", "obj", ".pytest_cache", ".mypy_cache",
}

_GITHUB_RE = re.compile(
    r"^(?:https?://(?:[^@/]+@)?github\.com/|git@github\.com:|ssh://git@github\.com/)"
    r"(?P<owner>[^/]+)/(?P<repo>[^/]+?)(?:\.git)?/?$",
    re.I,
)


@dataclass
class Project:
    path: Path
    kind: str  # git | code
    name: str = ""
    remote_url: str | None = None
    github_url: str | None = None
    branch: str | None = None
    last_commit: dict | None = None
    dirty: int | None = None          # number of changed/untracked files
    unpushed: int | None = None       # commits not on any remote/upstream
    has_upstream: bool | None = None
    error: str | None = None
    bloat: dict[str, int] = field(default_factory=dict)

    @property
    def needs_attention(self) -> bool:
        return bool(self.dirty) or bool(self.unpushed) or self.kind == "code" or (
            self.kind == "git" and not self.remote_url
        )


def github_url(remote: str | None) -> str | None:
    if not remote:
        return None
    m = _GITHUB_RE.match(remote.strip())
    return f"https://github.com/{m['owner']}/{m['repo']}" if m else None


# --------------------------------------------------------------------------- #
# Discovery
# --------------------------------------------------------------------------- #
def discover(ctx: Context, extra_roots: list[Path] | None = None) -> list[Project]:
    """Find repos and code folders below home (and any extra roots)."""
    found: dict[str, Project] = {}
    blocked = [canonical(d) for d in safety.system_dirs(ctx)]
    starts = [ctx.home, *(extra_roots or [])]
    for start in starts:
        stack = [Path(start)]
        while stack:
            folder = stack.pop()
            if safety.has_git(folder):
                found.setdefault(os.path.normcase(str(folder)), Project(folder, "git", folder.name))
                continue
            if folder != Path(start) and safety.is_code_folder(folder):
                found.setdefault(os.path.normcase(str(folder)), Project(folder, "code", folder.name))
                continue
            try:
                with os.scandir(folder) as it:
                    for e in it:
                        try:
                            if e.is_symlink() or e.is_junction() or not e.is_dir(follow_symlinks=False):
                                continue
                        except OSError:
                            continue
                        n = e.name
                        if n.startswith(".") or n.lower() in SKIP_DIRS:
                            continue
                        p = Path(e.path)
                        if any(is_within(p, b) for b in blocked) or is_foreign_sandbox(p, ctx.home):
                            continue
                        stack.append(p)
            except OSError:
                continue
    return sorted(found.values(), key=lambda p: str(p.path).lower())


# --------------------------------------------------------------------------- #
# Git inspection
# --------------------------------------------------------------------------- #
def _git(repo: Path, *args: str, timeout: float = 20) -> tuple[int, str, str]:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    try:
        p = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-c", "core.quotepath=off", "-C", str(repo), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def inspect_git(project: Project) -> Project:
    """3–4 git calls per repo (each process start costs ~150 ms on Windows)."""
    repo = project.path

    # 1. One call gives branch, upstream, ahead count and changed files.
    code, status, err = _git(repo, "status", "--porcelain=v2", "--branch", "--untracked-files=normal")
    if code != 0:
        project.error = "git refused: dubious ownership" if "dubious ownership" in err else (err.splitlines() or ["git error"])[0]
        return project
    ahead: int | None = None
    dirty = 0
    for line in status.splitlines():
        if line.startswith("# branch.head "):
            head = line.split(" ", 2)[2]
            project.branch = None if head == "(detached)" else head
        elif line.startswith("# branch.upstream "):
            project.has_upstream = True
        elif line.startswith("# branch.ab "):
            ahead = int(line.split()[2].lstrip("+"))
        elif not line.startswith("#"):
            dirty += 1
    project.dirty = dirty
    project.has_upstream = bool(project.has_upstream)

    # 2. Remotes.
    _, remotes, _ = _git(repo, "remote", "-v")
    urls: dict[str, str] = {}
    for line in remotes.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            urls.setdefault(parts[0], parts[1])
    if urls:
        url = urls.get("origin") or next(iter(urls.values()))
        project.remote_url = url
        project.github_url = github_url(url)

    # 3. Last commit.
    code, log, _ = _git(repo, "log", "-1", "--format=%h%x1f%cI%x1f%s")
    if code == 0 and log:
        h, date, subject = (log.split("\x1f") + ["", "", ""])[:3]
        project.last_commit = {"hash": h, "date": date, "subject": subject}

    # 4. Commits that exist nowhere else.
    if project.last_commit is None:
        project.unpushed = 0
    elif project.has_upstream and ahead is not None:
        project.unpushed = ahead
    else:
        args = ["rev-list", "--count", "HEAD", "--not", "--remotes"] if urls else ["rev-list", "--count", "HEAD"]
        _, n, _ = _git(repo, *args)
        project.unpushed = int(n or 0)
    return project


def dir_size(path: Path) -> int:
    total = 0
    stack = [str(path)]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    try:
                        if e.is_symlink() or e.is_junction():
                            continue
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return total


def measure_bloat(project: Project, max_depth: int = 3) -> Project:
    """Size of regenerable folders (info only — Linis never deletes them)."""
    sizes: dict[str, int] = {}
    stack = [(project.path, 0)]
    while stack:
        folder, depth = stack.pop()
        try:
            with os.scandir(folder) as it:
                for e in it:
                    try:
                        if e.is_symlink() or e.is_junction() or not e.is_dir(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    if e.name == ".git":
                        continue
                    if e.name.lower() in BLOAT_DIRS:
                        sizes[e.name] = sizes.get(e.name, 0) + dir_size(Path(e.path))
                    elif depth < max_depth:
                        stack.append((Path(e.path), depth + 1))
        except OSError:
            continue
    project.bloat = {k: v for k, v in sizes.items() if v > 0}
    return project


# --------------------------------------------------------------------------- #
# Persist
# --------------------------------------------------------------------------- #
def run(ctx: Context, conn: sqlite3.Connection, scan_id: int | None = None, *, bloat: bool = True) -> list[Project]:
    projects = discover(ctx)

    def work(p: Project) -> None:
        if p.kind == "git":
            inspect_git(p)
        if bloat:
            measure_bloat(p)

    # Repos are independent; git calls are I/O-bound, so threads help a lot.
    with ThreadPoolExecutor(max_workers=min(8, (os.cpu_count() or 4))) as pool:
        list(pool.map(work, projects))
    conn.execute("DELETE FROM repos")
    conn.executemany(
        """INSERT INTO repos(path, kind, name, remote_url, github_url, branch, last_commit, dirty,
                             unpushed, has_upstream, error, bloat, last_scan_id)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        [
            (str(p.path), p.kind, p.name, p.remote_url, p.github_url, p.branch,
             json.dumps(p.last_commit) if p.last_commit else None, p.dirty, p.unpushed,
             None if p.has_upstream is None else int(p.has_upstream), p.error,
             json.dumps(p.bloat), scan_id)
            for p in projects
        ],
    )
    conn.commit()
    return projects


def load(conn: sqlite3.Connection) -> list[Project]:
    out = []
    for r in conn.execute("SELECT * FROM repos ORDER BY kind, lower(name)"):
        out.append(Project(
            path=Path(r["path"]), kind=r["kind"], name=r["name"], remote_url=r["remote_url"],
            github_url=r["github_url"], branch=r["branch"],
            last_commit=json.loads(r["last_commit"]) if r["last_commit"] else None,
            dirty=r["dirty"], unpushed=r["unpushed"],
            has_upstream=None if r["has_upstream"] is None else bool(r["has_upstream"]),
            error=r["error"], bloat=json.loads(r["bloat"] or "{}"),
        ))
    return out
