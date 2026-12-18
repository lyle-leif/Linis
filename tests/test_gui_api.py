"""Desktop app bridge: every safety rule is enforced in Python, whatever the page sends."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from linis.core import apps, cleanup, recyclebin
from linis.gui.api import Api


def _write(p: Path, n: int) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * n)


@pytest.fixture
def home(sandbox: Path) -> Path:
    fake = [{"name": "Zeta Video Editor", "publisher": "Zeta Inc.", "install_location": "Programs/ZetaVideo",
             "uninstall": "zeta-uninstall.exe"},
            {"name": "Python 3.14.3 (64-bit)", "publisher": "PSF", "install_location": "Programs/Python",
             "uninstall": "py-uninstall.exe"}]
    (sandbox / ".sandbox_installed_apps.json").write_text(json.dumps(fake))
    _write(sandbox / "Programs" / "ZetaVideo" / "zeta.exe", 3000)
    data = sandbox / "AppData" / "Local" / "ZetaVideo"
    _write(data / "User Data" / "Projects" / "wedding" / "clip.mp4", 50_000)
    _write(data / "User Data" / "Cache" / "c1.bin", 20_000)
    _write(data / "settings.json", 100)
    _write(sandbox / "Programs" / "Python" / "python.exe", 1000)
    return sandbox


@pytest.fixture
def api(ctx, home):
    opened = []
    removed = []

    def runner(cmd):
        removed.append(cmd)
        f = home / ".sandbox_installed_apps.json"
        f.write_text(json.dumps([a for a in json.loads(f.read_text()) if a["name"] != "Zeta Video Editor"]))
        return 0

    a = Api(ctx, opener=opened.append,
            uninstall_kwargs={"runner": runner, "timeout": 0, "poll": 0, "sleep": lambda s: None})
    a.opened, a.removed = opened, removed
    yield a
    for b in a._run(lambda: [dict(r) for r in a.conn.execute("SELECT id FROM batches")])["result"]:
        a._run(lambda b=b: cleanup.undo(ctx, a.conn, b["id"]))          # leave the real bin clean
    a.close()


def test_overview_and_read_only_pages(api, home):
    o = api.overview()
    assert "error" not in o and o["disk"]["total"] > 0 and o["version"]
    f = api.folder(str(home / "AppData" / "Local" / "ZetaVideo"))
    assert {i["name"] for i in f["items"]} >= {"User Data", "settings.json"}
    assert "error" in api.folder(str(home / "nope"))


def test_apps_list_and_plan(api):
    names = [a["name"] for a in api.apps_list(True)["apps"]]
    assert "Zeta Video Editor" in names
    p = api.app_plan("zeta")
    assert p["can_uninstall"] and [Path(w["path"]).name for w in p["work"]] == ["Projects"]
    assert p["cache_total"] > 0


def test_protected_app_is_refused_everywhere(api):
    api.apps_list(True)
    assert "won't uninstall" in api.app_uninstall("python")["error"]
    assert "won't touch" in api.leftovers("python", "cache")["error"]
    assert "won't touch" in api.move_leftovers("python", "cache", "delete")["error"]


def test_leftovers_need_the_app_gone_first(api, home):
    api.apps_list(True)
    assert "still installed" in api.leftovers("zeta", "all")["error"]
    assert "still installed" in api.move_leftovers("zeta", "all")["error"]
    assert (home / "AppData" / "Local" / "ZetaVideo" / "settings.json").exists()


def test_full_flow_keep_work(api, home):
    api.apps_list(True)
    r = api.app_uninstall("Zeta Video Editor")
    assert r["started"] and r["gone"] and api.removed == [["zeta-uninstall.exe"]]
    prev = api.leftovers("Zeta Video Editor", "keep_work")
    assert prev["total"] > 0 and not prev["too_big"]
    m = api.move_leftovers("Zeta Video Editor", "keep_work")
    data = home / "AppData" / "Local" / "ZetaVideo"
    assert m["moved"] and (data / "User Data" / "Projects" / "wedding" / "clip.mp4").exists()
    assert not (data / "settings.json").exists()
    assert "error" in api.bin_purge(m["batch_id"], "yes")              # typed word required
    assert any(b["id"] == m["batch_id"] for b in api.bin_list()["batches"])


def test_too_big_needs_typed_delete(api, home, monkeypatch):
    api.apps_list(True)
    api.app_uninstall("Zeta Video Editor")
    monkeypatch.setattr(recyclebin, "capacity", lambda drive="C:": recyclebin.BinCapacity(10, 0, False, "test"))
    sent = []
    monkeypatch.setattr(recyclebin, "send2trash", lambda p: sent.append(p))
    m = api.move_leftovers("Zeta Video Editor", "all", "y")
    assert sent == [] and m["skipped"] and not m["permanent"]
    assert (home / "AppData" / "Local" / "ZetaVideo" / "settings.json").exists()


def test_cache_mode_blocked_while_running(api, monkeypatch):
    api.apps_list(True)
    monkeypatch.setattr(apps, "running_in", lambda folders, processes=None: [(1, "C:\\x\\zeta.exe")])
    assert "running" in api.leftovers("zeta", "cache")["error"]


def test_open_target_allow_list(api, home):
    assert "error" in api.open_target("C:\\Windows\\System32\\cmd.exe")
    assert "error" in api.open_target("https://example.com")
    assert api.open_target("ms-settings:storagesense") == {"ok": True}
    assert api.open_target(str(home)) == {"ok": True}
    assert api.opened == ["ms-settings:storagesense", str(home)]


def test_clean_needs_confirmation(api):
    assert "error" in api.clean(False)
    assert "error" in api.clean("true")      # only the real boolean from the dialog counts
    assert "error" in api.clean(True)        # nothing ticked


def test_chat_actions_come_back_unarmed(api):
    api.apps_list(True)
    r = api.chat("delete zeta video editor")
    assert r["pending_action"]["kind"] == "remove_app" and r["pending_action"]["app"] == "Zeta Video Editor"
    assert api._agent.pending_action is None          # nothing stays armed on the Python side


def test_errors_are_plain_words(api):
    r = api.undo(999999)
    assert "error" in r


def test_webview_folder_is_per_process_and_sweeps_ended_ones(ctx):
    import os

    from linis.gui import app

    base = ctx.data_dir / "webview"
    for name in ("111", "222", "notes"):
        (base / name / "EBWebView").mkdir(parents=True)
    assert app.profile_dir(ctx, running=set()) == str(base / str(os.getpid()))
    assert (base / "111").exists()          # no process list: nothing is removed
    app.profile_dir(ctx, running={222, os.getpid()})
    assert not (base / "111").exists()
    assert (base / "222").exists() and (base / "notes").exists()


def test_disk_breakdown_groups_the_saved_report():
    from linis.core.storage import Entry, Section, StorageReport
    from linis.gui.api import disk_breakdown

    secs = [Section("Whole drive", "C:\\", 90, [Entry("C:\\Windows", 30), Entry("C:\\Users", 40), Entry("C:\\Stuff", 5),
                                              Entry("C:\\hiberfil.sys", 15)]),
            Section("Your profile", "C:\\Users\\me", 40, []),
            Section("AppData\\Local (app data and caches)", "C:\\Users\\me\\AppData\\Local", 12, []),
            Section("AppData\\Roaming (app settings)", "C:\\Users\\me\\AppData\\Roaming", 3, []),
            Section("Program Files", "C:\\Program Files", 8, []), Section("ProgramData", "C:\\ProgramData", 2, [])]
    rep = StorageReport(1.0, False, 200, 100, secs)
    got = {g["key"]: g["bytes"] for g in disk_breakdown(rep, 100)}
    assert got == {"windows": 30, "other": 5, "apps": 10, "files": 25, "appdata": 15, "hidden": 15}
    assert sum(got.values()) == 100
    assert disk_breakdown(None, 100) == []
    assert "hidden" not in {g["key"] for g in disk_breakdown(rep, 50)}   # never negative


def test_quick_chat_hint_flag_is_saved_and_nothing_else_leaks(api):
    assert api.ui_prefs_set({"quick_chat_seen": True})["quick_chat_seen"] is True
    assert api.ui_prefs()["quick_chat_seen"] is True
    assert "error" in api.ui_prefs_set({"quick_chat_seen": "yes", "evil": 1})      # only a real true is kept
    assert set(api.ui_prefs()) == {"quick_chat_seen"}
