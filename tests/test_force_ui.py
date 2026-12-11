"""Force remove, wired into the desktop app, the CLI and the chat.

Every rule is checked in Python whatever the page sends: hard-blocked apps never, programming
tools only after the exact typed name, nothing while the app runs, permanent deletes only with
the typed word ``delete``. ``linis.core.force_remove`` is replaced by a fake here (fake data only;
nothing on this laptop is touched), so these tests check the wiring, not the mover itself.
"""

from __future__ import annotations

import json
import os
import types
from dataclasses import dataclass, field
from pathlib import Path

import pytest

import linis.core
from linis.cli import app_removal
from linis.core import actions, apps
from linis.core.agent import Agent
from linis.gui.api import Api
from tests.test_actions import NoModel
from tests.test_cli import run

VCPP = "Microsoft Visual C++ 2015-2022 Redistributable (x64)"
PY = "Python 3.14.3 (64-bit)"


def _write(p: Path, n: int) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * n)


@pytest.fixture
def home(sandbox: Path) -> Path:
    fake = [{"name": "Zeta Video Editor", "publisher": "Zeta Inc.", "install_location": "Programs/ZetaVideo",
             "uninstall": "zeta-uninstall.exe"},
            {"name": PY, "publisher": "PSF", "install_location": "Programs/Python", "uninstall": "py-uninstall.exe"},
            {"name": VCPP, "publisher": "Microsoft Corporation", "uninstall": "MsiExec.exe /X{AAAA}"}]
    (sandbox / ".sandbox_installed_apps.json").write_text(json.dumps(fake))
    _write(sandbox / "Programs" / "ZetaVideo" / "zeta.exe", 3000)
    data = sandbox / "AppData" / "Local" / "ZetaVideo"
    _write(data / "User Data" / "Projects" / "wedding" / "clip.mp4", 50_000)
    _write(data / "settings.json", 100)
    _write(sandbox / "Programs" / "Python" / "python.exe", 1000)
    return sandbox


# --------------------------------------------------------------------------- #
# A fake linis.core.force_remove with the agreed contract
# --------------------------------------------------------------------------- #
class ForceRefused(Exception):
    pass


@dataclass
class ForceItem:
    path: str
    size: int
    kind: str
    ok: bool
    reason: str = ""


@dataclass
class ForcePlan:
    app: str
    program_folder: str | None
    items: list
    work: list
    registry_key: str | None
    running: list
    needs_admin: bool
    blocked: str | None
    typed_name_required: bool
    total: int
    too_big: list = field(default_factory=list)


@dataclass
class ForceResult:
    batch_id: int | None
    moved: list
    permanent: list
    skipped: list
    registry_removed: bool
    registry_backup: str | None
    message: str
    cancelled: bool = False


@pytest.fixture
def fr(monkeypatch):
    """Records every plan/run call; never moves a file."""
    mod = types.ModuleType("linis.core.force_remove")
    mod.ForceRefused, mod.ForceItem, mod.ForcePlan, mod.ForceResult = ForceRefused, ForceItem, ForcePlan, ForceResult
    mod.calls = []
    mod.too_big = []
    mod.cancel = False

    def plan(ctx, app, report=None):
        folders = apps.app_folders(app)
        items = [ForceItem(f, 1000, "program" if f == app.install_location else "data", True) for f in folders]
        return ForcePlan(app.name, app.install_location or None, items,
                         [(os.path.join(folders[-1], "User Data", "Projects"), 50_000)] if "Zeta" in app.name else [],
                         app.reg_key or "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\X",
                         [e for _, e in apps.running_in(folders)], False, apps.hard_block(app),
                         apps.is_dev_tool(app), sum(i.size for i in items), list(mod.too_big))

    def run_(ctx, conn, app, *, typed_name="", confirm_delete=False, report=None, elevate=None, reg=None):
        mod.calls.append({"app": app.name, "typed_name": typed_name, "confirm_delete": confirm_delete,
                          "elevate": elevate})
        if apps.hard_block(app):
            raise ForceRefused(f"Linis won't remove {app.name}.")
        if apps.is_dev_tool(app) and typed_name != app.name:
            raise ForceRefused("Type the exact name.")
        if mod.cancel:
            return ForceResult(None, [], [], [], False, None, "cancelled", cancelled=True)
        moved = [(i.path, i.size) for i in plan(ctx, app).items]
        return ForceResult(None, moved, [], [], True, "backup.reg", f"{app.name} was force removed.")

    mod.plan, mod.run = plan, run_
    monkeypatch.setitem(__import__("sys").modules, "linis.core.force_remove", mod)
    monkeypatch.setattr(linis.core, "force_remove", mod, raising=False)
    return mod


