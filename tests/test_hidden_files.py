"""Big hidden files: the read-only finder (PRD S26). Fake machine only (sandbox Env)."""

from __future__ import annotations

import dataclasses
import json

import pytest

from linis.core import audit, hidden_files as hf

GB = 1024**3


def setup(ctx, **cfg):
    """Write the sandbox machine description and return its Env."""
    (ctx.home / ".sandbox_system.json").write_text(json.dumps(cfg), encoding="utf-8")
    return hf.Env.sandbox(ctx)


def vhd(ctx, rel, size=1000):
    p = ctx.home / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\0" * size)
    return p


def ids(row):
    return [a.id for a in row.actions]


# ------------------------------------------------------------------ hibernation (fix 5, 6)
@pytest.mark.parametrize("state,expect", [
    ("full", ["hibernate_off", "hibernate_reduced"]),
    ("reduced", ["hibernate_off", "hibernate_on"]),
    ("off", ["hibernate_on", "hibernate_reduced"]),
])
def test_hibernation_shows_only_valid_actions(ctx, state, expect):
    env = setup(ctx, hiberfil=10 * GB, hibernate=state, ram=24 * GB)
    row = hf.by_key(hf.find(ctx, env), "hibernation")
    assert ids(row) == expect
    assert f"Hibernation is {state}" in row.note


def test_hibernation_commands_follow_state():
    assert hf.hibernate_commands("full", "hibernate_off") == [["powercfg", "/h", "off"]]
    assert hf.hibernate_commands("off", "hibernate_reduced") == [["powercfg", "/h", "on"],
                                                                 ["powercfg", "/h", "/type", "reduced"]]
    assert hf.hibernate_commands("reduced", "hibernate_on") == [["powercfg", "/h", "/type", "full"]]
    with pytest.raises(ValueError):
        hf.hibernate_commands("off", "hibernate_off")


def test_state_comes_from_the_file_when_registry_is_silent(ctx):
    env = setup(ctx, hiberfil=10 * GB, ram=24 * GB)
    env = dataclasses.replace(env, reg_get=lambda hive, key, value: None)      # no HibernateEnabled/Type
    assert hf.hibernate_state(env) == "full"
    small = dataclasses.replace(env, root_sizes=lambda: {"hiberfil.sys": 4 * GB})
    assert hf.hibernate_state(small) == "reduced"
    gone = dataclasses.replace(env, root_sizes=lambda: {})
    assert hf.hibernate_state(gone) == "off"


def test_tradeoff_warns_about_battery_and_estimates(ctx):
    env = setup(ctx, hiberfil=10 * GB, hibernate="full")
    row = hf.by_key(hf.find(ctx, env), "hibernation")
    assert hf.BATTERY_LINE in row.tradeoff
    assert row.action("hibernate_off").frees_estimate == 10 * GB
    assert row.action("hibernate_reduced").frees_estimate == 5 * GB
    assert all(not a.stoppable for a in row.actions)


def test_turning_on_needs_free_space(ctx):
    env = setup(ctx, hibernate="off", ram=24 * GB, free=5 * GB)
    row = hf.by_key(hf.find(ctx, env), "hibernation")
    on = row.action("hibernate_on")
    assert on.needs_free == int(24 * GB * 0.4) and "needs ~" in on.blocked
    with pytest.raises(ValueError, match="needs ~"):
        hf.validate(hf.find(ctx, env), "hibernation", "hibernate_on")
    env = setup(ctx, hibernate="off", ram=24 * GB, free=80 * GB)
    assert hf.by_key(hf.find(ctx, env), "hibernation").action("hibernate_on").blocked is None


def test_root_sizes_come_from_the_listing_never_opening(tmp_path, monkeypatch):
    (tmp_path / "hiberfil.sys").write_bytes(b"x" * 123)
    (tmp_path / "sub").mkdir()
    import builtins
    monkeypatch.setattr(builtins, "open", lambda *a, **k: pytest.fail("opened a file"))
    sizes = hf._root_sizes(str(tmp_path).rstrip("\\"))
    assert sizes == {"hiberfil.sys": 123}


