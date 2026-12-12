"""One action, three doors (PRD S26, fix 11): the chat, the CLI and the app run the very same commands.

Fake machine and recording runner only; subprocess is patched to fail.
"""

from __future__ import annotations

import json
import subprocess
import time

import pytest
from typer.testing import CliRunner

from linis.cli.main import app
from linis.core import actions, hidden_files as hf, system_helper
from linis.gui.api import Api

GB = 1024**3


class Rec:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, tick):
        self.calls.append(list(argv))
        tick(0.1)
        return 0, "(fake)"


@pytest.fixture
def rec(ctx, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a real command tried to run")
    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setattr(subprocess, "run", boom)
    from linis.cli.ui import console
    monkeypatch.setattr(console, "_width", 400)
    r = Rec()
    monkeypatch.setattr(system_helper, "sandbox_runner", lambda log=None: r)
    return r


def machine(ctx):
    (ctx.home / ".sandbox_system.json").write_text(json.dumps({
        "hiberfil": 10 * GB, "hibernate": "full", "ram": 16 * GB, "free": 80 * GB, "sparse": True,
        "distros": [{"name": "Ubuntu", "base": "wsl/ubuntu", "version": 2}]}), encoding="utf-8")
    p = ctx.home / "wsl/ubuntu/ext4.vhdx"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\0" * 4096)


def strip(calls):
    """diskpart's script path differs per run; compare everything else."""
    return [c[:2] if c[0] == "diskpart" else c for c in calls]


@pytest.mark.parametrize("text,cli", [
    ("turn off hibernation", ["hibernate", "off"]),
    ("compact ubuntu disk with trim", ["compact", "ubuntu", "--trim"]),
])
def test_chat_cli_and_app_run_the_same_commands(ctx, conn, rec, text, cli):
    machine(ctx)
    # chat: only a pending, nothing runs
    r = actions.route(ctx, conn, text)
    assert r.pending is not None and r.pending.kind == "system_action" and rec.calls == []
    o = r.pending.options

    # CLI
    res = CliRunner().invoke(app, ["--sandbox", str(ctx.home), "system", *cli], input="y\n")
    assert res.exit_code == 0, res.output
    via_cli, rec.calls[:] = list(rec.calls), []
    machine(ctx)                                            # back to the same starting machine

    # app, with exactly what the chat's pending carries
    api = Api(ctx, opener=lambda t: None)
    try:
        assert api.hidden_run(o["key"], o["action"], o["options"]).get("started")
        end = time.monotonic() + 20
        while api.hidden_progress()["running"] and time.monotonic() < end:
            time.sleep(0.05)
        assert api.hidden_progress()["result"]["ok"]
    finally:
        if api._hr_thread is not None:
            api._hr_thread.join(20)
        api.close()
    via_app = list(rec.calls)

    assert via_cli and strip(via_cli) == strip(via_app)
    row = hf.by_key(hf.find(ctx), o["key"])
    assert row is not None
