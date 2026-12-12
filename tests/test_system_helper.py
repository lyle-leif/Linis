"""The admin helper for big hidden files (PRD S26): fake machine, fake runner, never a real command."""

from __future__ import annotations

import dataclasses
import json
import os
import time

import pytest

from linis.core import audit, hidden_files as hf, system_helper as sh

GB = 1024**3


def setup(ctx, **cfg):
    (ctx.home / ".sandbox_system.json").write_text(json.dumps(cfg), encoding="utf-8")
    return hf.Env.sandbox(ctx)


def vhd(ctx, rel, size=1000):
    p = ctx.home / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\0" * size)
    return p


class Runner:
    """Records argv; ``codes`` maps the first word (or full argv tuple) to an exit code."""

    def __init__(self, codes=None, effect=None):
        self.calls, self.codes, self.effect = [], codes or {}, effect

    def __call__(self, argv, tick):
        self.calls.append(list(argv))
        tick(0.5)
        if self.effect:
            self.effect(argv)
        code = self.codes.get(tuple(argv), self.codes.get(argv[0], 0))
        return code, f"out of {argv[0]}"


def go(ctx, env, key, action, options=None, runner=None, **kw):
    runner = runner or Runner()
    res = sh.run(ctx, key, action, options, env=env, runner=runner, **kw)
    return res, runner


# ------------------------------------------------------------------ exact commands
@pytest.mark.parametrize("state,action,argvs", [
    ("full", "hibernate_off", [["powercfg", "/h", "off"]]),
    ("full", "hibernate_reduced", [["powercfg", "/h", "/type", "reduced"]]),
    ("off", "hibernate_reduced", [["powercfg", "/h", "on"], ["powercfg", "/h", "/type", "reduced"]]),
    ("reduced", "hibernate_on", [["powercfg", "/h", "/type", "full"]]),
])
def test_hibernation_argv(ctx, conn, state, action, argvs):
    env = setup(ctx, hiberfil=10 * GB if state != "off" else None, hibernate=state, free=80 * GB)
    res, r = go(ctx, env, "hibernation", action, conn=conn)
    assert r.calls == argvs and res["ok"]


@pytest.mark.parametrize("action,argvs", [
    ("component_cleanup", [["dism.exe", "/Online", "/Cleanup-Image", "/StartComponentCleanup"]]),
    ("reserved_off", [["dism.exe", "/Online", "/Get-ReservedStorageState"],
                      ["dism.exe", "/Online", "/Set-ReservedStorageState", "/State:Disabled"]]),
    ("reserved_on", [["dism.exe", "/Online", "/Get-ReservedStorageState"],
                     ["dism.exe", "/Online", "/Set-ReservedStorageState", "/State:Enabled"]]),
    ("measure_restore_points", [["vssadmin", "list", "shadowstorage"]]),
    ("clear_delivery_opt", [["powershell", "-NoProfile", "-NonInteractive", "-Command",
                             "Delete-DeliveryOptimizationCache -Force"]]),
])
def test_windows_argv(ctx, conn, action, argvs):
    key = {"component_cleanup": "component_store", "reserved_off": "reserved_storage",
           "reserved_on": "reserved_storage", "measure_restore_points": "restore_points",
           "clear_delivery_opt": "delivery_opt"}[action]
    res, r = go(ctx, setup(ctx), key, action, conn=conn)
    assert r.calls == argvs and res["ok"]
    assert not any("/ResetBase" in a for c in r.calls for a in c)


