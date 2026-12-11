"""Force remove: an app whose uninstaller won't run goes to the Recycle Bin (undoable),
its registry entry is backed up first, and nothing protected is ever touched.

Only fake files in the test's sandbox; the 'registry' is a fake (never reg.exe)."""

from __future__ import annotations

import _winapi
import json
import struct
from pathlib import Path

import pytest

from linis.core import apps, cleanup, force_helper, force_remove, recyclebin
from linis.core.force_remove import ForceRefused

HKCU_KEY = "HKCU\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\ZetaVideo"
HKLM_KEY = "HKLM\\SOFTWARE\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\{1234-ZETA}"


def _write(p: Path, n: int) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * n)


def write_lnk(path: Path, target: str) -> None:
    """A minimal valid .lnk: header + LinkInfo with ANSI and Unicode local base paths."""
    clsid = bytes.fromhex("0114020000000000c000000000000046")
    header = struct.pack("<I16sI", 0x4C, clsid, 0x2 | 0x80) + b"\0" * (0x4C - 24)
    ansi = target.encode("mbcs", "replace") + b"\0"
    uni = target.encode("utf-16-le") + b"\0\0"
    hsize = 0x24
    lbp = hsize
    cps = lbp + len(ansi)
    lbpu = cps + 1
    cpsu = lbpu + len(uni)
    body = ansi + b"\0" + uni + b"\0\0"
    info = struct.pack("<9I", hsize + len(body), hsize, 1, 0, lbp, 0, cps, lbpu, cpsu) + body
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + info)


def _apps_json(home: Path) -> list[dict]:
    return json.loads((home / ".sandbox_installed_apps.json").read_text())


@pytest.fixture
def home(sandbox: Path, ctx) -> Path:
    fake = [{"name": "Zeta Video Editor", "publisher": "Zeta Inc.", "install_location": "AppData/Local/ZetaVideo/Apps",
             "uninstall": "zeta-uninstall.exe", "reg_key": HKCU_KEY},
            {"name": "Python 3.14.3 (64-bit)", "publisher": "PSF", "install_location": "Programs/Python",
             "uninstall": "py-uninstall.exe",
             "reg_key": "HKCU\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\Python3.14"}]
    (sandbox / ".sandbox_installed_apps.json").write_text(json.dumps(fake))
    data = sandbox / "AppData" / "Local" / "ZetaVideo"
    _write(data / "Apps" / "zeta.exe", 3000)
    _write(data / "Apps" / "resources" / "r.bin", 2000)
    _write(data / "User Data" / "Projects" / "wedding" / "clip.mp4", 50_000)
    _write(data / "User Data" / "Cache" / "c1.bin", 20_000)
    _write(data / "settings.json", 100)
    _write(sandbox / "Programs" / "Python" / "python.exe", 1000)
    exe = str(data / "Apps" / "zeta.exe")
    write_lnk(ctx.folders["Desktop"] / "Zeta.lnk", exe)
    write_lnk(ctx.folders["Desktop"] / "Notes.lnk", str(sandbox / "Documents" / "notes.txt"))
    menu = sandbox / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    write_lnk(menu / "Zeta" / "Zeta.lnk", exe)
    write_lnk(menu / "Zeta" / "Uninstall Zeta.lnk", str(data / "Apps" / "uninst.exe"))
    write_lnk(menu / "Mixed" / "Zeta Tools.lnk", exe)
    write_lnk(menu / "Mixed" / "Other.lnk", str(sandbox / "Programs" / "Other" / "o.exe"))
    return sandbox


@pytest.fixture
def no_running(monkeypatch):
    monkeypatch.setattr(apps, "running_in", lambda folders, processes=None: [])


@pytest.fixture
def undo_after(ctx, conn):
    yield
    for b in conn.execute("SELECT id FROM batches").fetchall():
        cleanup.undo(ctx, conn, b["id"])   # leave the real Recycle Bin clean