@pytest.fixture
def api(ctx, home):
    ran = []

    def runner(cmd):
        ran.append(cmd)
        return 1602                                   # "cancelled": nothing is removed

    a = Api(ctx, opener=lambda t: None, force_kwargs={"elevate": "fake-elevate"},
            uninstall_kwargs={"runner": runner, "timeout": 0, "poll": 0, "sleep": lambda s: None})
    a.ran = ran
    a.apps_list(True)
    yield a
    a.close()


# --------------------------------------------------------------------------- #
# Desktop app bridge
# --------------------------------------------------------------------------- #
def test_flags_in_list_and_plan(api):
    by = {a["name"]: a for a in api.apps_list()["apps"]}
    assert by["Zeta Video Editor"]["can_force"] and not by["Zeta Video Editor"]["dev_tool"]
    assert by[PY]["dev_tool"] and by[PY]["can_force"] and by[PY]["hard_block"] is None
    assert by[VCPP]["hard_block"] and not by[VCPP]["can_force"]
    p = api.app_plan("python")
    assert p["dev_tool"] and p["has_uninstaller"] and not p["can_uninstall"]


def test_force_plan_json(api, fr):
    p = api.force_plan("zeta")
    assert "error" not in p, p
    assert p["name"] == "Zeta Video Editor" and p["free_now"] > 0 and p["total"] > 0
    assert {i["kind"] for i in p["items"]} == {"program", "data"} and p["work"][0]["path"].endswith("Projects")
    assert p["registry_key"] and p["can_force"] and not p["typed_name_required"]
    json.dumps(p)                                          # plain JSON for the page


def test_force_remove_dev_tool_needs_exact_typed_name(api, fr):
    assert "error" in api.force_remove("python")
    assert "error" in api.force_remove("python", "python")             # not the exact name
    assert fr.calls == []
    r = api.force_remove("python", PY)
    assert "error" not in r, r
    assert fr.calls[-1]["typed_name"] == PY and r["registry_removed"]


def test_force_remove_refuses_hard_blocked(api, fr):
    r = api.force_remove(VCPP, VCPP, "delete")
    assert "won't remove" in r["error"] and fr.calls == []
    assert api.force_plan(VCPP)["blocked"]


def test_force_remove_refuses_while_running(api, fr, monkeypatch):
    monkeypatch.setattr(apps, "running_in", lambda folders, processes=None: [(7, "C:\\x\\zeta.exe")])
    r = api.force_remove("zeta")
    assert "running" in r["error"] and "zeta.exe" in r["error"] and fr.calls == []
    assert api.force_plan("zeta")["running"] == ["zeta.exe"]


def test_force_remove_passes_typed_delete_and_kwargs(api, fr):
    r = api.force_remove("zeta", "", "y")
    assert fr.calls[-1]["confirm_delete"] is False and fr.calls[-1]["elevate"] == "fake-elevate"
    assert r["moved"] and r["moved_bytes"] == sum(m["size"] for m in r["moved"]) and "free_after" in r
    api.force_remove("zeta", "", " Delete ")
    assert fr.calls[-1]["confirm_delete"] is True


def test_force_remove_refusal_and_cancel_are_plain(api, fr, monkeypatch):
    def refuse(*a, **k):
        raise ForceRefused("Nothing to remove. Nothing was changed.")

    monkeypatch.setattr(fr, "run", refuse)
    assert api.force_remove("zeta") == {"error": "Nothing to remove. Nothing was changed."}


def test_force_remove_cancelled_admin_prompt(api, fr):
    fr.cancel = True
    r = api.force_remove("zeta")
    assert r["cancelled"] and not r["moved"]
    assert "Zeta Video Editor" in [a["name"] for a in api.apps_list()["apps"]]     # still listed