def test_compact_runs_diskpart_with_a_fixed_script_and_measures(ctx, conn):
    p = vhd(ctx, "wsl/ubuntu/ext4.vhdx", 5000)
    env = setup(ctx, distros=[{"name": "Ubuntu", "base": "wsl/ubuntu"}])
    scripts = []

    def effect(argv):
        if argv[0] == "diskpart":
            scripts.append(open(argv[2], encoding="utf-8").read())
            p.write_bytes(b"\0" * 1000)                 # the "compaction"
    res, r = go(ctx, env, "vhdx:ubuntu", "compact_vhdx", runner=Runner(effect=effect), conn=conn)
    assert [c[0] for c in r.calls] == ["diskpart"]
    assert scripts == [f'select vdisk file="{p}"\nattach vdisk readonly\ncompact vdisk\ndetach vdisk\n']
    assert (res["size_before"], res["size_after"], res["ok"]) == (5000, 1000, True)
    assert not list((ctx.data_dir / "jobs").glob("*.txt"))             # script deleted (fix 10)
    assert not list((ctx.data_dir / "jobs").glob("system-*.json")) or \
        all(f.name.endswith(".result.json") for f in (ctx.data_dir / "jobs").glob("system-*.json"))


def test_diskpart_failure_always_detaches(ctx, conn):
    vhd(ctx, "wsl/ubuntu/ext4.vhdx")
    env = setup(ctx, distros=[{"name": "Ubuntu", "base": "wsl/ubuntu"}])
    scripts = []
    calls = {"n": 0}

    def effect(argv):
        if argv[0] == "diskpart":
            scripts.append(open(argv[2], encoding="utf-8").read())
    runner = Runner(effect=effect)
    runner.codes = {}
    orig = runner.__call__

    def fail_first(argv, tick):
        calls["n"] += 1
        code, out = orig(argv, tick)
        return (5 if calls["n"] == 1 else 0), out
    res = sh.run(ctx, "vhdx:ubuntu", "compact_vhdx", env=env, runner=fail_first, conn=conn)
    assert len(scripts) == 2 and scripts[1].endswith("detach vdisk\n") and "compact" not in scripts[1]
    assert res["ok"] is False


def test_success_needs_the_disk_detached(ctx, conn):
    p = vhd(ctx, "wsl/ubuntu/ext4.vhdx")
    env = setup(ctx, distros=[{"name": "Ubuntu", "base": "wsl/ubuntu"}])
    state = {"attached": False}
    env = dataclasses.replace(env, held=lambda path: state["attached"])

    def effect(argv):
        if argv[0] == "diskpart":
            state["attached"] = True                  # pretend it stayed attached
    res = sh.run(ctx, "vhdx:ubuntu", "compact_vhdx", env=env, runner=Runner(effect=effect), conn=conn)
    assert res["ok"] is False and "restart" in res["message"].lower()


def test_trim_and_sparse_options(ctx, conn):
    vhd(ctx, "wsl/ubuntu/ext4.vhdx")
    env = setup(ctx, distros=[{"name": "Ubuntu", "base": "wsl/ubuntu"}], sparse=True)
    res, r = go(ctx, env, "vhdx:ubuntu", "compact_vhdx", {"trim": True, "sparse": True}, conn=conn)
    assert r.calls[0] == ["wsl", "-d", "Ubuntu", "-u", "root", "fstrim", "-av"]
    assert r.calls[1] == ["wsl", "--shutdown"] and r.calls[2][0] == "diskpart"
    assert r.calls[3] == ["wsl", "--manage", "Ubuntu", "--set-sparse", "true"]


def test_small_gain_is_said_plainly(ctx, conn):
    vhd(ctx, "wsl/ubuntu/ext4.vhdx", 5000)
    env = setup(ctx, distros=[{"name": "Ubuntu", "base": "wsl/ubuntu"}])
    res, _ = go(ctx, env, "vhdx:ubuntu", "compact_vhdx", conn=conn)
    assert "under 100 MB" in res["message"]


def test_in_use_is_checked_again_right_before_attach(ctx, conn):
    vhd(ctx, "wsl/ubuntu/ext4.vhdx")
    env = setup(ctx, distros=[{"name": "Ubuntu", "base": "wsl/ubuntu"}])
    running = {"now": set()}
    env = dataclasses.replace(env, run=lambda argv, t=15: (0, "\n".join(running["now"]))
                              if "--running" in argv else (0, ""))

    def effect(argv):
        if argv[:2] == ["wsl", "--shutdown"]:
            running["now"] = {"Ubuntu"}               # someone started it again meanwhile
    res, r = go(ctx, env, "vhdx:ubuntu", "compact_vhdx", {"trim": True}, runner=Runner(effect=effect), conn=conn)
    assert "Not compacted" in res["message"] and not any(c[0] == "diskpart" for c in r.calls)


