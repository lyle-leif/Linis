"""Desktop app bridge for big hidden files (PRD S26).

Sandbox only: a fake machine (``.sandbox_system.json``), a recording runner, and
subprocess patched to fail, so no real powercfg / dism / diskpart / wsl ever runs.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time

import pytest

from linis.core import hidden_files as hf
from linis.gui.api import Api

GB = 1024**3


class Runner:
    """Records argv instead of running anything."""

    def __init__(self, gate: threading.Event | None = None):
        self.calls: list[list[str]] = []
        self.gate = gate

    def __call__(self, argv, tick):
        self.calls.append(list(argv))
        tick(0.5)
        if self.gate is not None:
            self.gate.wait(20)
        return 0, f"out of {argv[0]}"


def machine(ctx, **cfg):
    base = {"hiberfil": 10 * GB, "pagefile": 9 * GB, "hibernate": "full", "free": 80 * GB, "ram": 16 * GB,
            "distros": [{"name": "Ubuntu", "base": "wsl/ubuntu", "version": 2}], "sparse": True,
            "update_downloads": 900 * 1024**2}
    base.update(cfg)
    (ctx.home / ".sandbox_system.json").write_text(json.dumps(base), encoding="utf-8")
    disk = ctx.home / "wsl" / "ubuntu" / "ext4.vhdx"
    disk.parent.mkdir(parents=True, exist_ok=True)
    disk.write_bytes(b"\0" * 4096)
    return hf.Env.sandbox(ctx)


@pytest.fixture(autouse=True)
def no_real_commands(ctx, monkeypatch):
    def boom(*a, **k):
        raise AssertionError(f"a real command tried to run: {a[:1]}")
    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setattr(subprocess, "run", boom)


@pytest.fixture
def make_api(ctx):
    made: list[Api] = []

    def make(env=None, **kw):
        a = Api(ctx, opener=lambda t: None, hidden_kwargs={"env": env or machine(ctx), **kw})
        made.append(a)
        return a
    yield make
    for a in made:
        if a._hr_thread is not None:
            a._hr_thread.join(20)
        a.close()


def wait_done(api: Api, timeout: float = 20) -> dict:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        p = api.hidden_progress()
        if not p["running"]:
            return p
        time.sleep(0.05)
    raise AssertionError("never finished")


def test_list_shape(make_api):
    api = make_api()
    r = api.hidden_list()
    assert "error" not in r, r
    keys = [i["key"] for i in r["items"]]
    assert {"hibernation", "pagefile", "vhdx:ubuntu", "update_downloads", "component_store"} <= set(keys)
    hib = next(i for i in r["items"] if i["key"] == "hibernation")
    assert hib["size"] == 10 * GB and {a["id"] for a in hib["actions"]} == {"hibernate_off", "hibernate_reduced"}
    for a in hib["actions"]:
        assert {"id", "label", "command", "frees_estimate", "admin", "undo", "needs_free", "stoppable",
                "options", "blocked"} <= set(a)
    page = next(i for i in r["items"] if i["key"] == "pagefile")
    assert page["actions"] == []
    ubuntu = next(i for i in r["items"] if i["key"] == "vhdx:ubuntu")
    assert set(ubuntu["actions"][0]["options"]) == {"trim", "sparse"}
    assert r["total"] == hf.total_known(hf.find(api._ctx, api._hidden_env()))
    assert r["preflight"] == {"ok": True, "warning": None, "block": None}
    assert r["running"] is False
    json.dumps(r)                                    # plain JSON for the page


@pytest.mark.parametrize("key,action,options", [
    ("nope", "hibernate_off", None),                        # unknown key
    ("hibernation", "rm_rf", None),                         # unknown action
    ("hibernation", "hibernate_on", None),                  # not valid in this state (full)
    ("vhdx:ubuntu", "compact_vhdx", {"resetbase": True}),   # unknown option
    ("vhdx:ubuntu", "compact_vhdx", "trim"),                # options must be a dict
    ("C:\\hiberfil.sys", "hibernate_off", None),            # a path is never a key
    ("pagefile", "hibernate_off", None),                    # the page file has no actions
    (None, "hibernate_off", None),
])
def test_run_validates_before_anything_runs(make_api, ctx, key, action, options):
    runner, calls = Runner(), []
    api = make_api(runner=runner, elevate=lambda job: calls.append(job) or 0)
    r = api.hidden_run(key, action, options)
    assert "error" in r and "Nothing was changed" in r["error"]
    assert runner.calls == [] and calls == []
    assert api.hidden_progress()["running"] is False


def test_vhdx_path_as_key_refused(make_api, ctx):
    runner = Runner()
    api = make_api(runner=runner)
    path = str(ctx.home / "wsl" / "ubuntu" / "ext4.vhdx")
    assert "error" in api.hidden_run(path, "compact_vhdx")
    assert "error" in api.hidden_run("vhdx:" + path, "compact_vhdx")
    assert runner.calls == []


def test_run_reaches_done_with_result(make_api, conn):
    runner = Runner()
    api = make_api(runner=runner)
    r = api.hidden_run("hibernation", "hibernate_off")
    assert r == {"started": True, "command": "powercfg /h off", "key": "hibernation", "action": "hibernate_off"}
    p = wait_done(api)
    assert p["done"] and p["error"] is None and p["action"] == "hibernate_off"
    res = p["result"]
    assert res["ok"] is True and res["message"]
    assert {"size_before", "size_after", "freed", "free_after", "output_tail"} <= set(res)
    assert "powercfg /h off" in res["output_tail"]
    assert runner.calls == [["powercfg", "/h", "off"]]


def test_compact_with_options_shows_and_runs_them(make_api):
    runner = Runner()
    api = make_api(runner=runner)
    r = api.hidden_run("vhdx:ubuntu", "compact_vhdx", {"trim": True, "sparse": False})
    assert "error" not in r, r
    assert "fstrim" in r["command"] and "set-sparse" not in r["command"]
    p = wait_done(api)
    assert p["result"]["ok"], p
    firsts = [c[:3] for c in runner.calls]
    assert ["wsl", "-d", "Ubuntu"] in firsts and any(c[0] == "diskpart" for c in runner.calls)


def test_in_use_disk_refused(make_api, ctx):
    runner = Runner()
    api = make_api(env=machine(ctx, running=["Ubuntu"]), runner=runner)
    row = next(i for i in api.hidden_list()["items"] if i["key"] == "vhdx:ubuntu")
    assert row["in_use"] == "WSL is running Ubuntu"
    r = api.hidden_run("vhdx:ubuntu", "compact_vhdx")
    assert "WSL is running Ubuntu" in r["error"] and runner.calls == []


def test_busy_refusal(make_api):
    gate = threading.Event()
    runner = Runner(gate)
    api = make_api(runner=runner)
    assert api.hidden_run("component_store", "component_cleanup")["started"]
    end = time.monotonic() + 10
    while not runner.calls and time.monotonic() < end:
        time.sleep(0.02)
    p = api.hidden_progress()
    assert p["running"] and p["key"] == "component_store" and p["result"] is None
    r = api.hidden_run("hibernation", "hibernate_off")
    assert "still running" in r["error"]
    assert api.hidden_list()["running"] is True
    gate.set()
    p = wait_done(api)
    assert p["result"]["ok"]
    assert runner.calls == [["dism.exe", "/Online", "/Cleanup-Image", "/StartComponentCleanup"]]


def test_still_running_never_times_out(make_api, monkeypatch):
    from linis.core import system_helper

    gate = threading.Event()
    api = make_api(runner=Runner(gate))
    monkeypatch.setattr(system_helper, "STILL_RUNNING_AFTER", 0)
    api.hidden_run("component_store", "component_cleanup")
    time.sleep(0.3)
    p = api.hidden_progress()
    assert p["running"] and p["still_running"] and p["elapsed"] > 0 and not p["done"]
    gate.set()
    assert wait_done(api)["result"]["ok"]


def test_low_battery_is_an_error(make_api, ctx):
    runner = Runner()
    api = make_api(env=machine(ctx, power={"battery": True, "percent": 20}), runner=runner)
    assert "Battery is at 20%" in (api.hidden_list()["preflight"]["block"] or "")
    r = api.hidden_run("hibernation", "hibernate_off")
    assert "Battery is at 20%" in r["error"] and runner.calls == []


def test_battery_warning_in_list(make_api, ctx):
    api = make_api(env=machine(ctx, power={"battery": True, "percent": 70}))
    pf = api.hidden_list()["preflight"]
    assert pf["ok"] and pf["warning"] and pf["block"] is None


def test_opener_runs_without_elevate(make_api):
    elevated, opened = [], []
    api = make_api(elevate=lambda job: elevated.append(job) or 0, opener=opened.append)
    r = api.hidden_run("update_downloads", "open_storage_settings")
    assert r["started"] and r["command"] == "ms-settings:storagepolicies"
    p = wait_done(api)
    assert p["result"]["ok"] and elevated == []
    assert opened == []                                # the sandbox never opens a real Windows page


def test_admin_declined_is_skipped(make_api):
    api = make_api(elevate=lambda job: 1223)
    api.hidden_run("hibernation", "hibernate_off")
    res = wait_done(api)["result"]
    assert res["ok"] is False and res["skipped"] is True


def test_overview_has_hidden(make_api):
    api = make_api()
    o = api.overview()
    assert "error" not in o, o
    rows = hf.find(api._ctx, api._hidden_env())
    assert o["hidden"] == {"total": hf.total_known(rows), "items": len(rows), "when": o["hidden"]["when"]}
    assert o["hidden"]["total"] >= 10 * GB


def test_overview_hidden_never_fails(make_api, monkeypatch):
    api = make_api()
    monkeypatch.setattr(hf, "find", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    o = api.overview()
    assert "error" not in o and o["hidden"] is None


def test_list_is_cached_and_refreshed_after_an_action(make_api, monkeypatch):
    api = make_api()
    n = {"find": 0}
    real = hf.find

    def counting(*a, **k):
        n["find"] += 1
        return real(*a, **k)
    monkeypatch.setattr(hf, "find", counting)
    api.hidden_list()
    api.hidden_list()
    assert n["find"] == 1
    api.hidden_list(True)
    assert n["find"] == 2
    api.hidden_run("hibernation", "hibernate_off")
    wait_done(api)
    assert api._hl_cache is None
