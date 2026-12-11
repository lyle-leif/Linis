"""Removing an app and its leftovers: every step after the human's answer; nothing else touched."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from linis.core import apps, cleanup, recyclebin
from linis.cli import app_removal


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
    _write(data / "GPUCache" / "g.bin", 5_000)
    _write(data / "settings.json", 100)
    _write(sandbox / "Programs" / "Python" / "python.exe", 1000)
    return sandbox


class Script:
    """Answers the prompts in order; records them."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.answers.pop(0) if self.answers else ""


def _uninstaller_removes(home: Path, monkeypatch, *, removes: bool = True):
    real = apps.uninstall
    calls = []

    def fake(ctx, app, **kw):
        def runner(cmd):
            calls.append(cmd)
            if removes:
                f = home / ".sandbox_installed_apps.json"
                f.write_text(json.dumps([a for a in json.loads(f.read_text()) if a["name"] != app.name]))
            return 0
        return real(ctx, app, runner=runner, timeout=0, poll=0, sleep=lambda s: None)

    monkeypatch.setattr(apps, "uninstall", fake)
    return calls


@pytest.fixture
def undo_after(ctx, conn):
    yield
    for b in conn.execute("SELECT id FROM batches").fetchall():
        cleanup.undo(ctx, conn, b["id"])   # leave the real Recycle Bin clean


def test_keep_work_removes_app_but_keeps_projects(ctx, conn, home, monkeypatch, undo_after):
    calls = _uninstaller_removes(home, monkeypatch)
    ask = Script("2", "y", "")          # keep work, move leftovers, don't purge
    app_removal.remove_app_flow(ctx, conn, "zeta", ask=ask)
    assert calls == [["zeta-uninstall.exe"]]
    data = home / "AppData" / "Local" / "ZetaVideo"
    assert (data / "User Data" / "Projects" / "wedding" / "clip.mp4").exists()
    assert not (data / "GPUCache").exists() and not (data / "User Data" / "Cache").exists()
    assert not (data / "settings.json").exists()
    assert any("Recycle Bin" in p for p in ask.prompts)


def test_remove_all_after_y_goes_to_bin_and_undo_restores(ctx, conn, home, monkeypatch):
    _uninstaller_removes(home, monkeypatch)
    app_removal.remove_app_flow(ctx, conn, "zeta", ask=Script("1", "y", ""))
    data = home / "AppData" / "Local" / "ZetaVideo"
    assert not data.exists()
    bid = conn.execute("SELECT MAX(id) FROM batches").fetchone()[0]
    r = cleanup.undo(ctx, conn, bid)
    assert (data / "User Data" / "Projects" / "wedding" / "clip.mp4").exists() and not r.failed


def test_still_installed_deletes_nothing(ctx, conn, home, monkeypatch):
    _uninstaller_removes(home, monkeypatch, removes=False)
    spy = []
    monkeypatch.setattr(cleanup, "recycle_paths", lambda *a, **k: spy.append(a))
    app_removal.remove_app_flow(ctx, conn, "zeta", ask=Script("1", "", "y"))
    assert spy == [] and (home / "AppData" / "Local" / "ZetaVideo" / "settings.json").exists()


def test_cancel_and_protected(ctx, conn, home, monkeypatch):
    calls = _uninstaller_removes(home, monkeypatch)
    app_removal.remove_app_flow(ctx, conn, "zeta", ask=Script("n"))
    app_removal.remove_app_flow(ctx, conn, "python", ask=Script("1", "y"))
    assert calls == []


def test_running_program_blocks(ctx, conn, home, monkeypatch):
    _uninstaller_removes(home, monkeypatch)
    monkeypatch.setattr(apps, "running_in", lambda folders, processes=None: [(42, "zeta-helper.exe")])
    spy = []
    monkeypatch.setattr(cleanup, "recycle_paths", lambda *a, **k: spy.append(a))
    app_removal.remove_app_flow(ctx, conn, "zeta", ask=Script("1", "y", "y"))
    assert spy == []


def test_too_big_for_bin_needs_typed_delete(ctx, conn, home, monkeypatch):
    _uninstaller_removes(home, monkeypatch)
    monkeypatch.setattr(recyclebin, "capacity",
                        lambda drive="C:": recyclebin.BinCapacity(1000, 0, False, "test"))
    sent = []
    monkeypatch.setattr(recyclebin, "send2trash", lambda p: sent.append(p))
    app_removal.remove_app_flow(ctx, conn, "zeta", ask=Script("1", "y"))     # y is not "delete"
    assert sent == [] and (home / "AppData" / "Local" / "ZetaVideo" / "settings.json").exists()


