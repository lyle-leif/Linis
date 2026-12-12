"""v1.0: runs as an installed .exe, Start with Windows (fake registry only), the tray, the setup check."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from linis import runtime
from linis.core import audit, db, force_remove, scanner, setup_check, startup
from linis.core.watcher import Event, Watcher
from linis.gui import tray
from linis.gui.api import Api


# ------------------------------------------------------------------ runtime
def test_runtime_from_source():
    assert not runtime.frozen()
    assert runtime.resource("gui/web").joinpath("index.html").is_file()
    argv = runtime.self_argv("--tray")
    assert argv[1:] == ["-m", "linis.gui", "--tray"]
    assert Path(argv[0]).name.lower() in ("pythonw.exe", "python.exe")


def test_runtime_frozen(monkeypatch, tmp_path):
    (tmp_path / "Linis.exe").write_bytes(b"MZ")
    (tmp_path / "linis.exe").write_bytes(b"MZ")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "_internal"), raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "linis.exe"))   # even from the console exe
    assert runtime.frozen()
    assert runtime.resource("gui/web") == tmp_path / "_internal" / "linis" / "gui" / "web"
    assert runtime.self_argv("--force-helper", "j.json") == [str(tmp_path / "Linis.exe"), "--force-helper", "j.json"]


def test_force_remove_elevates_through_the_app(monkeypatch, ctx):
    from linis.core import apps

    calls = []
    monkeypatch.setattr(apps, "_shell_run", lambda argv, verb=None: calls.append((argv, verb)) or 0)
    real = ctx.sandbox
    try:
        object.__setattr__(ctx, "sandbox", None) if hasattr(ctx, "__dataclass_fields__") else None
        elevate = force_remove._default_elevate(ctx, None)
    finally:
        object.__setattr__(ctx, "sandbox", real) if hasattr(ctx, "__dataclass_fields__") else None
    elevate("job.json")
    argv, verb = calls[0]
    assert verb == "runas" and argv[-2:] == ["--force-helper", "job.json"] and "-m" in argv


def test_gui_main_routes_force_helper(monkeypatch):
    from linis.core import force_helper
    from linis.gui import __main__ as gm

    seen = []
    monkeypatch.setattr(force_helper, "main", lambda argv: seen.append(argv) or 2)
    assert gm.main(["--force-helper", "C:/x/job.json"]) == 2
    assert seen == [["C:/x/job.json"]]


# ------------------------------------------------------------------ start with Windows
def test_startup_on_off_fake_registry(ctx):
    reg = startup.MemReg()
    assert not startup.status(ctx, reg=reg).enabled
    s = startup.enable(ctx, reg=reg)
    assert s.enabled and s.current
    assert reg.value.endswith("--tray") and reg.value == subprocess.list2cmdline(runtime.self_argv("--tray"))
    s = startup.disable(ctx, reg=reg)
    assert not s.enabled and reg.value is None
    acts = [a["action"] for a in audit.read(ctx)]
    assert "startup_on" in acts and "startup_off" in acts


def test_startup_sandbox_never_uses_real_registry(ctx, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("real registry touched")
    monkeypatch.setattr(startup.WinReg, "set", boom)
    monkeypatch.setattr(startup.WinReg, "delete", boom)
    assert ctx.sandbox
    assert startup.enable(ctx).enabled
    assert not startup.disable(ctx).enabled


def test_startup_other_copy_is_reported(ctx):
    reg = startup.MemReg('"D:\\old\\Linis.exe" --tray')
    s = startup.status(ctx, reg=reg)
    assert s.enabled and not s.current


def test_cli_startup_and_doctor(ctx, monkeypatch):
    from linis.cli.main import app

    monkeypatch.setattr(setup_check, "ollama_version", lambda url, timeout=2.0: None)
    r = CliRunner().invoke(app, ["--sandbox", str(ctx.home), "startup", "on"])
    assert r.exit_code == 0 and "starts with Windows" in r.output
    r = CliRunner().invoke(app, ["--sandbox", str(ctx.home), "startup", "off"])
    assert r.exit_code == 0 and "not" in r.output
    r = CliRunner().invoke(app, ["--sandbox", str(ctx.home), "doctor"])
    assert r.exit_code == 0 and "ollama.com" in r.output
    r = CliRunner().invoke(app, ["--version"])
    assert r.exit_code == 0 and "Linis" in r.output


# ------------------------------------------------------------------ setup check
def test_setup_check_missing_and_ready(conn):
    r = setup_check.check(conn, version_fn=lambda u: None, ocr_fn=lambda: True, pil_fn=lambda: True)
    by = {i["key"]: i for i in r["items"]}
    assert not r["ok"] and not by["ollama"]["ok"] and "ollama.com" in by["ollama"]["fix"]
    assert by["vision_model"]["fix"] == "Install Ollama first."
    r = setup_check.check(conn, version_fn=lambda u: "0.40", models_fn=lambda u: ["qwen2.5:3b"],
                          ocr_fn=lambda: True, pil_fn=lambda: True)
    by = {i["key"]: i for i in r["items"]}
    assert by["chat_model"]["ok"] and by["vision_model"]["fix"] == "ollama pull qwen2.5vl:3b"
    r = setup_check.check(conn, version_fn=lambda u: "0.40", models_fn=lambda u: ["qwen2.5:7b", "qwen2.5vl:3b"],
                          ocr_fn=lambda: True, pil_fn=lambda: True)
    assert r["ok"]


def test_api_setup_and_startup(ctx):
    reg = startup.MemReg()
    api = Api(ctx, setup_kwargs={"version_fn": lambda u: None, "ocr_fn": lambda: False, "pil_fn": lambda: True},
              startup_reg=reg)
    try:
        sc = api.setup_check()
        assert not sc["ok"] and any(i["key"] == "ocr" and not i["ok"] for i in sc["items"])
        assert api.startup_status()["enabled"] is False
        assert api.startup_set("yes")["enabled"] is False     # only a real true turns it on
        assert api.startup_set(True)["enabled"] is True and reg.value.endswith("--tray")
        assert api.startup_set(False)["enabled"] is False and reg.value is None
    finally:
        api.close()


# ------------------------------------------------------------------ tray
def _ev(path, size=1000, conf="high", msg="Already installed → can go"):
    return Event("installer", path, msg, conf, 1, size)


def test_notifier_batches_and_rate_limits():
    sent, now = [], [100.0]
    n = tray.Notifier(lambda t, x: sent.append(x), every=30, clock=lambda: now[0])
    n.add([_ev("C:/d/a.exe"), Event("new", "C:/d/n.txt", "new", None)])
    assert "a.exe" in n.flush() and "can go: Already installed" in sent[0]
    n.add([_ev("C:/d/b.exe"), _ev("C:/d/c.exe")])
    assert n.flush() is None                      # too soon
    now[0] += 31
    assert n.flush().startswith("2 new files") and len(sent) == 2
    assert n.flush() is None                      # nothing pending


def test_tray_watch_loop_notifies_and_never_marks(ctx, conn):
    scanner.scan(ctx, conn)
    sent = []
    t = tray.Tray(ctx, interval=0, launcher=lambda argv: None)
    t.notifier = tray.Notifier(lambda ti, x: sent.append(x), every=0)
    made = []

    def factory(c, cn):
        w = Watcher(c, cn, interval=0, mark=False)
        made.append(w)
        return w
    t.watcher_factory = factory
    t.watch_loop(max_polls=1)                     # baseline
    f = ctx.folders["Downloads"] / "ChromeSetup.exe"
    f.write_bytes(b"MZchrome" + b"\x00" * 5000)
    t.watcher_factory = lambda c, cn: made[0]
    made[0].conn = db.open_db(ctx)
    t.watch_loop(max_polls=2)
    assert any("ChromeSetup.exe" in s for s in sent)
    assert f.exists()
    assert conn.execute("SELECT COUNT(*) FROM marks").fetchone()[0] == 0


def test_tray_refuses_a_marking_watcher(ctx):
    class W:
        mark = True

        def poll(self):
            return []
    t = tray.Tray(ctx, interval=0, watcher_factory=lambda c, cn: W())
    with pytest.raises(AssertionError):
        t.watch_loop(max_polls=1)


def test_tray_menu_actions(ctx):
    launched = []
    t = tray.Tray(ctx, interval=0, launcher=launched.append)
    t.open_app()
    assert launched and launched[0][-2:] == ["-m", "linis.gui"]
    t.toggle_watching()
    assert t.paused.is_set()
    t.toggle_watching()
    assert not t.paused.is_set()
    t.toggle_startup()                            # sandbox: in-memory entry only
    assert startup.status(ctx).enabled
    t.toggle_startup()
    assert not startup.status(ctx).enabled
    t.quit()
    assert t.stop.is_set()