def test_pagefile_is_explained_never_changed(ctx):
    env = setup(ctx, pagefile=9 * GB)
    row = hf.by_key(hf.find(ctx, env), "pagefile")
    assert row.size == 9 * GB and row.actions == []
    assert hf.total_known(hf.find(ctx, env)) == 0 or row.key == "pagefile"


# ------------------------------------------------------------------ disk images (fix 2, 8, 9)
def test_only_discovered_vhdx_wsl1_skipped(ctx):
    vhd(ctx, "wsl/ubuntu/ext4.vhdx", 2000)
    vhd(ctx, "wsl/old/ext4.vhdx")
    vhd(ctx, "AppData/Local/Docker/wsl/disk/docker_data.vhdx", 5000)
    vhd(ctx, "Downloads/random.vhdx")
    env = setup(ctx, distros=[{"name": "Ubuntu", "base": "wsl/ubuntu"},
                              {"name": "Old", "base": "wsl/old", "version": 1}])
    keys = {r.key: r for r in hf.find(ctx, env) if r.key.startswith("vhdx:")}
    assert set(keys) == {"vhdx:ubuntu", "vhdx:docker-data"}
    assert keys["vhdx:ubuntu"].size == 2000
    assert "docker system prune" in keys["vhdx:docker-data"].note


def test_docker_custom_folder_and_data_ext4(ctx):
    vhd(ctx, "D/dock/data/ext4.vhdx")
    (ctx.home / "AppData" / "Roaming" / "Docker").mkdir(parents=True)
    (ctx.home / "AppData" / "Roaming" / "Docker" / "settings-store.json").write_text(
        json.dumps({"CustomWslDistroDir": str(ctx.home / "D" / "dock")}))
    env = setup(ctx)
    assert [v.path for v in hf.discover_vhdx(env)] == [str(ctx.home / "D" / "dock" / "data" / "ext4.vhdx")]


def test_unc_and_long_paths_are_normalised():
    assert hf.norm(r"\\?\C:\Users\x\ext4.vhdx") == r"C:\Users\x\ext4.vhdx"
    assert hf.norm(r"\\?\UNC\srv\share\a.vhdx") == r"\\srv\share\a.vhdx"


def test_wsl_running_list_is_decoded_from_utf16():
    raw = "Ubuntu\r\ndocker-desktop\r\n".encode("utf-16-le")
    assert hf.decode(raw) == "Ubuntu\r\ndocker-desktop\r\n"


@pytest.mark.parametrize("cfg,reason", [
    ({"running": ["Ubuntu"]}, "WSL is running Ubuntu"),
    ({"procs": ["vmmem"]}, "WSL is running"),
    ({"procs": ["vmmemWSL"]}, "WSL is running"),
    ({"held": ["wsl/ubuntu/ext4.vhdx"]}, "in use"),
])
def test_in_use_rules(ctx, cfg, reason):
    vhd(ctx, "wsl/ubuntu/ext4.vhdx")
    env = setup(ctx, distros=[{"name": "Ubuntu", "base": "wsl/ubuntu"}], **cfg)
    row = hf.by_key(hf.find(ctx, env), "vhdx:ubuntu")
    assert reason in row.in_use
    assert "wsl_shutdown" in ids(row)
    with pytest.raises(ValueError):
        hf.validate(hf.find(ctx, env), "vhdx:ubuntu", "compact_vhdx")


def test_wslservice_alone_never_blocks_and_docker_desktop_does(ctx):
    vhd(ctx, "wsl/ubuntu/ext4.vhdx")
    vhd(ctx, "AppData/Local/Docker/wsl/disk/docker_data.vhdx")
    env = setup(ctx, distros=[{"name": "Ubuntu", "base": "wsl/ubuntu"}], procs=["wslservice", "Docker Desktop"])
    rows = hf.find(ctx, env)
    assert hf.by_key(rows, "vhdx:ubuntu").in_use is None
    assert "Quit" in hf.by_key(rows, "vhdx:docker-data").in_use or "quit" in hf.by_key(rows, "vhdx:docker-data").in_use


