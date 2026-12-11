"""linis storage: read-only, correct sums, Temp age buckets, never opens files."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from linis.cli.main import app
from linis.core import storage
from linis.devtools.sandbox import set_times

runner = CliRunner()


def snapshot(root: Path) -> dict:
    out = {}
    for r, d, fs in os.walk(root):
        for f in fs:
            p = Path(r) / f
            s = p.stat()
            out[str(p)] = (s.st_size, s.st_mtime_ns)
    return out


def test_measure_sums_sizes_and_counts(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "x.bin").write_bytes(b"1" * 1000)
    (tmp_path / "y.bin").write_bytes(b"1" * 500)
    size, files, _, errs = storage.measure(tmp_path)
    assert (size, files, errs) == (1500, 2, 0)
    assert storage.measure(tmp_path / "y.bin")[:2] == (500, 1)
    assert storage.measure(tmp_path / "missing")[3] == 1  # counted as unreadable, no crash


def test_junctions_are_not_followed(tmp_path):
    import subprocess

    real = tmp_path / "real"
    real.mkdir()
    (real / "big.bin").write_bytes(b"1" * 5000)
    area = tmp_path / "area"
    area.mkdir()
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(area / "link"), str(real)], capture_output=True)
    if r.returncode != 0:
        pytest.skip("cannot create a junction here")
    assert storage.measure(area)[:2] == (0, 0)  # not counted twice


def test_temp_age_buckets(tmp_path):
    now = time.time()
    for name, days, size in (("new", 1, 100), ("mid", 15, 200), ("old", 60, 400), ("ancient", 200, 800)):
        f = tmp_path / name
        f.write_bytes(b"1" * size)
        set_times(f, created=now - days * 86400, modified=now - days * 86400)
    _, _, ages, _ = storage.measure(tmp_path, age_buckets=True, now=now)
    assert dict(ages) == {"< 7 days": 100, "7-30 days": 200, "30-90 days": 400, "> 90 days": 800}


def test_report_on_sandbox_and_rollups(ctx, sandbox):
    rep = storage.build_report(ctx)
    titles = [s.title for s in rep.sections]
    assert titles[0] == "Your profile" and any("Local" in t for t in titles)
    prof = rep.sections[0]
    names = {Path(e.path).name for e in prof.entries}
    assert {"Downloads", "OneDrive", "AppData"} <= names
    # a section total equals the sum of everything below it
    real_total = sum(s.stat().st_size for s in sandbox.rglob("*") if s.is_file())
    assert abs(prof.total - real_total) < 100_000  # .linis db may grow while measuring
    dl = next(e for e in prof.entries if Path(e.path).name == "Downloads")
    assert dl.size == sum(f.stat().st_size for f in (sandbox / "Downloads").rglob("*") if f.is_file())
    assert dl.hint and "linis quick" in dl.hint
    assert rep.temp is not None and rep.temp.files == 1 and rep.temp.old_bytes == 100
    assert rep.drive_total is None  # sandbox: no real drive numbers


def test_report_never_modifies_anything(ctx, sandbox):
    before = snapshot(sandbox)
    storage.build_report(ctx)
    after = snapshot(sandbox)
    assert {k: v for k, v in before.items() if ".linis" not in k} == {k: v for k, v in after.items() if ".linis" not in k}


def test_never_opens_files(ctx, monkeypatch):
    import builtins

    real_open = builtins.open
    opened = []

    def spy(file, *a, **k):
        opened.append(str(file))
        return real_open(file, *a, **k)

    monkeypatch.setattr(builtins, "open", spy)
    storage.build_report(ctx)
    assert opened == []


def test_json_roundtrip_and_cache(ctx):
    rep = storage.build_report(ctx)
    storage.save(ctx, rep)
    back = storage.load(ctx)
    assert back is not None and back.sections[0].total == rep.sections[0].total
    assert back.temp.by_age == rep.temp.by_age


def test_hints_are_text_only_and_known():
    assert "Temporary files" in storage.hint_for(r"C:\Users\x\AppData\Local\Temp")
    assert "Play Games" in storage.hint_for(r"C:\Users\x\AppData\Local\Google\Play Games")
    assert "npm cache clean" in storage.hint_for(r"C:\Users\x\AppData\Local\npm-cache")
    assert storage.hint_for(r"C:\Users\x\Documents\mystuff") is None


def run(sandbox, *args):
    r = runner.invoke(app, ["--sandbox", str(sandbox), *args], env={"COLUMNS": "200"})
    return r.exit_code, " ".join(r.output.split())


def test_storage_cli(sandbox):
    code, out = run(sandbox, "storage", "--refresh")
    assert code == 0 and "Temp folder" in out and "Your profile" in out and "read-only" in out
    code, out = run(sandbox, "storage")  # served from the saved report
    assert code == 0 and "Measured just now" in out and "Measuring every folder" not in out
    code, out = run(sandbox, "storage", "--top", "2")
    assert code == 0


def test_storage_is_listed_in_help():
    r = runner.invoke(app, ["--help"], env={"COLUMNS": "200"})
    assert "storage" in r.output


def test_sparse_files_count_only_space_really_used(tmp_path):
    import subprocess

    f = tmp_path / "sparse.bin"
    f.write_bytes(b"x" * 1000)
    r = subprocess.run(["fsutil", "sparse", "setflag", str(f)], capture_output=True)
    if r.returncode != 0:
        pytest.skip("cannot make a sparse file here")
    with open(f, "r+b") as fh:
        fh.truncate(200 * 1024 * 1024)  # looks like 200 MB, occupies almost nothing
    assert f.stat().st_size == 200 * 1024 * 1024
    size, files, _, _ = storage.measure(tmp_path)
    assert files == 1 and size < 50 * 1024 * 1024  # far below the 200 MB it looks like (AV may touch a little)


def test_storage_in_folder_cli(sandbox):
    code, out = run(sandbox, "storage", "--in", str(sandbox / "Downloads"), "--top", "40")
    assert code == 0 and "Downloads" in out and "project.zip" in out
    code, out = run(sandbox, "storage", "--in", str(sandbox / "nope"))
    assert code == 1 and "not a folder" in out
