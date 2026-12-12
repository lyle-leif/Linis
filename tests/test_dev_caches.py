"""Developer caches (dev_caches): fake tools only — no real clearing command ever runs (PRD S25)."""

from __future__ import annotations

import _winapi
import json
import subprocess
from pathlib import Path

import pytest

from linis.core import audit, dev_caches, recyclebin

EXES = {"npm": r"C:\Program Files\nodejs\npm.cmd", "pnpm": r"C:\fake\pnpm.cmd", "yarn": r"C:\fake\yarn.cmd",
        "py": r"C:\fake\py.exe", "pip": r"C:\fake\pip.exe", "dotnet": r"C:\fake\dotnet.exe",
        "docker": r"C:\fake\docker.exe", "ollama": r"C:\fake\ollama.exe"}
CLEAR_WORDS = ("clean", "prune", "purge", "--clear", "rm")


def put(folder: Path, n: int = 3, size: int = 1000) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        (folder / f"f{i}.bin").write_bytes(b"x" * size)
    return folder


class Recorder:
    """Wraps the sandbox fake runner; records every argv and timeout."""

    def __init__(self, ctx):
        self.inner = dev_caches._fake_runner(ctx)
        self.calls: list[tuple[list[str], float]] = []

    def __call__(self, argv, timeout):
        self.calls.append((list(argv), timeout))
        return self.inner(argv, timeout)

    def clears(self) -> list[list[str]]:
        return [a for a, _ in self.calls if any(w in a[1:] for w in CLEAR_WORDS)]


def which_for(data: dict):
    return lambda name: EXES.get(name) if name in data else None


@pytest.fixture
def tools(ctx):
    """A sandbox with every fake tool and real fake cache folders."""
    h = ctx.home
    put(h / "AppData/Local/npm-cache", 4, 2000)
    put(h / "AppData/Local/pnpm-store", 2)
    put(h / "AppData/Local/Yarn/Cache", 2)
    put(h / "AppData/Local/pip/cache", 3)
    put(h / "pip-other", 2)
    put(h / ".nuget/packages", 2)
    put(h / "AppData/Local/NuGet/v3-cache", 1)
    data = {
        "npm": {"cache": "AppData/Local/npm-cache"},
        "pnpm": {"cache": "AppData/Local/pnpm-store"},
        "yarn": {"cache": "AppData/Local/Yarn/Cache"},
        "py": {"cache": "AppData/Local/pip/cache", "version": "3.14.3"},
        "pip": {"cache": "pip-other", "version": "3.12.1"},
        "dotnet": {"locals": {"global-packages": ".nuget/packages", "http-cache": "AppData/Local/NuGet/v3-cache"}},
        "docker": {"running": True, "images": 4_000_000, "containers": 1000, "volumes": 50_000, "build_cache": 2000},
        "ollama": {"models": [{"name": "llama3.1:8b", "size": 4_900_000_000, "modified": "3 weeks ago"},
                              {"name": "qwen2.5:3b", "size": 1_900_000_000, "modified": "2 days ago"}]},
    }
    write(ctx, data)
    return data


def write(ctx, data: dict) -> None:
    (ctx.home / dev_caches.SANDBOX_FILE).write_text(json.dumps(data), encoding="utf-8")


def by_tool(caches) -> dict:
    out: dict = {}
    for c in caches:
        out.setdefault(c.tool, []).append(c)
    return out


# ------------------------------------------------------------------ find
def test_find_every_tool(ctx, tools):
    run = Recorder(ctx)
    found = by_tool(dev_caches.find(ctx, runner=run, which=which_for(tools)))
    assert set(found) == set(dev_caches.TOOLS)
    npm = found["npm"][0]
    assert npm.available and npm.size == 8000 and npm.path.endswith("npm-cache")
    assert npm.command == [EXES["npm"], "cache", "clean", "--force"]
    assert [c.label for c in found["pip"]] == ["pip cache (Python 3.14)", "pip cache (Python 3.12)"]
    assert "3.14.3" in found["pip"][0].note and "PATH" in found["pip"][1].note
    assert found["nuget"][0].size == 3000 and "Close running builds" in found["nuget"][0].hint
    d = found["docker"][0]
    assert d.size == 4_053_000 and "vhdx" in d.hint and "Purge data" in d.hint and "all" in d.options
    o = found["ollama"][0]
    assert o.command is None and [i.name for i in o.items] == ["llama3.1:8b", "qwen2.5:3b"]
    assert o.items[0].size == 4_900_000_000 and "3 weeks ago" in o.items[0].detail
    assert not found["gradle"][0].available and found["gradle"][0].command is None
    assert not found["huggingface"][0].available
    assert all(t == dev_caches.FIND_TIMEOUT == 10 for _, t in run.calls)
    assert run.clears() == []                                  # find never clears anything
    assert [EXES["npm"], "config", "get", "cache"] in [a for a, _ in run.calls]
    assert [EXES["py"], "-m", "pip", "cache", "dir"] in [a for a, _ in run.calls]
    assert [EXES["dotnet"], "nuget", "locals", "all", "--list"] in [a for a, _ in run.calls]
    assert [EXES["docker"], "system", "df"] in [a for a, _ in run.calls]
    assert [EXES["ollama"], "list"] in [a for a, _ in run.calls]