def test_app_uninstall_dev_tool_needs_typed_name(api):
    assert "won't uninstall" in api.app_uninstall("python")["error"] and api.ran == []
    assert "error" in api.app_uninstall("python", "python 3.14.3 (64-bit)") and api.ran == []
    r = api.app_uninstall("python", PY)
    assert r["started"] and not r["gone"] and api.ran == [["py-uninstall.exe"]]
    assert "won't uninstall" in api.app_uninstall(VCPP, VCPP)["error"]


def test_chat_passes_force_and_typed_name_flags(api):
    r = api.chat("force remove zeta")
    assert r["pending_action"]["kind"] == "force_remove" and r["pending_action"]["app"] == "Zeta Video Editor"
    r = api.chat("delete python")
    assert r["pending_action"]["kind"] == "remove_app" and r["pending_action"]["needs_typed_name"]


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
class Script:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.answers.pop(0) if self.answers else ""


def test_cli_force_flag_runs_the_force_flow(home, fr):
    run(home, "apps", "--refresh")
    r = run(home, "apps", "uninstall", "zeta", "--force", input="n\n")
    assert "Force remove" in r.output and "Projects" in r.output and "Cancelled" in r.output and fr.calls == []
    r = run(home, "apps", "uninstall", "zeta", "--force", input="y\n")
    assert r.exit_code == 0, r.output
    assert [c["app"] for c in fr.calls] == ["Zeta Video Editor"] and "Recycle Bin" in r.output


def test_cli_force_dev_tool_needs_typed_name_and_too_big_needs_delete(home, fr):
    run(home, "apps", "--refresh")
    r = run(home, "apps", "uninstall", "python", "--force", input="python\ny\n")
    assert fr.calls == [] and "code projects" in r.output
    fr.too_big = [("C:\\fake\\big", 10)]
    run(home, "apps", "uninstall", "python", "--force", input=f"{PY}\ny\nyes\n")
    assert fr.calls[-1]["typed_name"] == PY and fr.calls[-1]["confirm_delete"] is False
    run(home, "apps", "uninstall", "python", "--force", input=f"{PY}\ny\ndelete\n")
    assert fr.calls[-1]["confirm_delete"] is True


def test_cli_force_refuses_hard_blocked(home, fr):
    run(home, "apps", "--refresh")
    r = run(home, "apps", "uninstall", "visual c++", "--force", input="y\n")
    assert "won't remove" in r.output and fr.calls == []


def _failing_uninstaller(monkeypatch, *, started=True):
    real = apps.uninstall
    seen = []

    def fake(ctx, app, **kw):
        seen.append(kw)
        if not started:
            return apps.UninstallResult(False, message="Couldn't start the uninstaller (boom). Nothing was changed.")
        return real(ctx, app, runner=lambda c: 0, timeout=0, poll=0, sleep=lambda s: None, **kw)

    monkeypatch.setattr(apps, "uninstall", fake)
    return seen


@pytest.mark.parametrize("started", [True, False])
def test_remove_flow_offers_force_after_failure(ctx, conn, home, monkeypatch, fr, started):
    _failing_uninstaller(monkeypatch, started=started)
    answers = ("1", "", "y", "y") if started else ("1", "y", "y")
    ask = Script(*answers)
    app_removal.remove_app_flow(ctx, conn, "zeta", ask=ask)
    assert any("Force remove Zeta Video Editor instead" in p for p in ask.prompts)
    assert [c["app"] for c in fr.calls] == ["Zeta Video Editor"]


def test_remove_flow_force_offer_declined_changes_nothing(ctx, conn, home, monkeypatch, fr):
    _failing_uninstaller(monkeypatch)
    app_removal.remove_app_flow(ctx, conn, "zeta", ask=Script("1", "", "n"))
    assert fr.calls == []


def test_remove_flow_dev_tool_asks_typed_name_then_allows(ctx, conn, home, monkeypatch, fr):
    seen = _failing_uninstaller(monkeypatch)
    app_removal.remove_app_flow(ctx, conn, "python", ask=Script("python", "1"))
    assert seen == []
    ask = Script(PY, "1", "", "y", "y")       # typed name, choice, Enter, force? y, confirm y
    app_removal.remove_app_flow(ctx, conn, "python", ask=ask)
    assert seen and seen[0].get("allow_dev_tool") is True
    assert fr.calls and fr.calls[-1]["typed_name"] == PY                # not asked twice
    assert sum("exactly" in p for p in ask.prompts) == 1


