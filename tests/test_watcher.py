"""Downloads watcher — sandbox only, fake files only."""

from __future__ import annotations

import json
import os
import shutil
import threading
import time

import typer
from typer.testing import CliRunner

from linis.core import audit, scanner, watcher
from linis.core.watcher import Watcher


def _watcher(ctx, conn, **kw) -> Watcher:
    scanner.scan(ctx, conn)  # the user has scanned before (other folders matter for duplicates)
    kw.setdefault("interval", 0)
    w = Watcher(ctx, conn, **kw)
    assert w.poll() == []  # baseline: files already there are not reported
    return w


def _settle(w: Watcher, polls: int = 2) -> list[watcher.Event]:
    out = []
    for _ in range(polls):
        out += w.poll()
    return out


def _marks(conn) -> list:
    return conn.execute("SELECT * FROM marks").fetchall()


def test_new_installer_for_installed_app_can_go(ctx, conn):
    w = _watcher(ctx, conn)
    f = ctx.folders["Downloads"] / "ChromeSetup.exe"
    f.write_bytes(b"MZchrome" + b"\x00" * 5000)
    events = _settle(w)
    ev = [e for e in events if e.path == str(f)]
    assert len(ev) == 1
    e = ev[0]
    assert e.kind == "installer" and e.confidence == "high"
    assert "Google Chrome" in e.message and "can go" in e.message
    # Reported once, not on every poll.
    assert [x for x in _settle(w) if x.path == str(f)] == []
    # Nothing deleted, nothing marked by default.
    assert f.exists()
    assert _marks(conn) == []
    assert any(a["action"] == "watch_event" and a["path"] == str(f) for a in audit.read(ctx))


def test_duplicate_copy_reported(ctx, conn):
    w = _watcher(ctx, conn)
    src = ctx.folders["Documents"] / "report.pdf"
    dst = ctx.folders["Downloads"] / "quarterly copy.pdf"
    shutil.copyfile(src, dst)
    events = _settle(w)
    e = next(e for e in events if e.path == str(dst))
    assert e.kind == "duplicate" and e.confidence == "high"
    assert "Exact copy of" in e.message and "can go" in e.message
    assert dst.exists() and src.exists()
    assert _marks(conn) == []


def test_growing_partial_download_not_reported_until_stale(ctx, conn):
    w = _watcher(ctx, conn, stale_after=3600)
    f = ctx.folders["Downloads"] / "movie.mp4.crdownload"
    reported = []
    for i in range(4):
        with open(f, "ab") as fh:
            fh.write(b"\x00" * 1000)
        reported += [e for e in w.poll() if e.path == str(f)]
    # Stopped growing, but only seconds ago: still not reported.
    reported += [e for e in _settle(w, 3) if e.path == str(f)]
    assert reported == []
    # Unchanged for 3 hours -> a stuck download.
    old = time.time() - 3 * 3600
    os.utime(f, (old, old))
    e = next(e for e in _settle(w) if e.path == str(f))
    assert e.kind == "partial" and e.confidence == "high"
    assert "stuck for 3 hours" in e.message
    assert f.exists()


def test_new_file_nothing_to_do_is_quiet(ctx, conn):
    w = _watcher(ctx, conn)
    f = ctx.folders["Downloads"] / "holiday plans.txt"
    f.write_text("beach\n")
    e = next(e for e in _settle(w) if e.path == str(f))
    assert e.kind == "new" and e.quiet and not e.can_go


def test_installer_becomes_redundant_after_install(ctx, conn):
    w = _watcher(ctx, conn, apps_every=1)
    f = ctx.folders["Downloads"] / "ObsidianSetup.exe"
    f.write_bytes(b"MZobsidian" + b"\x00" * 5000)
    first = [e for e in _settle(w) if e.path == str(f)]
    assert len(first) == 1 and first[0].kind == "new"  # app not installed yet: keep it
    apps_file = ctx.home / ".sandbox_installed_apps.json"
    apps = json.loads(apps_file.read_text())
    apps.append({"name": "Obsidian", "publisher": "Dynalist Inc."})
    apps_file.write_text(json.dumps(apps))
    e = next(e for e in w.poll() if e.path == str(f))
    assert e.kind == "app_installed" and e.confidence == "high"
    assert e.message == "You just installed Obsidian — its installer can go"
    assert f.exists()


def test_mark_flag_marks_only_high_confidence(ctx, conn):
    w = _watcher(ctx, conn, mark=True)
    hi = ctx.folders["Downloads"] / "ChromeSetup.exe"
    hi.write_bytes(b"MZchrome" + b"\x00" * 5000)
    plain = ctx.folders["Downloads"] / "notes.txt"
    plain.write_text("x\n")
    events = _settle(w)
    marks = {r["file_id"]: r for r in _marks(conn)}
    hi_ev = next(e for e in events if e.path == str(hi))
    assert hi_ev.marked and set(marks) == {hi_ev.file_id}
    assert marks[hi_ev.file_id]["source"] == "watch"
    assert hi.exists() and plain.exists()


def test_run_stops_promptly(ctx, conn):
    stop = threading.Event()
    w = Watcher(ctx, conn, interval=30)
    calls = []

    def on_events(events):
        calls.append(events)
        stop.set()  # stop during the first 30 s wait

    t0 = time.monotonic()
    w.run(stop, on_events=on_events)
    assert time.monotonic() - t0 < 10
    assert len(calls) == 1

    # max_polls also bounds the loop.
    w2 = Watcher(ctx, conn, interval=0)
    w2.run(max_polls=3)
    assert w2.stats.polls == 3


def test_check_once_reports_existing_and_deletes_nothing(ctx, conn):
    before = sorted(p.name for p in ctx.folders["Downloads"].iterdir())
    events = watcher.check_once(ctx, conn)
    names = {os.path.basename(e.path) for e in events}
    assert "DiscordSetup.exe" in names
    assert "project.zip" in names
    assert sorted(p.name for p in ctx.folders["Downloads"].iterdir()) == before
    assert _marks(conn) == []


def test_cli_watch_once(sandbox, ctx):
    from linis.cli import main as cli_main
    from linis.cli.watch_cmd import watch

    app = typer.Typer()

    @app.callback()
    def _cb() -> None:
        cli_main.state.ctx = ctx

    app.command()(watch)
    r = CliRunner().invoke(app, ["watch", "--once"], env={"COLUMNS": "200"})
    assert r.exit_code == 0, r.output
    out = " ".join(r.output.split())
    assert "Checking Downloads once" in out
    assert "DiscordSetup.exe" in out and "can go" in out
    assert "Nothing was deleted" in out
    assert (ctx.folders["Downloads"] / "DiscordSetup.exe").exists()