class SpyReg:
    """The sandbox fake registry, recording every call in order (shared with a log)."""

    def __init__(self, ctx, log: list, *, export_ok: bool = True):
        self.inner = force_remove.SandboxReg(ctx)
        self.log = log
        self.export_ok = export_ok

    def export(self, key, file):
        self.log.append(("export", key))
        return self.export_ok and self.inner.export(key, file)

    def delete(self, key):
        self.log.append(("delete", key))
        return self.inner.delete(key)

    def import_(self, file):
        self.log.append(("import", file))
        return self.inner.import_(file)


def _zeta(ctx):
    rep = apps.build_report(ctx)
    return rep, next(a for a in rep.apps if a.name == "Zeta Video Editor")


# --------------------------------------------------------------------------- #
def test_lnk_reader_finds_target(tmp_path):
    write_lnk(tmp_path / "a.lnk", r"C:\Some Folder\app.exe")
    assert force_remove.lnk_targets(tmp_path / "a.lnk") == [r"C:\Some Folder\app.exe"]
    (tmp_path / "bad.lnk").write_bytes(b"not a shortcut")
    assert force_remove.lnk_targets(tmp_path / "bad.lnk") == []


def test_plan_capcut_like_app(ctx, home, no_running):
    rep, z = _zeta(ctx)
    p = force_remove.plan(ctx, z, rep)
    data = home / "AppData" / "Local" / "ZetaVideo"
    menu = home / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    assert p.blocked is None and p.program_folder == str(data / "Apps")
    paths = {i.path: i for i in p.items if i.ok}
    assert paths[str(data / "Apps")].kind == "program"
    assert str(data / "settings.json") in paths and str(data / "User Data" / "Cache") in paths
    # the user's work is kept, never an item
    assert [Path(w).name for w, _ in p.work] == ["Projects"]
    assert not any("Projects" in x for x in paths)
    assert str(data) not in paths                       # split around the program folder and the work
    shortcuts = {x for x, i in paths.items() if i.kind == "shortcut"}
    assert shortcuts == {str(ctx.folders["Desktop"] / "Zeta.lnk"), str(menu / "Zeta"),
                         str(menu / "Mixed" / "Zeta Tools.lnk")}
    assert p.registry_key == HKCU_KEY and not p.needs_admin and not p.typed_name_required
    assert p.total == sum(i.size for i in p.items if i.ok) and p.too_big == []


def test_work_inside_program_folder_is_kept(ctx, home, no_running):
    apps_dir = home / "AppData" / "Local" / "ZetaVideo" / "Apps"
    _write(apps_dir / "Saves" / "slot1.sav", 500)
    _write(apps_dir / "resources" / "Templates" / "t.bin", 500)     # built-in, not the user's work
    rep, z = _zeta(ctx)
    p = force_remove.plan(ctx, z, rep)
    work = {w for w, _ in p.work}
    assert str(apps_dir / "Saves") in work and str(apps_dir / "resources" / "Templates") not in work
    program = {i.path for i in p.items if i.kind == "program"}
    assert str(apps_dir / "zeta.exe") in program and str(apps_dir / "resources") in program
    assert not any("Saves" in x for x in program)


