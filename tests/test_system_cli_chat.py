"""``linis system`` and the chat's system_action (PRD S26): fake machine, recording runner, never a real command."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from linis.cli.main import app
from linis.core import actions, audit, system_helper
from linis.core.agent import Agent

GB = 1024**3


class Rec:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, tick):
        self.calls.append(list(argv))
        tick(0.1)
        return 0, "(fake) " + " ".join(argv)


@pytest.fixture
def rec(monkeypatch):
    from linis.cli.ui import console

    monkeypatch.setattr(console, "_width", 400)     # no wrapping, so the output can be searched
    r = Rec()
    monkeypatch.setattr(system_helper, "sandbox_runner", lambda log=None: r)
    return r


def machine(ctx, docker=True, **cfg):
    base = {"hiberfil": 10 * GB, "pagefile": 9 * GB, "hibernate": "full", "ram": 16 * GB, "free": 80 * GB,
            "distros": [{"name": "Ubuntu", "base": "wsl/ubuntu", "version": 2}], "update_downloads": 900_000_000}
    base.update(cfg)
    (ctx.home / ".sandbox_system.json").write_text(json.dumps(base), encoding="utf-8")
    for d in base.get("distros", []):
        p = ctx.home / d["base"] / "ext4.vhdx"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"\0" * 2000)
    if docker:
        p = ctx.home / "AppData/Local/Docker/wsl/disk/docker_data.vhdx"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"\0" * 3000)


def run(ctx, *args, input: str | None = None):
    return CliRunner().invoke(app, ["--sandbox", str(ctx.home), "system", *args], input=input)


# ------------------------------------------------------------------ CLI
def test_list_is_read_only(ctx, rec):
    machine(ctx, power={"battery": True, "percent": 60})
    r = run(ctx)
    assert r.exit_code == 0, r.output
    for w in ("Hibernation file", "Page file", "never changed by Linis", "linis system hibernate off",
              "linis system compact ubuntu", "linis system compact docker-data", "unknown without admin",
              "You're on battery", "Nothing was changed."):
        assert w in r.output, w
    assert rec.calls == [] and not audit.read(ctx, "system_start")


def test_no_does_nothing(ctx, rec):
    machine(ctx)
    r = run(ctx, "hibernate", "off", input="n\n")
    assert r.exit_code == 0, r.output
    assert "powercfg /h off" in r.output and "Can't be stopped once started." in r.output
    assert "Undo:" in r.output and "linis system hibernate on" in r.output and "battery runs out" in r.output
    assert "Cancelled. Nothing was changed." in r.output
    assert rec.calls == [] and not audit.read(ctx, "system_start")


def test_yes_runs_the_exact_argv(ctx, conn, rec):
    machine(ctx)
    r = run(ctx, "hibernate", "off", input="y\n")
    assert r.exit_code == 0, r.output
    assert rec.calls == [["powercfg", "/h", "off"]]
    assert "Hibernation turned off" in r.output and "(fake) powercfg" in r.output


def test_yes_flag_skips_only_the_question(ctx, rec):
    machine(ctx)
    r = run(ctx, "update-cleanup", "--yes")
    assert r.exit_code == 0, r.output
    assert rec.calls == [["dism.exe", "/Online", "/Cleanup-Image", "/StartComponentCleanup"]]


@pytest.mark.parametrize("args,argv", [
    (["reserved", "off"], ["dism.exe", "/Online", "/Set-ReservedStorageState", "/State:Disabled"]),
    (["restore-points"], ["vssadmin", "list", "shadowstorage"]),
    (["delivery-cache"], ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                          "Delete-DeliveryOptimizationCache -Force"]),
])
def test_other_commands(ctx, rec, args, argv):
    machine(ctx)
    r = run(ctx, *args, input="y\n")
    assert r.exit_code == 0, r.output
    assert rec.calls[-1] == argv


def test_openers_run_nothing(ctx, rec):
    machine(ctx)
    r = run(ctx, "update-downloads", input="y\n")
    assert r.exit_code == 0 and "ms-settings:storagepolicies" in r.output
    r = run(ctx, "restore-points", "--open", input="y\n")
    assert r.exit_code == 0 and "SystemPropertiesProtection.exe" in r.output
    assert rec.calls == []


def test_compact_with_trim_and_sparse(ctx, rec):
    machine(ctx, sparse=True)
    r = run(ctx, "compact", "ubuntu", "--trim", "--sparse", input="y\n")
    assert r.exit_code == 0, r.output
    assert "fstrim -av" in r.output and "--set-sparse true" in r.output
    assert rec.calls[0] == ["wsl", "-d", "Ubuntu", "-u", "root", "fstrim", "-av"]
    assert rec.calls[1] == ["wsl", "--shutdown"]
    assert rec.calls[2][:2] == ["diskpart", "/s"]
    assert rec.calls[3] == ["wsl", "--manage", "Ubuntu", "--set-sparse", "true"]


def test_compact_docker_plain(ctx, rec):
    machine(ctx)
    r = run(ctx, "compact", "docker-data", input="y\n")
    assert r.exit_code == 0, r.output
    assert [c[0] for c in rec.calls] == ["diskpart"]


def test_unknown_compact_id_lists_valid_ids(ctx, rec):
    machine(ctx)
    r = run(ctx, "compact", "nosuch", input="y\n")
    assert r.exit_code == 1
    assert "ubuntu" in r.output and "docker-data" in r.output and rec.calls == []


def test_compact_in_use_refused(ctx, rec):
    machine(ctx, running=["Ubuntu"])
    r = run(ctx, "compact", "ubuntu", input="y\n")
    assert r.exit_code == 1 and "WSL is running Ubuntu" in r.output and rec.calls == []


def test_low_battery_refuses(ctx, rec):
    machine(ctx, power={"battery": True, "percent": 20})
    r = run(ctx, "hibernate", "off", input="y\n")
    assert r.exit_code == 1 and "Plug in" in r.output and rec.calls == []


def test_hibernate_on_blocked_without_free_space(ctx, rec):
    machine(ctx, hiberfil=None, hibernate="off", free=1 * GB)
    r = run(ctx, "hibernate", "on", input="y\n")
    assert r.exit_code == 1 and "needs ~" in r.output and rec.calls == []


def test_invalid_now_says_what_is_possible(ctx, rec):
    machine(ctx, hiberfil=None, hibernate="off")
    r = run(ctx, "hibernate", "off", input="y\n")
    assert r.exit_code == 1 and "Hibernation is off" in r.output and "linis system hibernate on" in r.output
    assert run(ctx, "hibernate", "sideways").exit_code == 1
    assert rec.calls == []


def test_wsl_shutdown(ctx, rec):
    machine(ctx)
    assert run(ctx, "wsl-shutdown", input="y\n").exit_code == 1      # nothing in use: nothing to shut down
    machine(ctx, procs=["vmmemwsl"])
    r = run(ctx, "wsl-shutdown", input="y\n")
    assert r.exit_code == 0, r.output
    assert "Running Linux programs" in r.output and rec.calls == [["wsl", "--shutdown"]]


# ------------------------------------------------------------------ chat
def route(ctx, conn, text):
    return actions.route(ctx, conn, text)


@pytest.mark.parametrize("text,key,action,options,cmd", [
    ("turn off hibernation", "hibernation", "hibernate_off", {}, "powercfg /h off"),
    ("disable hibernate", "hibernation", "hibernate_off", {}, "powercfg /h off"),
    ("please make hiberfil smaller", "hibernation", "hibernate_reduced", {}, "powercfg /h /type reduced"),
    ("patayin ang hibernation", "hibernation", "hibernate_off", {}, "powercfg /h off"),
    ("shrink docker disk", "vhdx:docker-data", "compact_vhdx", {}, "diskpart"),
    ("paliitin ang docker disk", "vhdx:docker-data", "compact_vhdx", {}, "diskpart"),
    ("compact wsl", "vhdx:ubuntu", "compact_vhdx", {}, "diskpart"),
    ("compact ubuntu disk with trim", "vhdx:ubuntu", "compact_vhdx", {"trim": True}, "fstrim -av"),
    ("clean windows update files", "component_store", "component_cleanup", {}, "/StartComponentCleanup"),
    ("linisin ang windows update", "component_store", "component_cleanup", {}, "/StartComponentCleanup"),
    ("clean update downloads", "update_downloads", "open_storage_settings", {}, "ms-settings:storagepolicies"),
    ("turn off reserved storage", "reserved_storage", "reserved_off", {}, "/State:Disabled"),
    ("clear delivery optimization cache", "delivery_opt", "clear_delivery_opt", {}, "Delete-DeliveryOptimization"),
    ("how big are my restore points?", "restore_points", "measure_restore_points", {}, "vssadmin list shadowstorage"),
])
def test_chat_phrases(ctx, conn, rec, text, key, action, options, cmd):
    machine(ctx)
    r = route(ctx, conn, text)
    assert r is not None and r.pending is not None and r.pending.kind == "system_action", text
    assert r.pending.options == {"key": key, "action": action, "options": options}
    assert cmd in r.text and "ask first" in r.text
    assert rec.calls == []


def test_chat_hibernation_back_on_and_shutdown(ctx, conn, rec):
    machine(ctx, hibernate="reduced", hiberfil=3 * GB)
    r = route(ctx, conn, "turn hibernation back on")
    assert r.pending.options["action"] == "hibernate_on" and "powercfg /h /type full" in r.text
    machine(ctx, procs=["vmmemwsl"])
    r = route(ctx, conn, "shut down wsl")
    assert r.pending.options["action"] == "wsl_shutdown" and "wsl --shutdown" in r.text
    assert rec.calls == []


def test_chat_invalid_now_gives_feedback_without_pending(ctx, conn, rec):
    machine(ctx, hiberfil=None, hibernate="off")
    r = route(ctx, conn, "turn off hibernation")
    assert r.pending is None and "Hibernation is off" in r.text and "linis system hibernate on" in r.text
    machine(ctx, running=["Ubuntu"])
    r = route(ctx, conn, "compact ubuntu disk")
    assert r.pending is None and "WSL is running Ubuntu" in r.text
    r = route(ctx, conn, "shut down wsl")
    assert r.pending is not None and r.pending.options["action"] == "wsl_shutdown"
    machine(ctx, power={"battery": True, "percent": 10})
    r = route(ctx, conn, "turn off hibernation")
    assert r.pending is None and "Plug in" in r.text


def test_chat_no_docker_disk(ctx, conn, rec):
    machine(ctx, docker=False)
    r = route(ctx, conn, "shrink docker disk")
    assert r.pending is None and "ubuntu" in r.text


@pytest.mark.parametrize("text,name,offer_action", [
    ("delete pagefile", "cant_pagefile", None),
    ("delete pagefile.sys", "cant_pagefile", None),
    ("delete hiberfil.sys", "cant_delete_hiberfil", "hibernate_off"),
    ("delete the ext4.vhdx", "cant_delete_vhdx", "compact_vhdx"),
    ("delete the docker data vhdx", "cant_delete_vhdx", "compact_vhdx"),
])
def test_chat_delete_feedback(ctx, conn, rec, text, name, offer_action):
    machine(ctx)
    r = route(ctx, conn, text)
    assert r is not None and r.name == name and r.pending is None
    assert "never" in r.text.lower() or "won't" in r.text.lower()
    if offer_action:
        assert r.offer is not None and r.offer.kind == "system_action" and r.offer.options["action"] == offer_action
    else:
        assert r.offer is None


def test_chat_leaves_other_requests_alone(ctx, conn, rec):
    machine(ctx)
    r = route(ctx, conn, "what is hiberfil.sys?")
    assert r is None or r.pending is None
    r = route(ctx, conn, "don't turn off hibernation")
    assert r is None or r.pending is None
    r = route(ctx, conn, "prune docker")
    assert r is not None and r.pending is not None and r.pending.kind == "cache_clear"


class NoModel:
    def chat(self, *a, **k):
        raise AssertionError("the model should not be called")


def test_agent_only_pending_and_terminal_confirms(ctx, conn, rec, monkeypatch):
    from linis.cli import chat_cmd, main, system_cmd

    machine(ctx)
    a = Agent(ctx, conn, llm=NoModel())
    reply = a.ask("turn off hibernation")
    pa = reply.pending_action
    assert pa is not None and pa.kind == "system_action" and rec.calls == []
    a.clear_pending()

    monkeypatch.setattr(main.state, "ctx", ctx)
    asked = []
    monkeypatch.setattr(system_cmd, "_ask_yes", lambda q: asked.append(q) or False)

    class FakeAgent:
        def __init__(self):
            self.conn = conn

    chat_cmd._do_action(FakeAgent(), pa)
    assert asked and rec.calls == []
    monkeypatch.setattr(system_cmd, "_ask_yes", lambda q: True)
    chat_cmd._do_action(FakeAgent(), pa)
    assert rec.calls == [["powercfg", "/h", "off"]]
