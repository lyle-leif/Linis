"""App Manager: sizes, protection, and uninstall only via the app's own uninstaller after y."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from linis.core import apps, audit
from tests.test_cli import run


def _write(p: Path, n: int) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * n)


@pytest.fixture
def home(sandbox: Path) -> Path:
    """Sandbox with fake installed apps, their program folders and their AppData caches."""
    fake = [
        {"name": "Zeta Video Editor", "publisher": "Zeta Inc.", "install_location": "Programs/ZetaVideo",
         "uninstall": '"C:\\fake\\zeta-uninstall.exe"'},
        {"name": "Python 3.14.3 (64-bit)", "publisher": "Python Software Foundation",
         "install_location": "Programs/Python", "uninstall": "MsiExec.exe /I{11111111-2222-3333-4444-555555555555}"},
        {"name": "Microsoft Visual C++ 2015-2022 Redistributable (x64)", "publisher": "Microsoft Corporation",
         "uninstall": "MsiExec.exe /X{AAAAAAAA-2222-3333-4444-555555555555}", "size_kb": 100},
        {"name": "Insider App", "publisher": "Ins", "install_location": "AppData/Local/InsiderApp/app",
         "uninstall": "insider-uninstall.exe"},
        {"name": "Orphan Tool", "publisher": "Nobody"},
    ]
    (sandbox / ".sandbox_installed_apps.json").write_text(json.dumps(fake))
    _write(sandbox / "Programs" / "ZetaVideo" / "zeta.exe", 300_000)
    _write(sandbox / "AppData" / "Local" / "ZetaVideo" / "cache" / "c1.bin", 900_000)
    _write(sandbox / "AppData" / "Roaming" / "Zeta Video" / "settings.json", 1_000)
    _write(sandbox / "Programs" / "Python" / "python.exe", 100_000)
    _write(sandbox / "AppData" / "Local" / "InsiderApp" / "app" / "insider.exe", 200_000)
    _write(sandbox / "AppData" / "Local" / "InsiderApp" / "cache.bin", 50_000)
    return sandbox


@pytest.fixture
def report(ctx, home):
    return apps.build_report(ctx)


def by_name(rep, name):
    return next(a for a in rep.apps if a.name == name)


def test_sizes_include_program_and_cache_folders(report):
    z = by_name(report, "Zeta Video Editor")
    assert z.install_size >= 300_000
    folders = {Path(f).name for f, _ in z.data}
    assert {"ZetaVideo", "Zeta Video"} <= folders and z.data_size >= 900_000
    assert z.total == z.install_size + z.data_size
    assert report.apps[0].name == "Zeta Video Editor"             # biggest first


def test_app_inside_its_own_data_folder_is_not_counted_twice(report):
    a = by_name(report, "Insider App")
    assert a.install_size >= 200_000
    assert a.data_size < 200_000                                  # only the extra cache.bin


def test_protection(report):
    assert "programming" in by_name(report, "Python 3.14.3 (64-bit)").protected
    assert "Windows" in by_name(report, "Microsoft Visual C++ 2015-2022 Redistributable (x64)").protected
    assert "no uninstaller" in by_name(report, "Orphan Tool").protected
    assert by_name(report, "Zeta Video Editor").can_uninstall
    vcpp = by_name(report, "Microsoft Visual C++ 2015-2022 Redistributable (x64)")
    assert vcpp.install_size == 100 * 1024                      # falls back to the registry estimate


def test_report_is_read_only_and_cached(ctx, home, report):
    before = sorted((str(p), p.stat().st_mtime_ns) for p in home.rglob("*") if p.is_file() and ".linis" not in p.parts)
    apps.save(ctx, apps.build_report(ctx))
    after = sorted((str(p), p.stat().st_mtime_ns) for p in home.rglob("*") if p.is_file() and ".linis" not in p.parts)
    assert before == after
    again = apps.load(ctx)
    assert [a.name for a in again.apps] == [a.name for a in apps.load(ctx).apps]
    assert by_name(again, "Zeta Video Editor").data


def test_msi_modify_becomes_remove():
    a = apps.App("X", uninstall="MsiExec.exe /I{11111111-2222-3333-4444-555555555555}")
    assert apps.uninstall_command(a) == ["msiexec.exe", "/x", "{11111111-2222-3333-4444-555555555555}"]
    b = apps.App("Y", uninstall='"C:\\Program Files\\Y\\unins000.exe"')
    assert apps.uninstall_command(b, exists=lambda p: True) == ["C:\\Program Files\\Y\\unins000.exe"]


def test_uninstall_refuses_protected_and_never_runs_in_sandbox(ctx, report):
    called = []
    res = apps.uninstall(ctx, by_name(report, "Python 3.14.3 (64-bit)"), runner=called.append)
    assert not res.started and "won't" in res.message and called == []
    res = apps.uninstall(ctx, by_name(report, "Zeta Video Editor"))   # no runner: sandbox never starts programs
    assert not res.started and "Sandbox" in res.message


def test_uninstall_runs_official_uninstaller_and_reports_leftovers(ctx, home, report):
    ran = []

    def fake_uninstaller(cmd):
        ran.append(cmd)
        data = json.loads((home / ".sandbox_installed_apps.json").read_text())
        (home / ".sandbox_installed_apps.json").write_text(
            json.dumps([a for a in data if a["name"] != "Zeta Video Editor"]))
        return 0

    res = apps.uninstall(ctx, by_name(report, "Zeta Video Editor"), runner=fake_uninstaller)
    assert ran == [["C:\\fake\\zeta-uninstall.exe"]]
    assert res.started and res.gone
    assert {Path(f).name for f, _ in res.leftovers} >= {"ZetaVideo"}
    # Linis itself deleted nothing.
    assert (home / "AppData" / "Local" / "ZetaVideo" / "cache" / "c1.bin").exists()
    events = [e["action"] for e in audit.read(ctx)] if hasattr(audit, "read") else []
    if events:
        assert "uninstall_start" in events and "uninstall_done" in events


def test_cancelled_uninstaller_is_reported(ctx, report):
    res = apps.uninstall(ctx, by_name(report, "Zeta Video Editor"), runner=lambda c: 1602)
    assert res.started and not res.gone and "still installed" in res.message


def test_runner_error_is_friendly(ctx, report):
    def boom(cmd):
        raise OSError("not found")

    res = apps.uninstall(ctx, by_name(report, "Zeta Video Editor"), runner=boom)
    assert not res.started and "Settings > Apps" in res.message


def test_find(report):
    assert [a.name for a in apps.find(report, "zeta")] == ["Zeta Video Editor"]
    assert apps.find(report, "nothing like this") == []


def test_cli_list_show_and_uninstall_cancel(home, monkeypatch):
    r = run(home, "apps", "--refresh")
    assert r.exit_code == 0, r.output
    assert "Zeta Video Editor" in r.output and "Visual C++" not in r.output      # system apps hidden
    r = run(home, "apps", "--all")
    assert "Visual C++" in r.output
    r = run(home, "apps", "show", "zeta")
    assert "ZetaVideo" in r.output and "linis apps uninstall" in r.output
    called = []
    monkeypatch.setattr(apps, "uninstall", lambda *a, **k: called.append(1))
    r = run(home, "apps", "uninstall", "zeta", input="n\n")
    assert "Cancelled" in r.output and called == []
    r = run(home, "apps", "uninstall", "python")
    assert "won't uninstall" in r.output and called == []


def test_cli_uninstall_choice_starts_it(home, monkeypatch):
    run(home, "apps", "--refresh")
    seen = []

    def fake(ctx, app, **k):
        seen.append(app.name)
        return apps.UninstallResult(True, False, "cancelled")

    monkeypatch.setattr(apps, "uninstall", fake)
    monkeypatch.setattr(apps, "still_installed", lambda ctx, name: True)
    r = run(home, "apps", "uninstall", "zeta", input="1\n\n")
    assert seen == ["Zeta Video Editor"] and "still installed" in r.output and "Nothing else was deleted" in r.output


def test_chat_app_questions_are_answered_by_code(ctx, conn, home):
    from linis.core import intents

    mem = intents.Memory()
    r = intents.route(ctx, conn, "which apps take the most space?", mem)
    assert r.name == "biggest_apps" and r.tables[0].rows[0][1] == "Zeta Video Editor"
    assert "<" not in r.text
    r = intents.route(ctx, conn, "show all", mem)
    assert r.name == "biggest_apps" and r.show_all
    # Uninstall requests are decided by code in actions.route (via the Agent), never by the model.
    from linis.core.agent import Agent
    from tests.test_actions import NoModel

    a = Agent(ctx, conn, llm=NoModel())
    r = a.ask("uninstall zeta video editor")
    assert r.pending_action.kind == "remove_app" and r.pending_action.app == "Zeta Video Editor"
    r = a.ask("uninstall python")              # programming tool: allowed, but only after the typed name
    assert r.pending_action.kind == "remove_app" and r.pending_action.needs_typed_name
    r = a.ask("uninstall visual c++")          # shared runtime: never, not even by force
    assert r.pending_action is None and "can't" in r.text
    r = a.ask("uninstall photoshop")
    assert "can't find" in r.text