def test_remove_flow_hard_blocked_never_offers_force(ctx, conn, home, monkeypatch, fr):
    seen = _failing_uninstaller(monkeypatch)
    ask = Script("1", "y", "y")
    app_removal.remove_app_flow(ctx, conn, "visual c++", ask=ask)
    assert seen == [] and fr.calls == [] and not any("Force" in p for p in ask.prompts)


# --------------------------------------------------------------------------- #
# Chat actions
# --------------------------------------------------------------------------- #
@pytest.fixture
def agent(ctx, conn, home):
    return Agent(ctx, conn, llm=NoModel())


@pytest.mark.parametrize("text", ["force remove zeta", "force uninstall Zeta Video Editor", "please force delete zeta",
                                  "force-remove zeta!"])
def test_force_request_is_pending(agent, text):
    r = agent.ask(text)
    assert r.pending_action is not None and r.pending_action.kind == "force_remove"
    assert r.pending_action.app == "Zeta Video Editor" and not r.pending_action.needs_typed_name
    assert "Recycle Bin" in r.text


def test_dev_tool_requests_ask_for_typed_name(agent):
    r = agent.ask("delete python")
    assert r.pending_action.kind == "remove_app" and r.pending_action.needs_typed_name
    assert PY in r.text and "projects" in r.text
    r = agent.ask("force remove python")
    assert r.pending_action.kind == "force_remove" and r.pending_action.needs_typed_name


def test_hard_blocked_gets_clear_feedback(agent):
    r = agent.ask("force remove visual c++")
    assert r.pending_action is None and "can't remove" in r.text and "say 'yes'" in r.text
    r = agent.ask("delete visual c++")
    assert r.pending_action is None and "can't uninstall" in r.text


def test_force_unknown_app_is_not_a_silent_no(agent):
    r = agent.ask("force remove photoshop")
    assert r.pending_action is None and "can't find" in r.text


def test_remove_plan_mentions_force(agent):
    r = agent.ask("delete zeta")
    assert r.pending_action.kind == "remove_app" and "force remove Zeta Video Editor" in r.text


def test_actions_route_direct(ctx, conn, home):
    r = actions.route(ctx, conn, "force remove zeta")
    assert r.pending.kind == "force_remove" and r.pending.summary.startswith("Force removing")


# --------------------------------------------------------------------------- #
# The same wiring against the real linis.core.force_remove (sandbox only)
# --------------------------------------------------------------------------- #
@pytest.fixture
def real_home(home):
    f = home / ".sandbox_installed_apps.json"
    data = json.loads(f.read_text())
    for a in data:
        a["reg_key"] = "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\" + a["name"]
    f.write_text(json.dumps(data))
    return home


def test_real_force_remove_through_the_api(ctx, real_home):
    pytest.importorskip("linis.core.force_remove")
    from linis.core import cleanup

    a = Api(ctx, opener=lambda t: None)
    try:
        a.apps_list(True)
        p = a.force_plan("zeta")
        assert "error" not in p, p
        assert any(w["path"].endswith("Projects") for w in p["work"]) and p["items"]
        assert "error" in a.force_remove("python")                         # dev tool, no typed name
        assert "error" in a.force_remove(VCPP, VCPP, "delete")             # never
        r = a.force_remove("zeta")
        assert "error" not in r, r
        assert r["moved"] and not r["cancelled"]
        data = real_home / "AppData" / "Local" / "ZetaVideo"
        assert (data / "User Data" / "Projects" / "wedding" / "clip.mp4").exists()      # their work stays
        assert not (real_home / "Programs" / "ZetaVideo" / "zeta.exe").exists()
        assert "Zeta Video Editor" not in [x["name"] for x in a.apps_list()["apps"]]
        if r["batch_id"]:
            a._run(lambda: cleanup.undo(ctx, a.conn, r["batch_id"]))     # leave the real bin clean
    finally:
        a.close()


def test_real_cli_force_flag(real_home):
    pytest.importorskip("linis.core.force_remove")
    run(real_home, "apps", "--refresh")
    r = run(real_home, "apps", "uninstall", "zeta", "--force", input="n\n")
    assert "Force remove" in r.output and "Cancelled" in r.output
    assert (real_home / "Programs" / "ZetaVideo" / "zeta.exe").exists()