def test_run_moves_backs_up_then_deletes_key_and_undo_restores(ctx, conn, home, no_running, monkeypatch,
                                                               undo_after):
    log: list = []
    real_recycle = cleanup.recycle_paths

    def recycle(*a, **k):
        log.append(("move",))
        return real_recycle(*a, **k)

    monkeypatch.setattr(cleanup, "recycle_paths", recycle)
    rep, z = _zeta(ctx)
    res = force_remove.run(ctx, conn, z, report=rep, reg=SpyReg(ctx, log))
    data = home / "AppData" / "Local" / "ZetaVideo"
    assert [x[0] for x in log] == ["export", "move", "delete"]     # backup first, delete last
    assert res.registry_removed and Path(res.registry_backup).is_file()
    assert not (data / "Apps").exists() and not (data / "settings.json").exists()
    assert (data / "User Data" / "Projects" / "wedding" / "clip.mp4").exists()
    assert not (ctx.folders["Desktop"] / "Zeta.lnk").exists() and (ctx.folders["Desktop"] / "Notes.lnk").exists()
    assert all(a["name"] != "Zeta Video Editor" for a in _apps_json(home))
    assert "Force removed Zeta Video Editor" in res.message and res.batch_id

    imported = []

    def importer(c, file, hklm):
        imported.append((file, hklm))
        return force_remove.SandboxReg(c).import_(file)

    monkeypatch.setattr(cleanup, "reg_importer", importer)
    u = cleanup.undo(ctx, conn, res.batch_id)
    assert not u.failed and u.registry_restored is True
    assert imported == [(res.registry_backup, False)]
    assert (data / "Apps" / "zeta.exe").exists() and (data / "settings.json").exists()
    assert (ctx.folders["Desktop"] / "Zeta.lnk").exists()
    assert any(a["name"] == "Zeta Video Editor" for a in _apps_json(home))


def test_backup_failure_changes_nothing(ctx, conn, home, no_running):
    log: list = []
    rep, z = _zeta(ctx)
    with pytest.raises(ForceRefused, match="back up"):
        force_remove.run(ctx, conn, z, report=rep, reg=SpyReg(ctx, log, export_ok=False))
    assert log == [("export", HKCU_KEY)]
    assert (home / "AppData" / "Local" / "ZetaVideo" / "Apps" / "zeta.exe").exists()
    assert conn.execute("SELECT COUNT(*) FROM batches").fetchone()[0] == 0


@pytest.mark.parametrize("app", [
    apps.App("Windows Feature Experience Pack", system_component=True),
    apps.App("Realtek High Definition Audio Driver", publisher="Realtek"),
    apps.App("Microsoft Visual C++ 2015-2022 Redistributable (x64)"),
])
def test_windows_parts_drivers_runtimes_are_blocked(ctx, conn, app):
    assert force_remove.plan(ctx, app).blocked
    with pytest.raises(ForceRefused, match="won't force remove"):
        force_remove.run(ctx, conn, app, reg=SpyReg(ctx, []))


def test_folder_hard_blocks(ctx, conn, home, monkeypatch, no_running):
    def blocked(loc: str) -> str | None:
        return force_remove.plan(ctx, apps.App("Zeta Video Editor", publisher="Zeta Inc.",
                                                install_location=loc)).blocked

    assert "whole drive" in blocked("C:\\")
    fake_windows = home / "FakeWindows"
    _write(fake_windows / "Zeta" / "zeta.exe", 10)
    monkeypatch.setattr(force_remove, "SYSTEM_ROOT", str(fake_windows))
    assert "inside Windows" in blocked(str(fake_windows / "Zeta"))
    assert "Windows" in force_remove.path_block(ctx, str(fake_windows / "Zeta" / "zeta.exe"))
    repo = home / "Programs" / "ZetaRepo"
    (repo / "src" / ".git").mkdir(parents=True)
    assert "code project" in blocked(str(repo))
    target = home / "Programs" / "ZetaReal"
    _write(target / "zeta.exe", 10)
    _winapi.CreateJunction(str(target), str(home / "Programs" / "ZetaLink"))
    assert "link" in blocked(str(home / "Programs" / "ZetaLink"))
    assert "whole system or personal folder" in blocked(str(home / "AppData" / "Local"))
    assert "Linis itself" in force_remove.path_block(ctx, str(ctx.data_dir))
    # an unrelated folder name is simply not taken as the program folder
    _write(home / "Programs" / "Unrelated" / "x.exe", 10)
    p = force_remove.plan(ctx, apps.App("Zeta Video Editor", install_location=str(home / "Programs" / "Unrelated")))
    assert p.blocked is None and p.program_folder is None
    with pytest.raises(ForceRefused):
        force_remove.run(ctx, conn, apps.App("Zeta Video Editor", install_location=str(home / "Programs" / "ZetaLink")),
                         reg=SpyReg(ctx, []))
    assert (target / "zeta.exe").exists()


