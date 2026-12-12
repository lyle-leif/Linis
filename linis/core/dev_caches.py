"""Developer caches: find them (read-only) and clear them with each tool's own command (PRD S25).

Rules that never change:
* Only fixed argv lists run: never a shell, never a command built from a string.
  ``creationflags=CREATE_NO_WINDOW``; 10 s for a find call, 10 min for a clear.
* Unknown tools, unknown options, and model names that aren't in the tool's
  current list (exact names from ``ollama list`` / folder names in the Hugging Face
  hub) raise ``ValueError`` before anything runs.
* The one thing Linis deletes itself: selected ``models--*`` folders directly inside
  the Hugging Face ``hub`` folder (never ``hub`` itself, never a link/junction). They
  go to the Recycle Bin when they fit; otherwise only after ``confirm_permanent``.

| tool        | find                                   | clear                                       |
|-------------|----------------------------------------|---------------------------------------------|
| npm         | ``npm config get cache``               | ``npm cache clean --force``                 |
| pnpm        | ``pnpm store path``                    | ``pnpm store prune``                        |
| yarn        | ``yarn cache dir``                     | ``yarn cache clean``                        |
| pip         | ``py -m pip cache dir`` (+ ``pip``)    | ``py -m pip cache purge`` (+ ``pip cache purge`` if its folder differs) |
| nuget       | ``dotnet nuget locals all --list``     | ``dotnet nuget locals all --clear``         |
| gradle      | size of ``~/.gradle/caches``           | hint only                                   |
| docker      | ``docker system df``                   | ``docker system prune -f`` (``-a --volumes`` only with option ``all``) |
| ollama      | ``ollama list``                        | ``ollama rm <name>`` per selected model     |
| huggingface | ``models--*`` folders in the hub       | Recycle Bin / permanent after a confirm     |

Sandbox (``ctx.sandbox``): the default runner NEVER executes a program. It answers from
an optional ``<sandbox home>/.sandbox_dev_caches.json``; the default ``which`` returns a
fake path only for the tools listed there. Format (every key optional; folder paths are
relative to the sandbox home, and a path outside the sandbox is ignored)::

    {
      "npm":    {"cache": "AppData/Local/npm-cache"},
      "pnpm":   {"cache": "AppData/Local/pnpm/store"},
      "yarn":   {"cache": "AppData/Local/Yarn/Cache"},
      "py":     {"cache": "AppData/Local/pip/cache", "version": "3.14.0"},
      "pip":    {"cache": "AppData/Local/pip-other", "version": "3.12.1"},
      "dotnet": {"locals": {"global-packages": ".nuget/packages", "http-cache": "AppData/Local/NuGet/v3-cache"},
                 "fail_clear": false},
      "docker": {"running": true, "images": 4500000000, "containers": 10000000,
                 "volumes": 500000000, "build_cache": 200000000},
      "ollama": {"models": [{"name": "llama3.1:8b", "size": 4900000000, "modified": "3 weeks ago"}]}
    }

What the fake tools do when "cleared": npm/pnpm/yarn/pip/nuget empty their (sandbox) cache
folders (``dotnet`` with ``"fail_clear": true`` exits 1 and leaves them); ``ollama rm`` drops
the model from the JSON; ``docker system prune`` zeroes containers and build cache (and
images and volumes with ``-a --volumes``). Gradle (``~/.gradle/caches``) and Hugging Face
(``~/.cache/huggingface/hub``) are real folders inside the sandbox home; environment
variables are ignored in the sandbox.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from . import audit, cleanup, recyclebin
from .config import Context, canonical, is_within
from .summarize import size_text

Runner = Callable[[list[str], float], tuple[int, str]]   # (argv, timeout_seconds) -> (exit code, stdout+stderr)

TOOLS: tuple[str, ...] = ("npm", "pnpm", "yarn", "pip", "nuget", "gradle", "docker", "ollama", "huggingface")
FIND_TIMEOUT = 10.0
CLEAR_TIMEOUT = 600.0
OUTPUT_TAIL = 1500
SANDBOX_FILE = ".sandbox_dev_caches.json"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

OPTIONS: dict[str, dict[str, str]] = {
    "docker": {"all": "Also remove unused images and volumes (-a --volumes)"},
}
ITEM_TOOLS = ("ollama", "huggingface")
PY_VERSION_CODE = "import sys;print(sys.version.split()[0])"

DOCKER_HINT = ("Docker Desktop keeps its data in a WSL disk file (docker_data.vhdx) that doesn't shrink by itself "
               "after a prune. To get the space back on C:, use Docker Desktop → Troubleshoot → Clean / Purge data, "
               "or compact the vhdx (wsl --shutdown, then Optimize-VHD or diskpart compact vdisk).")
NUGET_HINT = "Close running builds and IDEs (Visual Studio, Rider, dotnet watch) first: files in use can't be cleared."
GRADLE_HINT = ("Linis doesn't clear Gradle itself. Stop the daemons (gradle --stop), then delete old version folders "
               "inside ~/.gradle/caches yourself; Gradle downloads what it needs again.")


@dataclass
class CacheItem:
    name: str          # exact Ollama model name from `ollama list`, or a Hugging Face folder name "models--org--name"
    size: int
    detail: str = ""   # e.g. "4.9 GB · 3 weeks ago"


@dataclass
class Cache:
    tool: str          # one of TOOLS
    label: str         # "npm cache", "pip cache (Python 3.14)", ...
    available: bool    # tool found on this laptop
    path: str | None   # cache folder if known
    size: int          # bytes (0 if unknown)
    command: list[str] | None   # the exact argv Clear runs; None = hint only (gradle) or per-item (ollama/HF)
    hint: str = ""
    note: str = ""
    items: list[CacheItem] | None = None
    options: dict[str, str] = field(default_factory=dict)
    exe: str | None = field(default=None, repr=False)   # the tool's program (ollama rm / docker -a use it)


@dataclass
class ClearResult:
    tool: str
    ok: bool
    bytes_freed: int
    output: str        # tail (last ~1500 chars) of the tools' output
    message: str       # plain words: "Cleared the npm cache: freed 5.0 GB."
    partial: bool = False


# ------------------------------------------------------------------ runners
def _real_run(argv: list[str], timeout: float) -> tuple[int, str]:
    """Run one fixed argv list (no shell, no window). Never raises."""
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
        return 2, "refused: not a fixed argument list"
    try:
        p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, shell=False, creationflags=_NO_WINDOW, stdin=subprocess.DEVNULL)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {int(timeout)} s"
    except (OSError, subprocess.SubprocessError) as e:
        return 127, str(e)


def _sandbox_file(ctx: Context) -> Path:
    return ctx.home / SANDBOX_FILE


def _sandbox_data(ctx: Context) -> dict:
    try:
        d = json.loads(_sandbox_file(ctx).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _sandbox_path(ctx: Context, rel) -> Path | None:
    if not isinstance(rel, str) or not rel:
        return None
    p = Path(rel)
    p = p if p.is_absolute() else ctx.home / p
    p = Path(os.path.abspath(p))
    return p if is_within(p, ctx.home) and p != ctx.home else None


def _empty_folder(ctx: Context, folder: Path | None) -> None:
    """Sandbox only: what a fake 'cache clean' does — empty a folder inside the sandbox home."""
    if folder is None or not ctx.sandbox or not is_within(folder, ctx.home) or not folder.is_dir():
        return
    if recyclebin.is_reparse_point(folder):
        return
    for e in list(os.scandir(folder)):
        if recyclebin.entry_is_reparse(e):
            continue
        if e.is_dir(follow_symlinks=False):
            shutil.rmtree(e.path, ignore_errors=True)
        else:
            try:
                os.chmod(e.path, stat.S_IWRITE)
                os.unlink(e.path)
            except OSError:
                pass


def _fake_runner(ctx: Context) -> Runner:
    """The sandbox 'tools': answers from the sandbox JSON. Never starts a program."""

    def run(argv: list[str], timeout: float) -> tuple[int, str]:
        data = _sandbox_data(ctx)
        tool = Path(argv[0]).stem.lower() if argv else ""
        spec = data.get(tool)
        if not isinstance(spec, dict):
            return 127, f"(sandbox) {tool or '?'} is not installed"
        args = argv[1:]

        def save() -> None:
            _sandbox_file(ctx).write_text(json.dumps(data, indent=1), encoding="utf-8")

        if tool in ("npm", "pnpm", "yarn") or (tool == "py" and args[:2] == ["-m", "pip"]) or tool == "pip":
            cache = _sandbox_path(ctx, spec.get("cache"))
            if args in (["config", "get", "cache"], ["store", "path"], ["cache", "dir"], ["-m", "pip", "cache", "dir"]):
                return (0, str(cache) + "\n") if cache else (1, "no cache folder")
            if args == ["--version"] and tool == "pip":
                return 0, f"pip 24.0 from {ctx.home}\\fake\\site-packages\\pip (python {spec.get('version', '3.12.0')})\n"
            if args in (["cache", "clean", "--force"], ["store", "prune"], ["cache", "clean"],
                        ["-m", "pip", "cache", "purge"], ["cache", "purge"]):
                _empty_folder(ctx, cache)
                return 0, "(sandbox) cache cleared\n"
        if tool == "py" and args == ["-c", PY_VERSION_CODE]:
            return 0, str(spec.get("version", "3.14.0")) + "\n"
        if tool == "dotnet":
            locs = spec.get("locals") if isinstance(spec.get("locals"), dict) else {}
            if args == ["nuget", "locals", "all", "--list"]:
                return 0, "".join(f"{k}: {_sandbox_path(ctx, v) or ''}\n" for k, v in locs.items())
            if args == ["nuget", "locals", "all", "--clear"]:
                if spec.get("fail_clear"):
                    return 1, "Clearing NuGet HTTP cache...\nerror: Failed to delete a file: it is in use.\n"
                for v in locs.values():
                    _empty_folder(ctx, _sandbox_path(ctx, v))
                return 0, "Local resources cleared.\n"
        if tool == "docker":
            if not spec.get("running", True):
                return 1, "error during connect: Docker Desktop is not running.\n"
            if args == ["system", "df"]:
                rows = [("Images", "images"), ("Containers", "containers"), ("Local Volumes", "volumes"),
                        ("Build Cache", "build_cache")]
                out = "TYPE            TOTAL     ACTIVE    SIZE      RECLAIMABLE\n"
                for label, key in rows:
                    n = int(spec.get(key, 0) or 0)
                    out += f"{label:<15} 1         0         {n}B      {n}B (100%)\n"
                return 0, out
            if args[:2] == ["system", "prune"]:
                freed = int(spec.get("containers", 0) or 0) + int(spec.get("build_cache", 0) or 0)
                spec["containers"] = spec["build_cache"] = 0
                if "-a" in args and "--volumes" in args:
                    freed += int(spec.get("images", 0) or 0) + int(spec.get("volumes", 0) or 0)
                    spec["images"] = spec["volumes"] = 0
                save()
                return 0, f"Total reclaimed space: {freed}B\n"
        if tool == "ollama":
            models = [m for m in spec.get("models", []) if isinstance(m, dict) and m.get("name")]
            if args == ["list"]:
                out = "NAME                ID              SIZE      MODIFIED\n"
                for m in models:
                    out += f"{m['name']:<19} 0123456789ab    {int(m.get('size', 0)) / 1e9:.1f} GB    " \
                           f"{m.get('modified', 'a week ago')}\n"
                return 0, out
            if len(args) == 2 and args[0] == "rm":
                if not any(m["name"] == args[1] for m in models):
                    return 1, f"Error: model '{args[1]}' not found\n"
                spec["models"] = [m for m in models if m["name"] != args[1]]
                save()
                return 0, f"deleted '{args[1]}'\n"
        return 1, f"(sandbox) unknown command for {tool}"

    return run


def _fake_which(ctx: Context) -> Callable[[str], str | None]:
    def which(name: str) -> str | None:
        data = _sandbox_data(ctx)
        if not isinstance(data.get(name), dict):
            return None
        ext = ".cmd" if name in ("npm", "pnpm", "yarn") else ".exe"
        return str(ctx.home / ".sandbox_tools" / (name + ext))
    return which


def _default_runner(ctx: Context) -> Runner:
    return _fake_runner(ctx) if ctx.sandbox else _real_run


def _default_which(ctx: Context) -> Callable[[str], str | None]:
    return _fake_which(ctx) if ctx.sandbox else shutil.which


# ------------------------------------------------------------------ helpers
_UNITS = {"b": 1, "kb": 1000, "mb": 1000**2, "gb": 1000**3, "tb": 1000**4,
          "kib": 1024, "mib": 1024**2, "gib": 1024**3, "tib": 1024**4}


def parse_size(text: str) -> int:
    """'4.9 GB', '1.3kB', '0B' -> bytes (decimal units, as docker and ollama print them)."""
    m = re.match(r"^\s*([\d.]+)\s*([kmgt]?i?b)\s*$", text.strip().lower())
    if not m:
        return 0
    try:
        return int(float(m.group(1)) * _UNITS[m.group(2)])
    except (ValueError, KeyError):
        return 0


def _first_line(out: str) -> str:
    for line in out.splitlines():
        if line.strip():
            return line.strip()
    return ""


def _folder(out: str) -> str | None:
    line = _first_line(out).strip('"')
    return line if line and os.path.isabs(line) else None


SLOW_TO_ASK = ("npm", "pnpm", "yarn", "pip")
SIZE_THREADS = 8
SIZE_SPLIT = 64    # split a big folder into at least this many subfolders, sized side by side


def _size(path: str | None) -> int:
    """Bytes in a cache folder. Subfolders are measured in parallel; links are never followed."""
    if not path or not os.path.exists(path):
        return 0
    if not os.path.isdir(path) or recyclebin.is_reparse_point(path):
        return cleanup._tree_size(path)
    total, todo = 0, [path]
    for _ in range(4):                     # go down until there's enough to share out
        if len(todo) >= SIZE_SPLIT:
            break
        below: list[str] = []
        for d in todo:
            try:
                with os.scandir(d) as it:
                    for e in it:
                        if recyclebin.entry_is_reparse(e):
                            continue
                        if e.is_dir(follow_symlinks=False):
                            below.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_size
            except OSError:
                pass
        todo = below
        if not todo:
            return total
    with ThreadPoolExecutor(max_workers=SIZE_THREADS) as pool:
        return total + sum(pool.map(cleanup._tree_size, todo))


def _tail(text: str) -> str:
    return text[-OUTPUT_TAIL:]


def _sane(p: str | None) -> str | None:
    return os.path.normcase(os.path.abspath(p.rstrip("\\/"))) if p else None


def hf_hub(ctx: Context) -> Path:
    """The Hugging Face hub cache. HF_HUB_CACHE, else HF_HOME/hub, else ~/.cache/huggingface/hub
    (environment variables are ignored in the sandbox)."""
    if not ctx.sandbox:
        if os.environ.get("HF_HUB_CACHE"):
            return Path(os.environ["HF_HUB_CACHE"])
        if os.environ.get("HF_HOME"):
            return Path(os.environ["HF_HOME"]) / "hub"
    return ctx.home / ".cache" / "huggingface" / "hub"


def gradle_caches(ctx: Context) -> Path:
    base = Path(os.environ["GRADLE_USER_HOME"]) if (not ctx.sandbox and os.environ.get("GRADLE_USER_HOME")) \
        else ctx.home / ".gradle"
    return base / "caches"


def _hf_items(hub: Path) -> list[CacheItem]:
    import time

    out: list[CacheItem] = []
    try:
        entries = list(os.scandir(hub))
    except OSError:
        return out
    for e in entries:
        if not e.name.startswith("models--") or recyclebin.is_reparse_point(e.path):
            continue
        try:
            if not e.is_dir(follow_symlinks=False):
                continue
            mt = e.stat(follow_symlinks=False).st_mtime
        except OSError:
            continue
        size = cleanup._tree_size(e.path)
        out.append(CacheItem(e.name, size, f"{size_text(size)} · changed {time.strftime('%Y-%m-%d', time.localtime(mt))}"))
    return sorted(out, key=lambda i: -i.size)


def _ollama_items(out: str) -> list[CacheItem]:
    items: list[CacheItem] = []
    for line in out.splitlines():
        m = re.match(r"^(\S+)\s+([0-9a-f]{6,})\s+([\d.]+\s*[KMGT]?i?B)\s+(.*?)\s*$", line.strip(), re.I)
        if m:
            size = parse_size(m.group(3))
            detail = f"{m.group(3).strip()} · {m.group(4)}".rstrip(" ·")
            used = _linis_uses(m.group(1))
            items.append(CacheItem(m.group(1), size, f"{detail} · {used}" if used else detail))
    return items


def _linis_uses(name: str) -> str:
    """Warn before removing a model Linis itself uses (chat / screenshot descriptions)."""
    from .llm import PREFERRED_MODELS
    from .screens import VISION_MODELS

    base = name.removesuffix(":latest")
    if base in VISION_MODELS or name in VISION_MODELS:
        return "Linis uses this for screenshots"
    if base in PREFERRED_MODELS or name in PREFERRED_MODELS:
        return "Linis's chat can use this"
    return ""


def _docker_df(out: str) -> tuple[int, int]:
    """(size, reclaimable) from ``docker system df``."""
    size = recl = 0
    for line in out.splitlines():
        m = re.match(r"^(Images|Containers|Local Volumes|Build Cache)\s+\d+\s+\d+\s+(\S+)\s+(\S+)", line.strip())
        if m:
            size += parse_size(m.group(2))
            recl += parse_size(m.group(3))
    return size, recl


# ------------------------------------------------------------------ find
def find(ctx: Context, *, runner: Runner | None = None, which: Callable[[str], str | None] | None = None
         ) -> list[Cache]:
    """Read-only: every known cache, available or not (one row per tool; pip may have two)."""
    run = runner or _default_runner(ctx)
    which = which or _default_which(ctx)

    def call(argv: list[str]) -> tuple[int, str]:
        try:
            return run(argv, FIND_TIMEOUT)
        except Exception as e:  # noqa: BLE001 - one broken tool must not break the list
            return 1, str(e)

    # Asking npm or pip where its cache is takes seconds. The folders they named last time are
    # measured meanwhile, and that size is used only if the tool names the same folder again.
    saved = load(ctx)
    before = {_sane(c.path): c.path for c in (saved[1] if saved else [])
              if c.tool in SLOW_TO_ASK and c.path}
    early_pool = ThreadPoolExecutor(max_workers=max(1, len(before)))
    early = {key: early_pool.submit(_size, path) for key, path in before.items()}

    def measure(path: str | None) -> int:
        started = early.get(_sane(path))
        return started.result() if started else _size(path)

    # Each tool is asked (and its folder sized) on its own thread; the order of rows stays fixed.
    def js_tool(tool: str, find_args: list[str], clear_args: list[str], label: str) -> list[Cache]:
        exe = which(tool)
        if not exe:
            return [Cache(tool, label, False, None, 0, None)]
        code, txt = call([exe, *find_args])
        path = _folder(txt) if code == 0 else None
        return [Cache(tool, label, True, path, measure(path), [exe, *clear_args], exe=exe,
                      note="" if path else "Couldn't read where its cache is.")]

    def pip_tool() -> list[Cache]:
        # pip: py launcher first, then pip on PATH only if its folder differs
        py, pip = which("py"), which("pip")
        pip_rows: list[Cache] = []
        seen: set[str] = set()
        if py:
            code, txt = call([py, "-m", "pip", "cache", "dir"])
            path = _folder(txt) if code == 0 else None
            _, ver = call([py, "-c", PY_VERSION_CODE])
            ver = _first_line(ver)
            mm = ".".join(ver.split(".")[:2]) if re.match(r"^\d+\.\d+", ver) else ""
            pip_rows.append(Cache("pip", f"pip cache (Python {mm})" if mm else "pip cache", True, path, measure(path),
                                  [py, "-m", "pip", "cache", "purge"], exe=py,
                                  note=f"Python {ver} (py launcher)" if mm else "py launcher"))
            if path:
                seen.add(_sane(path))
        if pip:
            code, txt = call([pip, "cache", "dir"])
            path = _folder(txt) if code == 0 else None
            if not (path and _sane(path) in seen) and not (path is None and pip_rows):
                _, vtxt = call([pip, "--version"])
                m = re.search(r"\(python ([\d.]+)\)", vtxt)
                ver = m.group(1) if m else ""
                mm = ".".join(ver.split(".")[:2]) if ver else ""
                pip_rows.append(Cache("pip", f"pip cache (Python {mm})" if mm else "pip cache", True, path, measure(path),
                                      [pip, "cache", "purge"], exe=pip,
                                      note=f"pip on PATH (Python {ver})" if ver else "pip on PATH"))
        return pip_rows or [Cache("pip", "pip cache", False, None, 0, None)]

    def nuget_tool() -> list[Cache]:
        out: list[Cache] = []
        # NuGet
        dotnet = which("dotnet")
        if dotnet:
            code, txt = call([dotnet, "nuget", "locals", "all", "--list"])
            folders: dict[str, str] = {}
            for line in txt.splitlines() if code == 0 else []:
                m = re.match(r"^\s*(?:info\s*:\s*)?([\w-]+):\s*(.+?)\s*$", line)
                if m and os.path.isabs(m.group(2)):
                    folders[m.group(1)] = m.group(2)
            uniq = {(_sane(v) or v): v for v in folders.values()}
            size = sum(_size(v) for v in uniq.values())
            main = folders.get("global-packages") or next(iter(folders.values()), None)
            out.append(Cache("nuget", "NuGet caches", True, main, size, [dotnet, "nuget", "locals", "all", "--clear"],
                             hint=NUGET_HINT, note=", ".join(folders) if folders else "", exe=dotnet))
        else:
            out.append(Cache("nuget", "NuGet caches", False, None, 0, None, hint=NUGET_HINT))
        return out


    def gradle_tool() -> list[Cache]:
        out: list[Cache] = []
        # Gradle (hint only)
        gc = gradle_caches(ctx)
        g_ok = gc.is_dir() or bool(which("gradle"))
        out.append(Cache("gradle", "Gradle caches", g_ok, str(gc) if gc.is_dir() else None,
                         _size(str(gc)) if gc.is_dir() else 0, None, hint=GRADLE_HINT))
        return out


    def docker_tool() -> list[Cache]:
        out: list[Cache] = []
        # Docker
        docker = which("docker")
        if docker:
            code, txt = call([docker, "system", "df"])
            hint = DOCKER_HINT
            size = recl = 0
            if code == 0:
                size, recl = _docker_df(txt)
            else:
                hint = "Docker isn't running right now: start Docker Desktop to see and clear its data. " + DOCKER_HINT
            vhdx = (ctx.home / "AppData" / "Local" / "Docker" / "wsl")
            out.append(Cache("docker", "Docker data", True, str(vhdx) if vhdx.is_dir() else None, size,
                             [docker, "system", "prune", "-f"], hint=hint,
                             note=f"{size_text(recl)} reclaimable" if code == 0 else "", exe=docker,
                             options=dict(OPTIONS["docker"])))
        else:
            out.append(Cache("docker", "Docker data", False, None, 0, None, hint=DOCKER_HINT,
                             options=dict(OPTIONS["docker"])))
        return out


    def ollama_tool() -> list[Cache]:
        out: list[Cache] = []
        # Ollama
        ollama = which("ollama")
        models_dir = (Path(os.environ["OLLAMA_MODELS"]) if (not ctx.sandbox and os.environ.get("OLLAMA_MODELS"))
                      else ctx.home / ".ollama" / "models")
        if ollama:
            code, txt = call([ollama, "list"])
            items = _ollama_items(txt) if code == 0 else []
            out.append(Cache("ollama", "Ollama models", True, str(models_dir) if models_dir.is_dir() else None,
                             sum(i.size for i in items), None, items=items, exe=ollama,
                             hint="" if code == 0 else "Ollama isn't answering: start Ollama to list its models."))
        else:
            out.append(Cache("ollama", "Ollama models", False, None, 0, None, items=[]))
        return out


    def hf_tool() -> list[Cache]:
        out: list[Cache] = []
        # Hugging Face
        hub = hf_hub(ctx)
        if hub.is_dir() and not recyclebin.is_reparse_point(str(hub)):
            out.append(Cache("huggingface", "Hugging Face models", True, str(hub), _size(str(hub)), None,
                             items=_hf_items(hub),
                             note="Picked model folders go to the Recycle Bin when they fit."))
        else:
            out.append(Cache("huggingface", "Hugging Face models", False, None, 0, None, items=[]))
        return out


    jobs: list[Callable[[], list[Cache]]] = [
        lambda: js_tool("npm", ["config", "get", "cache"], ["cache", "clean", "--force"], "npm cache"),
        lambda: js_tool("pnpm", ["store", "path"], ["store", "prune"], "pnpm store"),
        lambda: js_tool("yarn", ["cache", "dir"], ["cache", "clean"], "yarn cache"),
        pip_tool, nuget_tool, gradle_tool, docker_tool, ollama_tool, hf_tool]
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        out = [c for rows in pool.map(lambda job: job(), jobs) for c in rows]
    early_pool.shutdown()
    _save(ctx, out)
    return out


# ------------------------------------------------------------------ the saved result
CACHE_FILE = "caches.json"


def _save(ctx: Context, caches: list[Cache]) -> None:
    """Keep the last measurement so the page can show it at once next time."""
    try:
        ctx.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = ctx.data_dir / (CACHE_FILE + ".tmp")
        tmp.write_text(json.dumps({"when": time.time(), "caches": [asdict(c) for c in caches]}), encoding="utf-8")
        os.replace(tmp, ctx.data_dir / CACHE_FILE)
    except OSError:
        pass


def load(ctx: Context) -> tuple[float, list[Cache]] | None:
    """(measured at, caches) from last time. For showing only: clear() measures again itself."""
    try:
        data = json.loads((ctx.data_dir / CACHE_FILE).read_text(encoding="utf-8"))
        rows = []
        for d in data["caches"]:
            items = d.get("items")
            d["items"] = None if items is None else [CacheItem(**i) for i in items]
            rows.append(Cache(**d))
        return float(data["when"]), rows
    except (OSError, ValueError, KeyError, TypeError):
        return None


def items_for(ctx: Context, tool: str, *, runner: Runner | None = None,
              which: Callable[[str], str | None] | None = None) -> list[CacheItem] | None:
    """Just the pickable items of ollama / huggingface (cheaper than find()). None = not installed."""
    if tool == "ollama":
        exe = (which or _default_which(ctx))("ollama")
        if not exe:
            return None
        try:
            code, txt = (runner or _default_runner(ctx))([exe, "list"], FIND_TIMEOUT)
        except Exception:  # noqa: BLE001
            return []
        return _ollama_items(txt) if code == 0 else []
    if tool == "huggingface":
        hub = hf_hub(ctx)
        if not hub.is_dir() or recyclebin.is_reparse_point(str(hub)):
            return None
        return _hf_items(hub)
    raise ValueError(f"{tool} has no items")


# ------------------------------------------------------------------ commands
def _check_args(tool: str, options: dict | None, items: list[str] | None) -> None:
    if tool not in TOOLS:
        raise ValueError(f"Unknown cache tool: {tool!r}")
    for k in (options or {}):
        if k not in OPTIONS.get(tool, {}):
            raise ValueError(f"Unknown option for {tool}: {k!r}")
    if items and tool not in ITEM_TOOLS:
        raise ValueError(f"{tool} has no models to pick; clear it as a whole")
    if items is not None and not all(isinstance(i, str) and i for i in items):
        raise ValueError("Model names must be non-empty strings")
    if tool == "gradle":
        raise ValueError("Linis doesn't clear Gradle: " + GRADLE_HINT)
    if tool in ITEM_TOOLS and not items:
        raise ValueError(f"Pick at least one {'model' if tool == 'ollama' else 'model folder'} to remove")


def commands_for(tool: str, options: dict | None = None, items: list[str] | None = None, *,
                 caches: list[Cache] | None = None) -> list[list[str]]:
    """The exact argv lists Clear would run (Hugging Face: [] — Linis removes the folders itself).

    Raises ValueError for an unknown tool / option / item, for Gradle (hint only), and for a
    tool that ``caches`` shows as not installed. Model names are checked against ``caches``
    (from ``find()``), so items need ``caches``."""
    _check_args(tool, options, items)
    if caches is None:
        if tool in ITEM_TOOLS:
            raise ValueError("Model names are checked against find(): pass caches=")
        exe = lambda n: shutil.which(n) or n  # noqa: E731
        base = {"npm": [exe("npm"), "cache", "clean", "--force"], "pnpm": [exe("pnpm"), "store", "prune"],
                "yarn": [exe("yarn"), "cache", "clean"], "pip": [exe("py"), "-m", "pip", "cache", "purge"],
                "nuget": [exe("dotnet"), "nuget", "locals", "all", "--clear"],
                "docker": [exe("docker"), "system", "prune", "-f"]}[tool]
        rows = [Cache(tool, tool, True, None, 0, base, exe=base[0])]
    else:
        rows = [c for c in caches if c.tool == tool and c.available]
        if not rows:
            raise ValueError(f"{tool} isn't installed on this laptop")
    if tool == "huggingface":
        names = {i.name for c in rows for i in (c.items or [])}
        for n in items or []:
            if n not in names:
                raise ValueError(f"Not a Hugging Face model folder in the hub: {n!r}")
        return []
    if tool == "ollama":
        c = rows[0]
        names = {i.name for i in (c.items or [])}
        for n in items or []:
            if n not in names:
                raise ValueError(f"Not an installed Ollama model: {n!r}")
        return [[c.exe or "ollama", "rm", n] for n in dict.fromkeys(items or [])]
    if tool == "docker":
        c = rows[0]
        exe = c.exe or (c.command or ["docker"])[0]
        if (options or {}).get("all"):
            return [[exe, "system", "prune", "-a", "--volumes", "-f"]]
        return [[exe, "system", "prune", "-f"]]
    return [list(c.command) for c in rows if c.command]


# ------------------------------------------------------------------ clear
def _total(caches: list[Cache], tool: str, names: list[str] | None = None) -> int:
    rows = [c for c in caches if c.tool == tool and c.available]
    if names is not None:
        return sum(i.size for c in rows for i in (c.items or []) if i.name in names)
    return sum(c.size for c in rows)


def clear(ctx: Context, conn, tool: str, *, options: dict | None = None, items: list[str] | None = None,
          runner: Runner | None = None, which=None, confirm_permanent: Callable[[int], bool] | None = None
          ) -> ClearResult:
    """Clear one tool's cache with its own command(s) (or, for Hugging Face, the picked folders).
    The caller has already asked the user. Everything is checked again here first."""
    _check_args(tool, options, items)
    run = runner or _default_runner(ctx)
    which = which or _default_which(ctx)
    caches = find(ctx, runner=run, which=which)
    if not any(c.tool == tool and c.available for c in caches):
        label = next((c.label for c in caches if c.tool == tool), tool)
        return ClearResult(tool, False, 0, "", f"The {label} isn't on this laptop. Nothing changed.")
    cmds = commands_for(tool, options, items, caches=caches)      # ValueError before anything runs
    label = next(c.label for c in caches if c.tool == tool and c.available)
    if tool == "huggingface":
        return _clear_hf(ctx, conn, caches, list(dict.fromkeys(items or [])), confirm_permanent)

    names = list(dict.fromkeys(items)) if tool == "ollama" else None
    before = _total(caches, tool, names)
    outputs: list[str] = []
    codes: list[int] = []
    for argv in cmds:
        try:
            code, out = run(list(argv), CLEAR_TIMEOUT)
        except Exception as e:  # noqa: BLE001
            code, out = 1, str(e)
        codes.append(code)
        outputs.append(f"> {' '.join(argv)}\n{out}".rstrip())
        audit.log(ctx, "cache_clear", tool=tool, argv=list(argv), code=code)
    after_caches = find(ctx, runner=run, which=which)
    after = _total(after_caches, tool, names)
    freed = max(0, before - after)
    audit.log(ctx, "cache_clear_done", tool=tool, codes=codes, bytes_freed=freed, before=before, after=after)
    output = _tail("\n".join(outputs))
    ok = all(c == 0 for c in codes)
    partial = not ok and (tool == "nuget" or any(c == 0 for c in codes) or freed > 0)
    what = {"ollama": f"Removed {len([c for c in codes if c == 0])} Ollama model(s)",
            "docker": "Pruned Docker data"}.get(tool, f"Cleared the {label}")
    if ok:
        msg = f"{what}: freed {size_text(freed)}."
        if tool == "docker":
            msg += " Docker Desktop's disk file doesn't shrink by itself; see the hint to get the space back on C:."
    elif partial:
        msg = (f"Partly cleared the {label}: freed {size_text(freed)}. Some files were in use; close running builds "
               "and IDEs, then try again." if tool == "nuget" else f"{what} only in part: freed {size_text(freed)}.")
    else:
        msg = f"Couldn't clear the {label} (exit code {next(c for c in codes if c != 0)}). See the output."
    return ClearResult(tool, ok, freed, output, msg, partial)


def _hf_check(hub: Path, name: str) -> str | None:
    """Re-check one Hugging Face folder right before deleting it. None = OK."""
    if not name.startswith("models--") or any(ch in name for ch in "\\/:") or name in (".", ".."):
        return "not a model folder name"
    p = hub / name
    if not os.path.lexists(p):
        return "no longer exists"
    if recyclebin.is_reparse_point(str(p)) or os.path.islink(p):
        return "is a link or junction — refused"
    if not p.is_dir():
        return "not a folder"
    if os.path.normcase(os.path.abspath(p.parent)) != os.path.normcase(os.path.abspath(hub)):
        return "not directly inside the hub — refused"
    if canonical(p) == canonical(hub) or not is_within(canonical(p), canonical(hub)):
        return "outside the hub — refused"
    return None


def _clear_hf(ctx: Context, conn, caches: list[Cache], names: list[str],
              confirm_permanent: Callable[[int], bool] | None) -> ClearResult:
    hub_c = next(c for c in caches if c.tool == "huggingface" and c.available)
    hub = Path(hub_c.path)
    if recyclebin.is_reparse_point(str(hub)):
        return ClearResult("huggingface", False, 0, "", "The Hugging Face hub folder is a link; Linis won't touch it.")
    ready: list[tuple[str, int]] = []
    lines: list[str] = []
    for n in names:
        why = _hf_check(hub, n)
        if why:
            lines.append(f"skipped {n}: {why}")
            continue
        ready.append((str(hub / n), cleanup._tree_size(str(hub / n))))
    before = sum(s for _, s in ready)
    allow: set[str] = set()
    if ready:
        cap = recyclebin.capacity(Path(hub).drive.upper() or ctx.system_drive)
        too_big = [(p, s) for p, s in ready if cap.nuke_on_delete or s > cap.max_bytes]
        if too_big:
            big = sum(s for _, s in too_big)
            if confirm_permanent is not None and confirm_permanent(big):
                allow = {p for p, _ in too_big}
            else:
                for p, _ in too_big:
                    lines.append(f"skipped {os.path.basename(p)}: doesn't fit in the Recycle Bin and wasn't "
                                 "approved for permanent deletion")
                ready = [(p, s) for p, s in ready if p not in {q for q, _ in too_big}]
                before = sum(s for _, s in ready)
    moved = perm = 0
    res = None
    if ready:
        res = cleanup.recycle_paths(ctx, conn, ready, label="Hugging Face models", allow_permanent=allow)
        moved, perm = res.moved_bytes, res.permanent_bytes
        for p, why in res.skipped:
            lines.append(f"skipped {os.path.basename(p)}: {why}")
    after = sum(cleanup._tree_size(p) for p, _ in ready)
    freed = max(0, before - after)
    audit.log(ctx, "cache_clear", tool="huggingface", argv=None, code=0 if res and not res.skipped else 1,
              items=names, bytes_freed=freed, recycled=moved, permanent=perm)
    parts = []
    if moved:
        parts.append(f"moved {size_text(moved)} to the Recycle Bin (undo brings it back)")
    if perm:
        parts.append(f"deleted {size_text(perm)} permanently")
    ok = bool(res) and not lines
    if parts:
        msg = "Hugging Face models: " + " and ".join(parts) + "."
    else:
        msg = "No Hugging Face model folder was removed."
    if lines and parts:
        msg += f" {len(lines)} skipped."
    return ClearResult("huggingface", ok, freed, _tail("\n".join(lines)), msg, partial=bool(parts) and bool(lines))
