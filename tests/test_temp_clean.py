"""Old temp files (temp_clean, inuse, temp_helper): sandbox + fake files only (PRD S24)."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from linis.core import cleanup, recyclebin, temp_clean, temp_helper
from linis.core.inuse import InUse, Proc
from linis.devtools.sandbox import set_times

DAY = 86400
NOW = time.time()


def age(p: Path, days: float) -> None:
    """Make a file/folder tree look ``days`` old (mtime and creation time)."""
    t = NOW - days * DAY
    items = [p] if p.is_file() else [*sorted(p.rglob("*"), reverse=True), p]
    for x in items:
        set_times(x, created=t, modified=t)


def mk(root: Path, rel: str, size: int = 1000, days: float = 40) -> Path:
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"x" * size)
    age(f, days)
    return f


def nobody() -> InUse:
    return InUse(procs=[], rm=lambda paths: [])


@pytest.fixture
def temp(ctx) -> Path:
    t = temp_clean.user_temp(ctx)
    for x in t.iterdir():  # the sandbox's own fake file: start clean
        x.unlink() if x.is_file() else None
    return t


def names(plan, root: Path) -> set[str]:
    return {os.path.relpath(i.path, root) for i in plan.items}


# ------------------------------------------------------------------ plan
@pytest.mark.parametrize("days,expect", [
    (1, {"a2", "a5", "a10", "a40"}), (3, {"a5", "a10", "a40"}), (7, {"a10", "a40"}),
    (30, {"a40"}), (0, {"a2", "a5", "a10", "a40", "new"}),
])
def test_each_cutoff(ctx, conn, temp, days, expect):
    for d in (2, 5, 10, 40):
        mk(temp, f"a{d}/f.bin", days=d)
    (temp / "new").mkdir()
    (temp / "new" / "f.bin").write_bytes(b"x" * 10)        # brand new
    p = temp_clean.plan(ctx, conn, days=days, inuse=nobody(), now=time.time())
    assert names(p, temp) == expect
    assert all(i.selected for i in p.items)


def test_mixed_folder_is_split_into_old_subtrees(ctx, conn, temp):
    mk(temp, "mix/old1/a.bin", 500)
    mk(temp, "mix/old2/b.bin", 700)
    mk(temp, "mix/oldfile.bin", 100)
    (temp / "mix" / "fresh").mkdir()
    (temp / "mix" / "fresh" / "c.bin").write_bytes(b"x" * 50)
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW)
    assert names(p, temp) == {r"mix\old1", r"mix\old2", r"mix\oldfile.bin"}
    assert p.old_bytes == 1300
    assert p.new_bytes == 50


def test_old_is_newest_of_mtime_and_ctime(ctx, conn, temp):
    f = mk(temp, "x/f.bin")
    set_times(f, created=NOW, modified=NOW - 90 * DAY)      # copied in today, old mtime
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW)
    assert p.items == []


def test_junctions_are_never_followed(ctx, conn, temp, tmp_path):
    outside = tmp_path / "outside"
    mk(outside, "precious.bin", 5000)
    mk(temp, "j/keep.bin")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(temp / "j" / "link"), str(outside)], check=True,
                   capture_output=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(temp / "toplink"), str(outside)], check=True,
                   capture_output=True)
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW)
    paths = names(p, temp)
    assert "toplink" not in paths and "j" not in paths            # j holds a link: not one piece
    assert r"j\keep.bin" in paths
    assert p.links >= 2
    ids = [i.id for i in p.items]
    temp_clean.execute(ctx, conn, p, ids, "permanent", inuse=nobody())
    assert (outside / "precious.bin").exists()
    assert (temp / "toplink").exists()


def test_linis_data_and_never_folders_are_left(ctx, conn, temp, monkeypatch):
    mk(temp, "keepme/f.bin")
    mk(temp, "go/f.bin")
    temp_clean.add_never(conn, str(temp / "keepme"))
    # Linis's data folder placed inside Temp must never be offered
    object.__setattr__(ctx, "data_dir", temp / "linisdata")
    mk(temp, "linisdata/linis.db")
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW)
    assert names(p, temp) == {"go"}
    assert p.never_bytes == 2000


def test_in_use_by_running_exe_name_or_open_file(ctx, conn, temp):
    mk(temp, "tool/app.exe")
    mk(temp, "Discord/cache.bin")
    mk(temp, "held/doc.bin")
    mk(temp, "free/f.bin")
    procs = [Proc(1, "app.exe", str(temp / "tool" / "app.exe")), Proc(2, "Discord.exe", "")]
    held = str(temp / "held" / "doc.bin")
    iu = InUse(procs=procs, rm=lambda paths: ["Word"] if held in paths else [])
    p = temp_clean.plan(ctx, conn, days=7, inuse=iu, now=NOW)
    assert names(p, temp) == {"free"}
    whys = {d["name"]: d["why"] for d in p.in_use}
    assert "running from here" in whys["tool"]
    assert "Discord" in whys["Discord"]
    assert "Word" in whys["held"]
    assert p.in_use_bytes == 3000


def test_always_folders_go_at_any_age(ctx, conn, temp):
    (temp / "builds").mkdir()
    (temp / "builds" / "new.bin").write_bytes(b"x" * 10)
    temp_clean.set_setting(conn, "always", [str(temp / "builds")])
    p = temp_clean.plan(ctx, conn, days=30, inuse=nobody(), now=NOW)
    assert names(p, temp) == {"builds"}


def test_sizes_and_biggest_sources(ctx, conn, temp):
    mk(temp, "vs_setup_1/a.dll", 3000)
    mk(temp, "vs_setup_1/b.dll", 2000)
    mk(temp, "small/x.bin", 10)
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW)
    top = p.sources[0]
    assert (top.name, top.size, top.old_bytes, top.owner) == ("vs_setup_1", 5000, 5000, "Visual Studio installer")
    item = p.items[0]
    assert (item.size, item.files, item.top) == (5000, 2, "vs_setup_1")
    assert p.total_bytes == 5010 and p.total_files == 3


def test_plan_is_read_only_and_cancel_works(ctx, conn, temp):
    for k in range(5):
        mk(temp, f"d{k}/f.bin")
    before = sorted(str(x) for x in temp.rglob("*"))
    seen = []
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW,
                        progress=lambda i, n, name: seen.append(i), cancel=lambda: len(seen) >= 2)
    assert p.cancelled and len(p.items) <= 2
    assert sorted(str(x) for x in temp.rglob("*")) == before


def test_plan_saves_and_loads(ctx, conn, temp):
    mk(temp, "a/f.bin")
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW)
    temp_clean.save(ctx, p)
    q = temp_clean.load(ctx)
    assert q.items[0].path == p.items[0].path and q.days == 7
    assert temp_clean.summary(ctx)["old_bytes"] == p.old_bytes


def test_settings_are_validated(conn):
    with pytest.raises(ValueError):
        temp_clean.set_setting(conn, "older_days", 5)
    with pytest.raises(ValueError):
        temp_clean.set_setting(conn, "destination", "nowhere")
    with pytest.raises(KeyError):
        temp_clean.set_setting(conn, "roots", [])
    s = temp_clean.set_setting(conn, "older_days", 3)
    assert s["older_days"] == 3 and s["destination"] == "permanent" and s["windows"] is False


# ------------------------------------------------------------------ execute
def test_execute_deletes_only_selected_ids(ctx, conn, temp):
    mk(temp, "a/f.bin", 100)
    mk(temp, "b/f.bin", 200)
    mk(temp, "c.tmp", 300)
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW)
    pick = [i.id for i in p.items if i.path.endswith(("a", "c.tmp"))] + [9999]
    res = temp_clean.execute(ctx, conn, p, pick, "permanent", inuse=nobody())
    assert not (temp / "a").exists() and not (temp / "c.tmp").exists()
    assert (temp / "b" / "f.bin").exists()
    assert res.bytes_removed == 400 and len(res.deleted) == 2
    rows = conn.execute("SELECT status, note FROM batch_items WHERE batch_id = ?", (res.batch_id,)).fetchall()
    assert [r["status"] for r in rows] == ["deleted_permanently"] * 2
    b = conn.execute("SELECT * FROM batches WHERE id = ?", (res.batch_id,)).fetchone()
    assert (b["label"], b["status"], b["total_bytes"]) == ("Old temporary files", "done", 400)
    assert "Deleted" in res.message


def test_undo_says_plainly_it_cannot_restore(ctx, conn, temp):
    mk(temp, "a/f.bin")
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW)
    res = temp_clean.execute(ctx, conn, p, [p.items[0].id], "permanent", inuse=nobody())
    u = cleanup.undo(ctx, conn, res.batch_id)
    assert not u.restored
    assert "old temporary file" in u.failed[0][1] and "can't undo" in u.failed[0][1]


def test_changed_since_scan_is_skipped(ctx, conn, temp):
    mk(temp, "a/f.bin")
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW)
    (temp / "a" / "new.bin").write_bytes(b"x")               # a program used it again
    res = temp_clean.execute(ctx, conn, p, [p.items[0].id], "permanent", inuse=nobody())
    assert (temp / "a" / "f.bin").exists()
    assert "changed since the scan" in res.skipped[0][1]


def test_in_use_at_delete_time_is_skipped(ctx, conn, temp):
    mk(temp, "a/f.bin")
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW)
    iu = InUse(procs=[], rm=lambda paths: ["Setup"])
    res = temp_clean.execute(ctx, conn, p, [p.items[0].id], "permanent", inuse=iu)
    assert (temp / "a" / "f.bin").exists() and "in use" in res.skipped[0][1]


def test_locked_file_is_left_and_reported(ctx, conn, temp):
    mk(temp, "a/free.bin", 100)
    locked = mk(temp, "a/locked.bin", 100)
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW)
    import msvcrt  # noqa: F401  (Windows: an open handle without share-delete blocks deletion)
    import ctypes
    k32 = ctypes.WinDLL("kernel32")
    k32.CreateFileW.restype = ctypes.c_void_p
    h = k32.CreateFileW(str(locked), 0x80000000, 1, None, 3, 0x80, None)   # GENERIC_READ, share read only
    try:
        res = temp_clean.execute(ctx, conn, p, [p.items[0].id], "permanent", inuse=nobody())
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))
    assert locked.exists() and not (temp / "a" / "free.bin").exists()
    assert res.locked_files == 1 and res.partial
    assert "in use were left" in res.message


def test_outside_root_and_tampered_plan_are_refused(ctx, conn, temp, tmp_path):
    victim = mk(tmp_path / "elsewhere", "v.bin")
    mk(temp, "a/f.bin")
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW)
    p.items[0].path = str(victim)                            # a tampered plan file
    res = temp_clean.execute(ctx, conn, p, [p.items[0].id], "permanent", inuse=nobody())
    assert victim.exists() and "not inside its Temp folder" in res.skipped[0][1]
    p.items[0].path = str(temp)                              # the Temp folder itself
    res = temp_clean.execute(ctx, conn, p, [p.items[0].id], "permanent", inuse=nobody())
    assert temp.exists() and res.skipped


def test_never_list_added_after_scan_is_respected(ctx, conn, temp):
    mk(temp, "a/f.bin")
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW)
    temp_clean.add_never(conn, str(temp / "a"))
    res = temp_clean.execute(ctx, conn, p, [p.items[0].id], "permanent", inuse=nobody())
    assert (temp / "a" / "f.bin").exists() and "Never" in res.skipped[0][1]


def test_cancel_stops_between_files(ctx, conn, temp):
    for k in range(10):
        mk(temp, f"big/f{k}.bin", 10)
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW)
    calls = {"n": 0}

    def cancel():
        calls["n"] += 1
        return calls["n"] > 4                               # a few files in, mid-item
    res = temp_clean.execute(ctx, conn, p, [p.items[0].id], "permanent", inuse=nobody(), cancel=cancel)
    left = list((temp / "big").glob("*.bin"))
    assert res.cancelled and 0 < len(left) < 10
    assert "Stopped early" in res.message


def test_recycle_mode_uses_the_bin(ctx, conn, temp):
    mk(temp, "a/f.bin", 100)
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW)
    res = temp_clean.execute(ctx, conn, p, [p.items[0].id], "recycle", inuse=nobody())
    assert res.recycled and not (temp / "a").exists()
    row = conn.execute("SELECT status FROM batch_items WHERE batch_id = ?", (res.batch_id,)).fetchone()
    assert row["status"] == "recycled"
    u = cleanup.undo(ctx, conn, res.batch_id)
    assert u.restored and (temp / "a" / "f.bin").exists()


def _small_bin(monkeypatch, size):
    monkeypatch.setattr(recyclebin, "capacity", lambda drive="C:": recyclebin.BinCapacity(size, 0, False, "test"))


def test_recycle_overflow_asks_first_and_no_deletes_nothing(ctx, conn, temp, monkeypatch):
    mk(temp, "a/f.bin", 5000)
    _small_bin(monkeypatch, 1000)
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW)
    asked = []
    res = temp_clean.execute(ctx, conn, p, [p.items[0].id], "recycle", inuse=nobody(),
                             ask_overflow=lambda b: asked.append(b) or False)
    assert asked == [5000] and res.declined
    assert (temp / "a" / "f.bin").exists()
    assert res.message == "Nothing was deleted."


def test_recycle_overflow_yes_recycles_what_fits_and_deletes_the_rest(ctx, conn, temp, monkeypatch):
    mk(temp, "small/f.bin", 500)
    mk(temp, "huge/f.bin", 5000)
    _small_bin(monkeypatch, 1000)
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW)
    res = temp_clean.execute(ctx, conn, p, [i.id for i in p.items], "recycle", inuse=nobody(),
                             ask_overflow=lambda b: True)
    assert [os.path.basename(x) for x, _ in res.recycled] == ["small"]
    assert [os.path.basename(x) for x, _ in res.deleted] == ["huge"]
    statuses = {r["status"] for r in conn.execute("SELECT status FROM batch_items WHERE batch_id = ?",
                                                    (res.batch_id,))}
    assert statuses == {"recycled", "deleted_permanently"}


def test_real_space_freed_comes_from_the_drive(ctx, conn, temp, monkeypatch):
    mk(temp, "a/f.bin", 100)
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW)
    frees = iter([1000, 1100])
    monkeypatch.setattr(temp_clean, "_free", lambda c, path: next(frees))
    object.__setattr__(ctx, "sandbox", False)
    res = temp_clean.execute(ctx, conn, p, [p.items[0].id], "permanent", inuse=nobody())
    assert res.bytes_freed == 100 and res.free_after == 1100


# ------------------------------------------------------------------ Windows\Temp helper
def test_windows_temp_goes_through_the_helper(ctx, conn, temp):
    wt = temp_clean.windows_temp(ctx)
    mk(wt, "old/f.bin", 300)
    temp_clean.set_setting(conn, "windows", True)
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW)
    item = next(i for i in p.items if i.root == str(wt))
    calls = []

    def elevate(job):
        calls.append(job)
        return temp_helper.main([job], ctx=ctx)
    res = temp_clean.execute(ctx, conn, p, [item.id], "permanent", inuse=nobody(), elevate=elevate)
    assert calls and not (wt / "old").exists()
    assert res.bytes_removed == 300
    assert not list((ctx.data_dir / "jobs").glob("temp-*"))      # job files cleaned up


def test_windows_temp_declined_prompt_is_skipped(ctx, conn, temp):
    wt = temp_clean.windows_temp(ctx)
    mk(wt, "old/f.bin")
    p = temp_clean.plan(ctx, conn, days=7, inuse=nobody(), now=NOW, include_windows=True)
    res = temp_clean.execute(ctx, conn, p, [p.items[0].id], "permanent", inuse=nobody(),
                             elevate=lambda job: temp_helper.DECLINED)
    assert (wt / "old" / "f.bin").exists() and "declined" in res.skipped[0][1]


def test_helper_refuses_paths_outside_windows_temp(ctx, tmp_path):
    victim = mk(tmp_path / "x", "v.bin")
    jd = ctx.data_dir / "jobs"
    jd.mkdir(parents=True, exist_ok=True)
    job = jd / "temp-1.json"
    job.write_text(json.dumps({"kind": "temp", "version": 1, "sandbox": str(ctx.home), "cutoff": NOW,
                               "paths": [str(victim)]}))
    assert temp_helper.main([str(job)], ctx=ctx) == 2
    assert victim.exists()
    stray = tmp_path / "temp-2.json"                          # a job file outside the jobs folder
    stray.write_text(job.read_text())
    assert temp_helper.main([str(stray)], ctx=ctx) == 2


def test_safety_check_path_is_not_loosened(ctx):
    from linis.core import safety

    assert safety.check_path(temp_clean.user_temp(ctx) / "x.tmp", ctx).blocked


def test_open_files_are_found_with_few_restart_manager_calls():
    calls = []

    def rm(paths):
        calls.append(len(paths))
        return ["Word"] if "g37/f3" in paths else []
    groups = [[f"g{k}/f{j}" for j in range(5)] for k in range(400)]     # 2,000 files
    busy = InUse(procs=[], rm=rm).open_in_many(groups)
    assert busy == {37: "open in Word"}
    assert len(calls) < 30                                            # not one call per item


def test_dll_loaded_by_a_running_program_means_in_use(ctx, conn, temp):
    dll = mk(temp, "unpacked/helper.dll")
    mk(temp, "other/f.bin")
    iu = InUse(procs=[], rm=lambda paths: [], modules=[(str(dll), "Setup.exe")])
    p = temp_clean.plan(ctx, conn, days=7, inuse=iu, now=NOW)
    assert names(p, temp) == {"other"}
    assert "Setup.exe has a file from here loaded" in p.in_use[0]["why"]


def test_held_probe_is_read_only_and_sees_open_files(tmp_path):
    from linis.core import inuse

    f = tmp_path / "f.bin"
    f.write_bytes(b"abc")
    assert inuse.held(str(f)) is False
    with open(f, "rb"):
        assert inuse.held(str(f)) is True          # Python opens without share-delete
    assert f.read_bytes() == b"abc"


def test_fixed_folders_are_looked_up_once_per_cleanup_not_per_item(ctx, conn, monkeypatch):
    from linis.core import cleanup, config

    temp = temp_clean.user_temp(ctx)
    for i in range(40):
        f = temp / f"old{i}.tmp"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x")
    monkeypatch.setattr(temp_clean, "_ftime", lambda st: st.st_mtime - 90 * 86400)
    plan = temp_clean.plan(ctx, conn, days=7)
    calls, real = [], config.canonical

    def counting(path):
        calls.append(str(path))
        return real(path)

    monkeypatch.setattr(config, "canonical", counting)          # used by cleanup._hard_refusal
    monkeypatch.setattr(temp_clean, "canonical", counting)
    ids = [it.id for it in plan.items]
    res = temp_clean.execute(ctx, conn, plan, ids, "permanent")
    assert len(ids) >= 40 and len(res.deleted) == len(ids)
    # two lookups per item (the item itself), plus the fixed folders once; before it was about 40 per item
    assert len(calls) <= 2 * len(ids) + 40, len(calls)
    # and a cached lookup never changes the answer
    for bad in (ctx.home, ctx.appdata, temp.parent):
        assert cleanup._hard_refusal(ctx, bad, {}) == cleanup._hard_refusal(ctx, bad) is not None