def test_pip_on_path_with_same_folder_is_one_row(ctx, tools):
    tools["pip"]["cache"] = tools["py"]["cache"]
    write(ctx, tools)
    found = by_tool(dev_caches.find(ctx, runner=Recorder(ctx), which=which_for(tools)))
    assert len(found["pip"]) == 1
    assert dev_caches.commands_for("pip", caches=dev_caches.find(ctx, runner=Recorder(ctx), which=which_for(tools))) \
        == [[EXES["py"], "-m", "pip", "cache", "purge"]]


def test_unavailable_tools(ctx):
    run = Recorder(ctx)
    found = dev_caches.find(ctx, runner=run, which=lambda n: None)
    assert {c.tool for c in found} == set(dev_caches.TOOLS)
    assert not any(c.available for c in found)
    assert run.calls == []
    res = dev_caches.clear(ctx, None, "npm", runner=run, which=lambda n: None)
    assert not res.ok and "isn't on this laptop" in res.message and run.calls == []


def test_gradle_is_hint_only(ctx):
    put(ctx.home / ".gradle/caches/modules-2", 2)
    g = by_tool(dev_caches.find(ctx, runner=Recorder(ctx), which=lambda n: None))["gradle"][0]
    assert g.available and g.size == 2000 and g.command is None and "gradle --stop" in g.hint
    with pytest.raises(ValueError):
        dev_caches.commands_for("gradle", caches=[g])
    with pytest.raises(ValueError):
        dev_caches.clear(ctx, None, "gradle", runner=Recorder(ctx), which=lambda n: None)


def test_docker_not_running_says_so(ctx, tools):
    tools["docker"]["running"] = False
    write(ctx, tools)
    d = by_tool(dev_caches.find(ctx, runner=Recorder(ctx), which=which_for(tools)))["docker"][0]
    assert d.available and d.size == 0 and "isn't running" in d.hint


# ------------------------------------------------------------------ commands
def test_commands_for_each_tool_exact_argv(ctx, tools):
    caches = dev_caches.find(ctx, runner=Recorder(ctx), which=which_for(tools))
    c = lambda *a, **k: dev_caches.commands_for(*a, caches=caches, **k)  # noqa: E731
    assert c("npm") == [[EXES["npm"], "cache", "clean", "--force"]]
    assert c("pnpm") == [[EXES["pnpm"], "store", "prune"]]
    assert c("yarn") == [[EXES["yarn"], "cache", "clean"]]
    assert c("pip") == [[EXES["py"], "-m", "pip", "cache", "purge"], [EXES["pip"], "cache", "purge"]]
    assert c("nuget") == [[EXES["dotnet"], "nuget", "locals", "all", "--clear"]]
    assert c("docker") == [[EXES["docker"], "system", "prune", "-f"]]
    assert c("docker", {"all": True}) == [[EXES["docker"], "system", "prune", "-a", "--volumes", "-f"]]
    assert c("docker", {"all": False}) == [[EXES["docker"], "system", "prune", "-f"]]
    assert c("ollama", items=["llama3.1:8b"]) == [[EXES["ollama"], "rm", "llama3.1:8b"]]


@pytest.mark.parametrize("tool,options,items", [
    ("rm -rf", None, None), ("npm; del *", None, None), ("NPM", None, None),
    ("npm", {"all": True}, None), ("docker", {"force": True}, None), ("docker", {"all": True, "x": 1}, None),
    ("npm", None, ["x"]), ("ollama", None, ["llama3.1"]), ("ollama", None, ["llama3.1:8b; rm -rf"]),
    ("ollama", None, []), ("ollama", None, None), ("gradle", None, None), ("huggingface", None, None),
])
def test_unknown_tool_option_or_item_is_refused_before_running(ctx, tools, tool, options, items):
    run = Recorder(ctx)
    with pytest.raises(ValueError):
        dev_caches.clear(ctx, None, tool, options=options, items=items, runner=run, which=which_for(tools))
    assert run.clears() == []
    with pytest.raises(ValueError):
        dev_caches.commands_for(tool, options, items, caches=dev_caches.find(ctx, runner=Recorder(ctx),
                                                                              which=which_for(tools)))