def test_clear_cache_only(ctx, conn, home, monkeypatch, undo_after):
    calls = _uninstaller_removes(home, monkeypatch)
    app_removal.remove_app_flow(ctx, conn, "zeta", mode="cache", ask=Script("y", ""))
    data = home / "AppData" / "Local" / "ZetaVideo"
    assert calls == []
    assert not (data / "GPUCache").exists() and not (data / "User Data" / "Cache").exists()
    assert (data / "settings.json").exists() and (data / "User Data" / "Projects" / "wedding" / "clip.mp4").exists()


def test_repo_inside_leftovers_is_kept(ctx, conn, home, monkeypatch):
    (home / "AppData" / "Local" / "ZetaVideo" / "mycode" / ".git").mkdir(parents=True)
    rep = apps.build_report(ctx)
    z = next(a for a in rep.apps if a.name == "Zeta Video Editor")
    t = apps.removal_targets(ctx, z, report=rep)
    assert t and all(not lo.ok and "code project" in lo.reason for lo in t if "ZetaVideo" in lo.path)


def test_vendor_parent_is_never_a_target(ctx, home):
    (home / "AppData" / "Local" / "Zeta" / "Video Editor").mkdir(parents=True)
    a = apps.App("Zeta Video Editor", publisher="Zeta Inc.")
    assert apps._vendor_parent(str(home / "AppData" / "Local" / "Zeta"), a)
    assert not apps._vendor_parent(str(home / "AppData" / "Local" / "Zeta" / "Video Editor"), a)


def test_waits_for_async_uninstaller(ctx, home):
    f = home / ".sandbox_installed_apps.json"
    polls = []

    def sleep(s):
        polls.append(s)
        if len(polls) == 2:   # the helper process finishes a bit later
            f.write_text(json.dumps([a for a in json.loads(f.read_text()) if a["name"] != "Zeta Video Editor"]))

    rep = apps.build_report(ctx)
    z = next(a for a in rep.apps if a.name == "Zeta Video Editor")
    res = apps.uninstall(ctx, z, runner=lambda c: 0, timeout=60, poll=1, sleep=sleep)
    assert res.gone and len(polls) == 2


def test_work_and_cache_detection(home):
    data = str(home / "AppData" / "Local" / "ZetaVideo")
    work = [Path(p).name for p, _ in apps.user_work(data)]
    assert work == ["Projects"]
    cache = sorted(Path(p).name for p, _ in apps.cache_folders(data))
    assert cache == ["Cache", "GPUCache"]
    keep = apps.split_around(data, [str(Path(data) / "User Data" / "Projects")])
    assert str(Path(data) / "User Data" / "Projects") not in keep and str(Path(data) / "GPUCache") in keep


def test_cache_only_refuses_protected_apps(ctx, conn, home, monkeypatch):
    spy = []
    monkeypatch.setattr(cleanup, "recycle_paths", lambda *a, **k: spy.append(a))
    _write(home / "AppData" / "Local" / "Python" / "Cache" / "x.bin", 1000)
    app_removal.remove_app_flow(ctx, conn, "python", mode="cache", ask=Script("y", "y"))
    assert spy == []


def test_publisher_folder_is_kept_even_in_cache_mode(ctx, home):
    # "Lenovo Now" by Lenovo: AppData\Local\Lenovo also holds other Lenovo apps.
    f = home / ".sandbox_installed_apps.json"
    f.write_text(json.dumps(json.loads(f.read_text()) + [
        {"name": "Acme Now", "publisher": "Acme", "uninstall": "acme-un.exe"}]))
    _write(home / "AppData" / "Local" / "Acme" / "Vantage" / "Cache" / "v.bin", 4000)
    _write(home / "AppData" / "Local" / "Acme" / "now.json", 10)
    rep = apps.build_report(ctx)
    a = next(x for x in rep.apps if x.name == "Acme Now")
    full = apps.removal_targets(ctx, a, report=rep)
    cache = apps.removal_targets(ctx, a, cache_only=True, report=rep)
    assert full and all(not lo.ok for lo in full)
    assert all(not lo.ok for lo in cache)          # its Vantage\Cache is never offered


def test_stale_report_never_starts_removal(ctx, conn, home, monkeypatch):
    calls = _uninstaller_removes(home, monkeypatch)
    rep = apps.build_report(ctx)
    apps.save(ctx, rep)
    f = home / ".sandbox_installed_apps.json"     # the app updated and is now listed under another name
    data = json.loads(f.read_text())
    data[0]["name"] = "Zeta Video Editor 2"
    f.write_text(json.dumps(data))
    app_removal.remove_app_flow(ctx, conn, "Zeta Video Editor", ask=Script("1", "y"))
    assert calls == [] and (home / "AppData" / "Local" / "ZetaVideo" / "settings.json").exists()