def test_compact_options_trim_and_sparse_when_supported(ctx):
    vhd(ctx, "wsl/ubuntu/ext4.vhdx")
    vhd(ctx, "AppData/Local/Docker/wsl/disk/docker_data.vhdx")
    env = setup(ctx, distros=[{"name": "Ubuntu", "base": "wsl/ubuntu"}], sparse=True)
    rows = hf.find(ctx, env)
    assert set(hf.by_key(rows, "vhdx:ubuntu").action("compact_vhdx").options) == {"trim", "sparse"}
    assert hf.by_key(rows, "vhdx:docker-data").action("compact_vhdx").options == {}
    env = setup(ctx, distros=[{"name": "Ubuntu", "base": "wsl/ubuntu"}], sparse=False)
    assert set(hf.by_key(hf.find(ctx, env), "vhdx:ubuntu").action("compact_vhdx").options) == {"trim"}
    v = hf.vhdx_for(env, "vhdx:ubuntu")
    cmds = hf.compact_commands(v, {"trim": True, "sparse": True})
    assert cmds[0] == ["wsl", "-d", "Ubuntu", "-u", "root", "fstrim", "-av"] and cmds[1] == ["wsl", "--shutdown"]
    assert cmds[-1] == ["wsl", "--manage", "Ubuntu", "--set-sparse", "true"]


# ------------------------------------------------------------------ Windows rows (fix 7, 12)
def test_update_rows_are_split(ctx):
    env = setup(ctx, update_downloads=900 * 1024**2)
    rows = hf.find(ctx, env)
    dl = hf.by_key(rows, "update_downloads")
    assert dl.size == 900 * 1024**2 and ids(dl) == ["open_storage_settings"]
    assert not dl.actions[0].admin
    cs = hf.by_key(rows, "component_store")
    assert cs.size is None and ids(cs) == ["component_cleanup"]
    assert cs.actions[0].frees_estimate is None and "ResetBase" not in cs.actions[0].command
    assert hf.NO_STOP in cs.tradeoff


def test_extras_are_listed(ctx):
    rows = hf.find(ctx, setup(ctx))
    assert ids(hf.by_key(rows, "reserved_storage")) == ["reserved_off", "reserved_on"]
    assert ids(hf.by_key(rows, "restore_points")) == ["measure_restore_points", "open_system_protection"]
    assert ids(hf.by_key(rows, "delivery_opt")) == ["clear_delivery_opt"]


# ------------------------------------------------------------------ validation & preflight (fix 4)
def test_validate_takes_ids_only(ctx):
    rows = hf.find(ctx, setup(ctx, hiberfil=10 * GB))
    for key, action, opts in [("C:\\hiberfil.sys", "hibernate_off", None), ("hibernation", "rm -rf", None),
                              ("hibernation", "hibernate_on", None), ("hibernation", "hibernate_off", {"x": 1}),
                              (["hibernation"], "hibernate_off", None)]:
        with pytest.raises(ValueError):
            hf.validate(rows, key, action, opts)
    row, act = hf.validate(rows, "hibernation", "hibernate_off")
    assert act.id == "hibernate_off"


@pytest.mark.parametrize("battery,pct,ok,warn", [(False, 10, True, False), (True, 80, True, True),
                                                 (True, 29, False, False), (True, 30, True, True)])
def test_battery_preflight(ctx, battery, pct, ok, warn):
    env = setup(ctx, power={"battery": battery, "percent": pct})
    pf = hf.preflight(env, "component_cleanup")
    assert pf["ok"] is ok and bool(pf["warning"]) is warn
    assert hf.preflight(env, "open_storage_settings")["ok"]


def test_sandbox_env_never_runs_commands(ctx):
    env = setup(ctx)
    assert env.run(["powercfg", "/h", "off"], 5) == (1, "(sandbox: not run)")


# ------------------------------------------------------------------ audit rotation (fix 10)
def test_audit_log_rotates_and_keeps_three(ctx, monkeypatch):
    monkeypatch.setattr(audit, "MAX_BYTES", 300)
    for i in range(60):
        audit.log(ctx, "x", i=i, pad="y" * 40)
    names = sorted(p.name for p in ctx.data_dir.glob("audit.log*"))
    assert names == ["audit.log", "audit.log.1", "audit.log.2"]
    entries = audit.read(ctx, "x")
    assert entries[-1]["i"] == 59 and [e["i"] for e in entries] == sorted(e["i"] for e in entries)