# ------------------------------------------------------------------ clear
def test_clear_npm_runs_exact_argv_and_measures(ctx, conn, tools):
    run = Recorder(ctx)
    res = dev_caches.clear(ctx, conn, "npm", runner=run, which=which_for(tools))
    assert run.clears() == [[EXES["npm"], "cache", "clean", "--force"]]
    assert [t for a, t in run.calls if a in run.clears()] == [600]
    assert res.ok and res.bytes_freed == 8000 and res.message == "Cleared the npm cache: freed 7.8 KB."
    assert "cache cleared" in res.output
    assert not any((ctx.home / "AppData/Local/npm-cache").iterdir())
    log = audit.read(ctx, "cache_clear")
    assert log[-1]["tool"] == "npm" and log[-1]["argv"] == [EXES["npm"], "cache", "clean", "--force"]
    assert log[-1]["code"] == 0


def test_clear_pip_runs_both_and_nuget_partial(ctx, conn, tools):
    run = Recorder(ctx)
    res = dev_caches.clear(ctx, conn, "pip", runner=run, which=which_for(tools))
    assert run.clears() == [[EXES["py"], "-m", "pip", "cache", "purge"], [EXES["pip"], "cache", "purge"]]
    assert res.ok and res.bytes_freed == 5000
    tools["dotnet"]["fail_clear"] = True
    write(ctx, tools)
    res = dev_caches.clear(ctx, conn, "nuget", runner=Recorder(ctx), which=which_for(tools))
    assert not res.ok and res.partial and "in use" in res.output and "Close running builds" not in res.output
    assert "Partly" in res.message


def test_docker_all_only_with_option(ctx, conn, tools):
    run = Recorder(ctx)
    res = dev_caches.clear(ctx, conn, "docker", runner=run, which=which_for(tools))
    assert run.clears() == [[EXES["docker"], "system", "prune", "-f"]]
    assert res.ok and res.bytes_freed == 3000 and "doesn't shrink" in res.message
    run = Recorder(ctx)
    res = dev_caches.clear(ctx, conn, "docker", options={"all": True}, runner=run, which=which_for(tools))
    assert run.clears() == [[EXES["docker"], "system", "prune", "-a", "--volumes", "-f"]]
    assert res.bytes_freed == 4_050_000


def test_ollama_rm_only_exact_listed_names(ctx, conn, tools):
    run = Recorder(ctx)
    res = dev_caches.clear(ctx, conn, "ollama", items=["llama3.1:8b"], runner=run, which=which_for(tools))
    assert run.clears() == [[EXES["ollama"], "rm", "llama3.1:8b"]]
    assert res.ok and res.bytes_freed == 4_900_000_000 and "Removed 1 Ollama model" in res.message
    left = json.loads((ctx.home / dev_caches.SANDBOX_FILE).read_text())["ollama"]["models"]
    assert [m["name"] for m in left] == ["qwen2.5:3b"]
    run = Recorder(ctx)
    with pytest.raises(ValueError):                 # it's gone now: no longer in the list
        dev_caches.clear(ctx, conn, "ollama", items=["llama3.1:8b"], runner=run, which=which_for(tools))
    assert run.clears() == []


def test_parse_ollama_list_and_sizes():
    out = ("NAME               ID              SIZE      MODIFIED\n"
           "qwen2.5vl:3b       fb90415cde1e    3.2 GB    9 hours ago\n"
           "llama3.1:8b        46e0c10c039e    4.9 GB    3 weeks ago\n")
    items = dev_caches._ollama_items(out)
    assert [(i.name, i.size) for i in items] == [("qwen2.5vl:3b", 3_200_000_000), ("llama3.1:8b", 4_900_000_000)]
    assert dev_caches.parse_size("1.3kB") == 1300 and dev_caches.parse_size("0B") == 0
    assert dev_caches._docker_df("TYPE TOTAL\nImages          5         2         4.5GB     3.2GB (71%)\n"
                                 "Build Cache     3         0         200MB     200MB\n") == (4_700_000_000, 3_400_000_000)


# ------------------------------------------------------------------ Hugging Face
@pytest.fixture
def hub(ctx, tmp_path, monkeypatch):
    h = ctx.home / ".cache" / "huggingface" / "hub"
    put(h / "models--org--small" / "blobs", 2, 500)
    put(h / "models--org--big" / "blobs", 4, 1000)
    put(h / "datasets--org--d", 1)
    outside = put(tmp_path / "outside-models", 2)
    _winapi.CreateJunction(str(outside), str(h / "models--link--x"))
    other = put(tmp_path / "envhf" / "hub" / "models--env--model", 1)
    monkeypatch.setenv("HF_HOME", str(tmp_path / "envhf"))      # ignored in the sandbox
    monkeypatch.setenv("HF_HUB_CACHE", str(other.parent))
    return h


