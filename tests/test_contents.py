"""What's inside folders and files: type/age mix, safety of previews, links, time budget, CLI."""

from __future__ import annotations

import builtins
import subprocess
import time
from pathlib import Path

import pytest

from linis.core import browser, contents, summarize
from linis.devtools.sandbox import set_times

DAY = 86400


def item(items, name):
    return next(i for i in items if i.name == name)


def test_type_and_age_mix(ctx, tmp_path):
    folder = tmp_path / "mix"
    folder.mkdir()
    now = time.time()
    for name, days in (("a.jpg", 1), ("b.jpg", 40), ("c.jpg", 100), ("clip.mp4", 100)):
        f = folder / name
        f.write_bytes(b"x" * 1000)
        set_times(f, created=now - days * DAY, modified=now - days * DAY)
    s = contents.summarize_folder(folder, ctx=ctx)
    assert s.is_dir and s.files == 4 and s.folders == 0 and s.size >= 4000
    assert "3 photos, 1 video" in s.summary
    assert "75% older than 30 days (50% older than 90)" in s.summary
    assert not s.estimated and "estimate" not in s.summary


def test_mostly_extensions_for_app_files(ctx, tmp_path):
    folder = tmp_path / "app"
    folder.mkdir()
    for i in range(5):
        (folder / f"lib{i}.dll").write_bytes(b"x")
    for i in range(3):
        (folder / f"t{i}.tmp").write_bytes(b"x")
    s = contents.summarize_folder(folder, ctx=ctx)
    assert "mostly .dll and .tmp files" in s.summary


def test_downloads_folder_summary_on_sandbox(ctx, sandbox):
    dl = sandbox / "Downloads"
    s = contents.summarize_folder(dl, ctx=ctx)
    real_files = [f for f in dl.rglob("*") if f.is_file()]
    assert s.files == len(real_files) and s.folders == 3  # project, project/src, partial
    assert s.size == sum(f.stat().st_size for f in real_files)
    assert "installers" in s.summary and "older than 30 days" in s.summary
    assert len(s.biggest) == 3 and "biggest:" in s.summary
    assert s.can_clean.startswith("Yes") and "linis quick" in (s.hint or "")
    temp = contents.summarize_folder(sandbox / "AppData" / "Local" / "Temp", ctx=ctx)
    assert "Settings > System > Storage > Temporary files" in temp.can_clean
    repo = contents.summarize_folder(sandbox / "OneDrive" / "Desktop" / "hello-repo", ctx=ctx)
    assert "protected project" in repo.can_clean
    desk = contents.summarize_folder(sandbox / "OneDrive" / "Desktop", ctx=ctx)
    assert desk.can_clean.startswith("Partly")


def test_listing_has_folders_and_files_with_summaries(ctx, conn, sandbox):
    from linis.core import evidence, scanner

    scanner.scan(ctx, conn)
    evidence.refresh(ctx, conn)
    items = contents.list_with_summaries(sandbox / "Downloads", ctx=ctx, conn=conn)
    dirs = [i for i in items if i.is_dir]
    files = [i for i in items if not i.is_dir]
    assert {d.name for d in dirs} == {"project", "partial"}
    assert items[: len(dirs)] == dirs  # folders first
    assert [f.size for f in files] == sorted((f.size for f in files), reverse=True)
    assert all(i.summary and i.can_clean for i in items)
    assert "files" in item(items, "project").summary
    pdf = item(items, "report.pdf")
    assert pdf.opened and pdf.summary.startswith("Document") and len(pdf.summary) <= 121
    assert "3 files inside" in item(items, "project.zip").summary
    dup = item(items, "photo (1).jpg")
    assert dup.confidence and "Linis suggests removing" in dup.summary
    # limit keeps the biggest items overall
    top = contents.list_with_summaries(sandbox / "Downloads", ctx=ctx, conn=conn, limit=3)
    assert len(top) == 3
    assert {i.name for i in top} == {i.name for i in sorted(items, key=lambda x: -x.size)[:3]}