# ------------------------------------------------------------------ refusals
def test_bad_requests_are_refused_before_anything_runs(ctx, conn):
    vhd(ctx, "wsl/ubuntu/ext4.vhdx")
    env = setup(ctx, hiberfil=10 * GB, distros=[{"name": "Ubuntu", "base": "wsl/ubuntu"}])
    r = Runner()
    for key, action, opts in [("hibernation", "format_c", None), (str(ctx.home / "x.vhdx"), "compact_vhdx", None),
                              ("vhdx:nope", "compact_vhdx", None), ("vhdx:ubuntu", "compact_vhdx", {"evil": True}),
                              ("pagefile", "hibernate_off", None)]:
        with pytest.raises(ValueError):
            sh.run(ctx, key, action, opts, env=env, runner=r, conn=conn)
    assert r.calls == []


def test_helper_rejects_tampered_jobs(ctx):
    jd = ctx.data_dir / "jobs"
    jd.mkdir(parents=True, exist_ok=True)
    base = {"kind": "system", "version": 1, "sandbox": str(ctx.home), "key": "hibernation", "options": {}}
    for i, job in enumerate([{**base, "action": "delete_everything"}, {**base, "action": "hibernate_off", "kind": "x"},
                             {**base, "action": "hibernate_off", "sandbox": None}]):
        f = jd / f"system-bad{i}.json"
        f.write_text(json.dumps(job))
        assert sh.main([str(f)], ctx=ctx, runner=Runner(), awake=lambda on: None) == 2
    outside = ctx.home / "system-x.json"
    outside.write_text(json.dumps({**base, "action": "hibernate_off"}))
    assert sh.main([str(outside)], ctx=ctx, runner=Runner(), awake=lambda on: None) == 2


def test_helper_never_trusts_a_path_in_the_job(ctx):
    victim = vhd(ctx, "Downloads/other.vhdx")
    vhd(ctx, "wsl/ubuntu/ext4.vhdx")
    setup(ctx, distros=[{"name": "Ubuntu", "base": "wsl/ubuntu"}])
    jd = ctx.data_dir / "jobs"
    jd.mkdir(parents=True, exist_ok=True)
    f = jd / "system-1.json"
    f.write_text(json.dumps({"kind": "system", "version": 1, "sandbox": str(ctx.home), "key": "vhdx:ubuntu",
                             "action": "compact_vhdx", "options": {}, "path": str(victim)}))
    r = Runner(effect=lambda argv: scripts.append(open(argv[2]).read()) if argv[0] == "diskpart" else None)
    scripts: list[str] = []
    sh.main([str(f)], ctx=ctx, runner=r, awake=lambda on: None)
    assert scripts and str(victim) not in scripts[0]


def test_paths_unsafe_for_a_script_are_refused(tmp_path):
    assert sh._safe_vhdx_path(str(tmp_path / 'a"b.vhdx'))
    assert sh._safe_vhdx_path(str(tmp_path / "a.txt"))
    ok = tmp_path / "ok.vhdx"
    ok.write_bytes(b"x")
    assert sh._safe_vhdx_path(str(ok)) is None


def test_declined_prompt_is_skipped(ctx, conn):
    env = setup(ctx, hiberfil=10 * GB)
    res = sh.run(ctx, "hibernation", "hibernate_off", env=env, elevate=lambda job: sh.DECLINED, conn=conn)
    assert res["skipped"] and "declined" in res["message"]
    assert not list((ctx.data_dir / "jobs").glob("system-*.json"))


def test_low_battery_blocks(ctx, conn):
    env = setup(ctx, hiberfil=10 * GB, power={"battery": True, "percent": 12})
    with pytest.raises(ValueError, match="Battery is at 12%"):
        go(ctx, env, "hibernation", "hibernate_off", conn=conn)