def test_hf_items_stay_inside_hub(ctx, hub):
    c = by_tool(dev_caches.find(ctx, runner=Recorder(ctx), which=lambda n: None))["huggingface"][0]
    assert c.available and Path(c.path) == hub
    assert [i.name for i in c.items] == ["models--org--big", "models--org--small"]     # no link, no dataset, no env
    assert dev_caches.commands_for("huggingface", items=["models--org--big"], caches=[c]) == []
    for bad in ("models--link--x", ".", "..", "models--org--big/../..", "hub", "models--env--model"):
        with pytest.raises(ValueError):
            dev_caches.clear(ctx, None, "huggingface", items=[bad], runner=Recorder(ctx), which=lambda n: None)
    assert (hub / "models--link--x").exists() and (hub.parent / "hub").is_dir()


def test_hf_recheck_refuses_link_and_hub_itself(hub):
    assert dev_caches._hf_check(hub, "models--link--x") is not None
    assert dev_caches._hf_check(hub, "models--org--big") is None
    assert dev_caches._hf_check(hub, "..") is not None and dev_caches._hf_check(hub, "") is not None


def test_hf_to_recycle_bin(ctx, conn, hub):
    res = dev_caches.clear(ctx, conn, "huggingface", items=["models--org--small"], runner=Recorder(ctx),
                           which=lambda n: None)
    assert res.ok and res.bytes_freed == 1000 and "Recycle Bin" in res.message
    assert not (hub / "models--org--small").exists() and (hub / "models--org--big").exists()
    row = conn.execute("SELECT label FROM batches ORDER BY id DESC LIMIT 1").fetchone()
    assert row["label"] == "Hugging Face models"
    assert audit.read(ctx, "cache_clear")[-1]["tool"] == "huggingface"


def test_hf_too_big_needs_confirm_permanent(ctx, conn, hub, monkeypatch):
    monkeypatch.setattr(recyclebin, "capacity", lambda d="C:": recyclebin.BinCapacity(1500, 0, False, "test"))
    asked = []
    res = dev_caches.clear(ctx, conn, "huggingface", items=["models--org--big"], runner=Recorder(ctx),
                           which=lambda n: None, confirm_permanent=lambda b: asked.append(b) or False)
    assert asked == [4000] and res.bytes_freed == 0 and (hub / "models--org--big").exists()
    res = dev_caches.clear(ctx, conn, "huggingface", items=["models--org--big"], runner=Recorder(ctx),
                           which=lambda n: None, confirm_permanent=lambda b: True)
    assert res.bytes_freed == 4000 and "permanently" in res.message and not (hub / "models--org--big").exists()
    res = dev_caches.clear(ctx, conn, "huggingface", items=["models--org--small"], runner=Recorder(ctx),
                           which=lambda n: None, confirm_permanent=lambda b: pytest.fail("fits: no question"))
    assert res.ok and "Recycle Bin" in res.message


# ------------------------------------------------------------------ never a real program in the sandbox
def test_sandbox_default_runner_never_executes(ctx, conn, tools, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a real program was started")
    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setattr(dev_caches, "_real_run", boom)
    found = by_tool(dev_caches.find(ctx))
    assert found["npm"][0].available and Path(found["npm"][0].command[0]).parent == ctx.home / ".sandbox_tools"
    res = dev_caches.clear(ctx, conn, "npm")
    assert res.ok and res.bytes_freed == 8000
    assert dev_caches.clear(ctx, conn, "docker", options={"all": True}).ok
    write(ctx, {})
    assert not any(c.available for c in dev_caches.find(ctx) if c.tool not in ("gradle", "huggingface"))


def test_real_runner_is_fixed_argv_no_shell_no_window(monkeypatch):
    seen = {}

    class P:
        returncode, stdout, stderr = 0, "out", "err"

    monkeypatch.setattr(subprocess, "run", lambda argv, **k: seen.update(argv=argv, **k) or P())
    assert dev_caches._real_run(["npm", "config", "get", "cache"], 10) == (0, "outerr")
    assert seen["shell"] is False and seen["timeout"] == 10
    assert seen["creationflags"] == subprocess.CREATE_NO_WINDOW and isinstance(seen["argv"], list)
    assert dev_caches._real_run("npm cache clean --force", 10)[0] == 2      # a string is refused
    assert dev_caches._real_run([], 10)[0] == 2
