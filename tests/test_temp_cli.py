"""``linis temp`` and ``linis caches`` (sandbox, fake files, fake tools only)."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from linis.cli.main import app
from linis.core import audit, db, dev_caches, temp_clean
from linis.devtools.sandbox import set_times

DAY = 86400


def age(p: Path, days: float) -> None:
    t = time.time() - days * DAY
    items = [p] if p.is_file() else [*sorted(p.rglob("*"), reverse=True), p]
    for x in items:
        set_times(x, created=t, modified=t)


def mk(root: Path, rel: str, size: int = 5000, days: float = 40) -> Path:
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"x" * size)
    age(f, days)
    return f


@pytest.fixture
def temp(ctx) -> Path:
    t = temp_clean.user_temp(ctx)
    for x in t.iterdir():
        x.unlink() if x.is_file() else None
    mk(t, "oldjunk/a.bin", days=40)
    mk(t, "oldjunk/sub/b.bin", days=40)
    age(t / "oldjunk", 40)
    mk(t, "twodays/c.bin", days=2)
    age(t / "twodays", 2)
    mk(t, "fresh.tmp", days=0)
    return t


def run(ctx, *args, input: str | None = None):
    return CliRunner().invoke(app, ["--sandbox", str(ctx.home), *args], input=input)


# ------------------------------------------------------------------ linis temp
def test_temp_shows_plan_and_changes_nothing(ctx, temp):
    r = run(ctx, "temp", "--days", "7")
    assert r.exit_code == 0, r.output
    assert "Old enough to go" in r.output and "Biggest sources" in r.output and "oldjunk" in r.output
    assert "Nothing was changed." in r.output and "older than 7 days" in r.output
    assert (temp / "oldjunk/a.bin").exists() and (temp / "twodays").exists() and (temp / "fresh.tmp").exists()
    assert temp_clean.load(ctx) is not None


def test_temp_rejects_bad_days(ctx, temp):
    assert run(ctx, "temp", "--days", "5").exit_code == 2
    assert run(ctx, "temp", "--days", "3", "--all-not-in-use").exit_code == 2


def test_temp_clean_no_deletes_nothing(ctx, temp):
    r = run(ctx, "temp", "clean", "--days", "7", input="n\n")
    assert r.exit_code == 0, r.output
    assert "permanently? This can't be undone." in r.output and "Nothing was changed" in r.output
    assert (temp / "oldjunk/a.bin").exists()


def test_temp_clean_yes_deletes_only_old(ctx, temp):
    r = run(ctx, "temp", "clean", "--days", "7", input="y\n")
    assert r.exit_code == 0, r.output
    assert not (temp / "oldjunk").exists()
    assert (temp / "twodays/c.bin").exists() and (temp / "fresh.tmp").exists()
    assert "for good" in r.output
    assert audit.read(ctx, "temp_clean_done")


def test_temp_clean_days_1(ctx, temp):
    r = run(ctx, "temp", "clean", "--days", "1", input="y\n")
    assert r.exit_code == 0, r.output
    assert not (temp / "oldjunk").exists() and not (temp / "twodays").exists() and (temp / "fresh.tmp").exists()


def test_temp_clean_exclude(ctx, temp):
    r = run(ctx, "temp", "clean", "--days", "1", "--exclude", str(temp / "oldjunk"), input="y\n")
    assert r.exit_code == 0, r.output
    assert "Excluded" in r.output
    assert (temp / "oldjunk/a.bin").exists() and not (temp / "twodays").exists()
    # excluding a file inside an item keeps the whole item
    r = run(ctx, "temp", "clean", "--days", "7", "--exclude", str(temp / "oldjunk" / "sub" / "b.bin"), input="y\n")
    assert (temp / "oldjunk/sub/b.bin").exists()


def test_temp_clean_recycle(ctx, temp):
    r = run(ctx, "temp", "clean", "--days", "7", "--recycle", input="y\n")
    assert r.exit_code == 0, r.output
    assert "to the Recycle Bin?" in r.output and "Recycle Bin" in r.output
    assert not (temp / "oldjunk").exists()


def test_temp_clean_recycle_overflow_asks(ctx, temp, monkeypatch):
    from linis.core import recyclebin

    monkeypatch.setattr(recyclebin, "capacity", lambda d="C:": recyclebin.BinCapacity(100, 0, False, "test"))
    r = run(ctx, "temp", "clean", "--days", "7", "--recycle", input="y\nn\n")
    assert r.exit_code == 0, r.output
    assert "doesn't fit in the Recycle Bin. Delete that part permanently?" in r.output
    assert (temp / "oldjunk/a.bin").exists() and "Nothing was deleted" in r.output


def test_temp_set_and_never(ctx, conn, temp):
    assert run(ctx, "temp", "--set", "older_days=3").exit_code == 0
    assert run(ctx, "temp", "--set", "destination=recycle", "--set", "windows=on").exit_code == 0
    r = run(ctx, "temp", "--set", "auto=weekly")
    assert r.exit_code == 0, r.output
    r = run(ctx, "temp", "--set", f"never={temp / 'oldjunk'}")
    assert r.exit_code == 0, r.output
    s = temp_clean.settings(db.open_db(ctx))
    assert s["older_days"] == 3 and s["destination"] == "recycle" and s["windows"] and s["auto"] == "weekly"
    assert s["never"] == [str(temp / "oldjunk")]
    assert run(ctx, "temp", "--set", "older_days=5").exit_code == 2
    assert run(ctx, "temp", "--set", "bogus=1").exit_code == 2
    assert run(ctx, "temp", "--set", "auto=off").exit_code == 0
    r = run(ctx, "temp", "never", "add", str(temp / "twodays"))
    assert r.exit_code == 0
    r = run(ctx, "temp", "never", "list")
    assert "oldjunk" in r.output and "twodays" in r.output
    r = run(ctx, "temp", "never", "remove", str(temp / "twodays"))
    assert "twodays" not in run(ctx, "temp", "never", "list").output
    # the never folder is left alone by a clean
    r = run(ctx, "temp", "clean", "--days", "1", input="y\n")
    assert (temp / "oldjunk/a.bin").exists() and not (temp / "twodays").exists()


# ------------------------------------------------------------------ linis caches
@pytest.fixture
def tools(ctx):
    cache = ctx.home / "AppData/Local/npm-cache"
    cache.mkdir(parents=True)
    (cache / "blob").write_bytes(b"x" * 3000)
    data = {"npm": {"cache": "AppData/Local/npm-cache"},
            "docker": {"images": 1000, "containers": 10, "volumes": 100, "build_cache": 20},
            "ollama": {"models": [{"name": "llama3.1:8b", "size": 4_900_000_000, "modified": "3 weeks ago"}]}}
    (ctx.home / dev_caches.SANDBOX_FILE).write_text(json.dumps(data))
    return cache


def test_caches_table(ctx, tools):
    r = run(ctx, "caches")
    assert r.exit_code == 0, r.output
    assert "npm cache" in r.output and "npm cache clean --force" in r.output and "llama3.1:8b" in r.output
    assert "not found" in r.output and "Nothing was changed" in r.output
    assert (tools / "blob").exists()


def test_caches_clear_asks_and_no_does_nothing(ctx, tools):
    r = run(ctx, "caches", "clear", "npm", input="n\n")
    assert r.exit_code == 0, r.output
    assert "cache clean --force" in r.output and "Cancelled" in r.output and (tools / "blob").exists()


def test_caches_clear_yes_in_sandbox(ctx, tools):
    r = run(ctx, "caches", "clear", "npm", input="y\n")
    assert r.exit_code == 0, r.output
    assert "Cleared the npm cache" in r.output and not (tools / "blob").exists()


def test_caches_clear_with_patched_default_runner(ctx, tools, monkeypatch):
    calls = []
    inner = dev_caches._fake_runner(ctx)

    def fake_default(c):
        return lambda argv, t: calls.append(list(argv)) or inner(argv, t)
    monkeypatch.setattr(dev_caches, "_default_runner", fake_default)
    r = run(ctx, "caches", "clear", "docker", "--all", input="y\n")
    assert r.exit_code == 0, r.output
    assert "system prune -a --volumes -f" in r.output
    assert [a[1:] for a in calls if "prune" in a] == [["system", "prune", "-a", "--volumes", "-f"]]
    calls.clear()
    r = run(ctx, "caches", "clear", "ollama", "llama3", input="y\n")
    assert "Not an installed Ollama model" in r.output and "llama3.1:8b" in r.output
    assert not [a for a in calls if "rm" in a]
    r = run(ctx, "caches", "clear", "ollama", "llama3.1:8b", input="y\n")
    assert [a[1:] for a in calls if "rm" in a] == [["rm", "llama3.1:8b"]]
    assert "Removed 1 Ollama model" in r.output


def test_caches_clear_unknown_tool(ctx, tools):
    assert run(ctx, "caches", "clear", "rm -rf").exit_code == 2
    r = run(ctx, "caches", "clear", "npm", "--all", input="y\n")
    assert "Unknown option" in r.output and (tools / "blob").exists()