# ------------------------------------------------------------------ long runs, awake, housekeeping, records
def test_progress_says_still_running_and_nothing_is_killed(ctx, conn, monkeypatch):
    monkeypatch.setattr(sh, "STILL_RUNNING_AFTER", 0)
    seen = []

    def slow(argv, tick):
        for _ in range(3):
            tick(1.0)
            time.sleep(0.4)
        return 0, "done"
    env = setup(ctx)
    res = sh.run(ctx, "component_store", "component_cleanup", env=env, runner=slow, on_progress=seen.append,
                 conn=conn)
    assert res["ok"] and any(p.get("still_running") for p in seen)
    assert any("can't be stopped" in p.get("phase", "") for p in seen)


def test_helper_keeps_the_laptop_awake(ctx):
    setup(ctx)
    jd = ctx.data_dir / "jobs"
    jd.mkdir(parents=True, exist_ok=True)
    f = jd / "system-2.json"
    f.write_text(json.dumps({"kind": "system", "version": 1, "sandbox": str(ctx.home), "key": "component_store",
                             "action": "component_cleanup", "options": {}}))
    calls = []
    assert sh.main([str(f)], ctx=ctx, runner=Runner(), awake=calls.append) == 0
    assert calls == [True, False]


def test_old_results_are_pruned(ctx):
    jd = ctx.data_dir / "jobs"
    jd.mkdir(parents=True, exist_ok=True)
    old, new = jd / "system-a.result.json", jd / "system-b.result.json"
    old.write_text("{}")
    new.write_text("{}")
    t = time.time() - 31 * 86400
    os.utime(old, (t, t))
    assert sh.prune(ctx) == 1 and not old.exists() and new.exists()


def test_audit_history_and_output_tail(ctx, conn):
    env = setup(ctx, hiberfil=10 * GB)
    long_out = Runner()
    res, _ = go(ctx, env, "hibernation", "hibernate_off", runner=long_out, conn=conn)
    acts = [e["action"] for e in audit.read(ctx)]
    assert {"system_start", "system_cmd", "system_done"} <= set(acts)
    b = conn.execute("SELECT status, label, file_count FROM batches ORDER BY id DESC").fetchone()
    assert (b["status"], b["label"], b["file_count"]) == ("info", "Hibernation turned off", 0)
    from linis.core import cleanup
    assert cleanup.last_undoable_batch(conn) is None                # nothing to undo
    assert len(res["output_tail"]) <= sh.TAIL


def test_openers_and_wsl_shutdown_need_no_admin(ctx, conn):
    vhd(ctx, "wsl/ubuntu/ext4.vhdx")
    env = setup(ctx, update_downloads=10, distros=[{"name": "Ubuntu", "base": "wsl/ubuntu"}], running=["Ubuntu"])
    r = Runner()
    res = sh.run(ctx, "update_downloads", "open_storage_settings", env=env, runner=r,
                 elevate=lambda job: pytest.fail("elevated"), conn=conn)
    assert res["ok"] and r.calls == []
    res = sh.run(ctx, "vhdx:ubuntu", "wsl_shutdown", env=env, runner=r,
                 elevate=lambda job: pytest.fail("elevated"), conn=conn)
    assert res["ok"] and r.calls == [["wsl", "--shutdown"]]


def test_sandbox_default_runner_runs_nothing(ctx, conn, monkeypatch):
    import subprocess

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("ran a real command"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("ran a real command"))
    setup(ctx, hiberfil=10 * GB)
    res = sh.run(ctx, "hibernation", "hibernate_off", conn=conn)
    assert res["ok"] and "sandbox" in res["output_tail"]


def test_gui_main_routes_system_helper(monkeypatch):
    from linis.gui import __main__ as gm

    seen = []
    monkeypatch.setattr(sh, "main", lambda argv: seen.append(argv) or 0)
    assert gm.main(["--system-helper", "C:\\x\\job.json"]) == 0
    assert seen == [["C:\\x\\job.json"]]