def test_secrets_programming_and_repo_files_never_opened(ctx, conn, sandbox, monkeypatch):
    opened: list[str] = []
    peeked: list[str] = []
    real_open, real_peek = builtins.open, summarize.peek

    def spy_open(file, *a, **k):
        opened.append(str(file))
        return real_open(file, *a, **k)

    def spy_peek(path, *a, **k):
        peeked.append(str(path))
        return real_peek(path, *a, **k)

    monkeypatch.setattr(builtins, "open", spy_open)
    monkeypatch.setattr(summarize, "peek", spy_peek)
    dl = contents.list_with_summaries(sandbox / "Downloads", ctx=ctx)
    repo_dir = sandbox / "OneDrive" / "Desktop" / "hello-repo"
    repo = contents.list_with_summaries(repo_dir, ctx=ctx)
    notes = contents.list_with_summaries(sandbox / "OneDrive" / "Desktop" / "py-notes", ctx=ctx)
    ssh = contents.summarize_file(sandbox / ".ssh" / "id_rsa", ctx=ctx)

    forbidden = ("\\.env", "id_rsa", "main.py", "pyproject.toml", "hello-repo", "python-3.14.3")
    bad = [p for p in opened + peeked if any(f in p for f in forbidden)]
    assert bad == []
    for name, word in ((".env", "secret"), ("id_rsa", "secret"), ("python-3.14.3-amd64.exe", "developer tool")):
        i = item(dl, name)
        assert not i.opened and word in i.not_opened and "not opened" in i.summary, name
        assert i.can_clean.startswith("No")
    assert all(not i.opened and "protected project" in (i.not_opened or i.can_clean) for i in repo)
    main = item(notes, "main.py")
    assert not main.opened and "programming file" in main.not_opened
    assert not ssh.opened and "secret" in ssh.not_opened
    assert "fake-sandbox-value" not in " ".join(i.summary for i in dl)
    assert any(p.endswith("report.pdf") for p in peeked)  # ordinary documents are previewed


def test_outside_folders_only_media_and_docs_are_previewed(ctx, sandbox, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "notes.txt").write_text("hello there\n")
    (other / "settings.dat").write_bytes(b"abc")
    items = contents.list_with_summaries(other, ctx=ctx)
    assert item(items, "notes.txt").opened and 'starts: "hello there"' in item(items, "notes.txt").summary
    dat = item(items, "settings.dat")
    assert not dat.opened and "not a photo" in dat.not_opened and "view only" in dat.can_clean
    temp = contents.summarize_file(sandbox / "AppData" / "Local" / "Temp" / "cache.tmp", ctx=ctx)
    assert not temp.opened and "Temporary files" in temp.can_clean


def test_links_and_junctions_not_followed(ctx, tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (real / "big.bin").write_bytes(b"1" * 5000)
    area = tmp_path / "area"
    area.mkdir()
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(area / "link"), str(real)], capture_output=True)
    if r.returncode != 0:
        pytest.skip("cannot create a junction here")
    s = contents.summarize_folder(area, ctx=ctx)
    assert (s.size, s.files) == (0, 0)
    items = contents.list_with_summaries(area, ctx=ctx)
    link = item(items, "link")
    assert link.size == 0 and "not followed" in link.summary and link.can_clean.startswith("No")
    direct = contents.summarize_folder(area / "link", ctx=ctx)
    assert direct.size == 0 and "not followed" in direct.summary


def test_time_budget_respected(ctx, tmp_path):
    big = tmp_path / "big"
    for d in range(30):
        sub = big / f"d{d}"
        sub.mkdir(parents=True)
        for i in range(100):
            (sub / f"f{i}.tmp").write_bytes(b"x")
    t = time.monotonic()
    s = contents.summarize_folder(big, time_budget=0.2, ctx=ctx)
    assert time.monotonic() - t < 1.5
    if s.estimated:
        assert s.files < 3000 and "estimate: sampled" in s.summary
    else:
        assert s.files == 3000
    tiny = contents.summarize_folder(big, time_budget=0.0, ctx=ctx)
    assert tiny.estimated and 0 < tiny.files < 3000
    assert f"(estimate: sampled {tiny.files:,} files)" in tiny.summary
    t = time.monotonic()
    contents.list_with_summaries(tmp_path, ctx=ctx, time_budget=0.2)
    assert time.monotonic() - t < 1.5


def test_storage_in_all_cli(sandbox):
    from tests.test_cli import run

    r = run(sandbox, "storage", "--in", str(sandbox / "Downloads"), "--all")
    out = r.output
    assert r.exit_code == 0
    for word in ("What's inside", "Can Linis clean it", "project\\", "partial\\", "report.pdf", ".env",
                 "Linis can clean", "secret", "Read-only"):
        assert word in out, word
    assert "--all" not in out  # every item shown already
    assert "project\\\\" not in out  # folder marker is a single backslash
    r = run(sandbox, "storage", "--in", str(sandbox / "Downloads"), "--top", "2")
    assert r.exit_code == 0 and "2 of" in r.output and "--all" in r.output


def test_browser_info_line_shows_summaries(ctx, conn, sandbox):
    from linis.core import scanner

    scanner.scan(ctx, conn)
    state = browser.BrowserState(ctx, conn, sandbox / "Downloads")
    try:
        state.focus = "files"
        state.file_cursor = next(i for i, e in enumerate(state.files) if e.name == "report.pdf")
        assert state.info_line().startswith("Document")
        state.focus = "dirs"
        state.dir_cursor = next(i for i, e in enumerate(state.dirs) if e.name == "project")
        first = state.info_line()
        path = state.current.path
        assert state.summarizer.wait(path) is not None
        assert "files" in state.info_line() and ("measuring" in first or "files" in first)
    finally:
        state.close()