def test_dev_tool_needs_exact_typed_name(ctx, conn, home, no_running, undo_after):
    rep = apps.build_report(ctx)
    py = next(a for a in rep.apps if a.name.startswith("Python"))
    assert force_remove.plan(ctx, py, rep).typed_name_required
    for wrong in ("", "python", "Python 3.14"):
        with pytest.raises(ForceRefused, match="exact name"):
            force_remove.run(ctx, conn, py, typed_name=wrong, report=rep, reg=SpyReg(ctx, []))
    assert (home / "Programs" / "Python" / "python.exe").exists()
    res = force_remove.run(ctx, conn, py, typed_name=" Python 3.14.3 (64-bit) ", report=rep, reg=SpyReg(ctx, []))
    assert res.moved and not (home / "Programs" / "Python").exists()


def test_running_app_is_refused(ctx, conn, home, monkeypatch):
    exe = str(home / "AppData" / "Local" / "ZetaVideo" / "Apps" / "zeta.exe")
    monkeypatch.setattr(apps, "running_in", lambda folders, processes=None: [(42, exe)])
    rep, z = _zeta(ctx)
    assert force_remove.plan(ctx, z, rep).running == [exe]
    log: list = []
    with pytest.raises(ForceRefused, match=r"zeta\.exe.*Close it first"):
        force_remove.run(ctx, conn, z, report=rep, reg=SpyReg(ctx, log))
    assert log == [] and Path(exe).exists()


def test_too_big_needs_confirm_delete(ctx, conn, home, monkeypatch, no_running):
    monkeypatch.setattr(recyclebin, "capacity", lambda drive="C:": recyclebin.BinCapacity(1000, 0, False, "test"))
    sent = []
    monkeypatch.setattr(recyclebin, "send2trash", lambda p: sent.append(p))   # nothing really moves
    data = home / "AppData" / "Local" / "ZetaVideo"
    rep, z = _zeta(ctx)
    p = force_remove.plan(ctx, z, rep)
    big = {x for x, _ in p.too_big}
    assert str(data / "Apps") in big and str(data / "User Data" / "Cache") in big
    res = force_remove.run(ctx, conn, z, report=rep, reg=SpyReg(ctx, []))
    assert not any(s in big for s in sent)
    assert (data / "Apps" / "zeta.exe").exists() and not res.registry_removed
    assert any(x == str(data / "Apps") and "not confirmed" in why for x, why in res.skipped)
    assert any(a["name"] == "Zeta Video Editor" for a in _apps_json(home))

    sent.clear()
    res = force_remove.run(ctx, conn, z, report=rep, reg=SpyReg(ctx, []), confirm_delete=True)
    assert not any(s in big for s in sent)
    assert str(data / "Apps") in {x for x, _ in res.permanent} and not (data / "Apps").exists()
    assert (data / "User Data" / "Projects" / "wedding" / "clip.mp4").exists()
    assert res.registry_removed        # the program folder is gone


def _hklm(home: Path) -> None:
    f = home / ".sandbox_installed_apps.json"
    data = json.loads(f.read_text())
    data[0]["reg_key"] = HKLM_KEY
    f.write_text(json.dumps(data))


def test_elevated_path_runs_helper_and_records_batch(ctx, conn, home, monkeypatch, no_running, undo_after):
    _hklm(home)
    log: list = []
    reg = SpyReg(ctx, log)
    jobs = []

    def elevate(job):
        jobs.append(json.loads(Path(job).read_text()))
        return force_helper.main([job], ctx=ctx, reg=reg)

    rep, z = _zeta(ctx)
    p = force_remove.plan(ctx, z, rep)
    assert p.needs_admin and p.registry_key == HKLM_KEY
    res = force_remove.run(ctx, conn, z, report=rep, reg=reg, elevate=elevate)
    data = home / "AppData" / "Local" / "ZetaVideo"
    assert jobs and jobs[0]["registry_key"] == HKLM_KEY and str(data / "Apps") in [x[0] for x in jobs[0]["paths"]]
    assert [x[0] for x in log] == ["export", "delete"]
    assert res.registry_removed and res.batch_id and not (data / "Apps").exists()
    assert {x for x, _ in res.moved} >= {str(data / "Apps"), str(data / "settings.json")}
    rows = conn.execute("SELECT status FROM batch_items WHERE batch_id = ?", (res.batch_id,)).fetchall()
    assert rows and all(r["status"] == "recycled" for r in rows)
    imported = []
    monkeypatch.setattr(cleanup, "reg_importer",
                        lambda c, f, hklm: imported.append(hklm) or force_remove.SandboxReg(c).import_(f))
    u = cleanup.undo(ctx, conn, res.batch_id)
    assert not u.failed and imported == [True] and (data / "Apps" / "zeta.exe").exists()
    assert any(a.get("reg_key") == HKLM_KEY for a in _apps_json(home))


def test_default_sandbox_elevation_runs_in_process(ctx, conn, home, no_running, undo_after):
    _hklm(home)
    rep, z = _zeta(ctx)
    res = force_remove.run(ctx, conn, z, report=rep)          # sandbox: fake registry, helper in-process
    assert res.registry_removed and res.moved and not res.cancelled


def test_uac_declined_changes_nothing(ctx, conn, home, no_running):
    _hklm(home)
    log: list = []
    rep, z = _zeta(ctx)
    res = force_remove.run(ctx, conn, z, report=rep, reg=SpyReg(ctx, log), elevate=lambda job: 1223)
    assert res.cancelled and res.batch_id is None and "declined" in res.message
    assert log == [] and (home / "AppData" / "Local" / "ZetaVideo" / "Apps" / "zeta.exe").exists()
    assert conn.execute("SELECT COUNT(*) FROM batches").fetchone()[0] == 0


def test_helper_refuses_tampered_job(ctx, conn, home, monkeypatch, no_running):
    _hklm(home)
    fake_windows = home / "FakeWindows"
    _write(fake_windows / "System32" / "important.dll", 10)
    monkeypatch.setattr(force_remove, "SYSTEM_ROOT", str(fake_windows))
    log: list = []
    reg = SpyReg(ctx, log)

    def evil(job):
        j = json.loads(Path(job).read_text())
        j["paths"].append([str(fake_windows / "System32"), 10, "data"])
        Path(job).write_text(json.dumps(j))
        return force_helper.main([job], ctx=ctx, reg=reg)

    rep, z = _zeta(ctx)
    with pytest.raises(ForceRefused, match="refused"):
        force_remove.run(ctx, conn, z, report=rep, reg=reg, elevate=evil)
    assert log == []      # not even the backup ran
    assert (fake_windows / "System32" / "important.dll").exists()
    assert (home / "AppData" / "Local" / "ZetaVideo" / "Apps" / "zeta.exe").exists()

    # hand-made jobs: a drive root, a repo, a job outside Linis's jobs folder
    jobs = force_remove.jobs_dir(ctx)
    jobs.mkdir(parents=True, exist_ok=True)
    (home / "Code" / ".git").mkdir(parents=True)
    for bad in ("C:\\", str(home / "Code")):
        jf = jobs / "bad.json"
        jf.write_text(json.dumps({"version": 1, "paths": [[bad, 0, "data"]], "registry_key": None,
                                  "sandbox": str(ctx.home)}))
        assert force_helper.main([str(jf)], ctx=ctx, reg=reg) == 2
        assert "refused" in json.loads((jobs / "bad.result.json").read_text())["error"]
    outside = home / "job.json"
    outside.write_text(json.dumps({"version": 1, "paths": [], "sandbox": str(ctx.home)}))
    assert force_helper.main([str(outside)], ctx=ctx, reg=reg) == 2
    assert (home / "Code" / ".git").is_dir() and log == []
