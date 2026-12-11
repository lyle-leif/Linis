"""What gets suggested — and, more importantly, what never does."""

from __future__ import annotations

import time
import zipfile
from pathlib import Path

import pytest

from linis.core import classifier, evidence, installed_apps, scanner, summarize
from linis.devtools.sandbox import set_times


@pytest.fixture
def suggested(ctx, conn):
    scanner.scan(ctx, conn)
    evidence.refresh(ctx, conn)
    return {Path(s["path"]).name: s for s in evidence.load(conn, min_confidence="low")}


# --------------------------------------------------------------------------- #
# Positive cases
# --------------------------------------------------------------------------- #
def test_expected_high_confidence(suggested):
    high = {n for n, s in suggested.items() if s["confidence"] == "high"}
    assert {
        "DiscordSetup.exe",
        "big_movie.mp4.crdownload", "project.zip", "Thumbs.db", "photo.jpg", "photo (1).jpg", "report.pdf",
    } <= high


def test_unmatched_old_installer_is_medium(suggested):
    s = suggested["ZetaToolSetup.exe"]
    assert s["confidence"] == "medium"
    assert "no matching installed app" in s["reasons"][0]


def test_duplicates_keep_best_location(suggested, sandbox):
    # Pictures copy is kept; both Downloads copies are suggested.
    for name in ("photo.jpg", "photo (1).jpg"):
        s = suggested[name]
        assert s["kind"] == "duplicate"
        assert "Downloads" in s["path"]
        assert "Pictures" in s["summary"]
    # report.pdf: the Documents copy is the keeper, so the Downloads copy is suggested.
    assert "Documents" in suggested["report.pdf"]["summary"]


def test_every_suggestion_has_reasons_and_summary(suggested):
    for s in suggested.values():
        assert s["reasons"] and s["summary"]


# --------------------------------------------------------------------------- #
# Never suggested
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "name",
    [
        ".env", "id_rsa",                 # secrets
        "resume.pdf",                     # important name
        "fresh.crdownload",               # recent (2 days)
        "partial.zip",                    # not fully extracted
        "cache.tmp",                      # inside a code folder without git (py-notes)
        "thesis.docx",                    # Documents + important
        "notes.txt", "old_lecture.mp4",   # nothing wrong with them
    ],
)
def test_never_suggested(suggested, name):
    assert name not in suggested


def test_keeper_copies_are_never_suggested(suggested):
    paths = {s["path"] for s in suggested.values()}
    assert not any("Pictures" in p and p.endswith("photo.jpg") for p in paths)
    assert not any("Documents" in p for p in paths)


def test_nothing_inside_repos(suggested):
    assert not any("repo" in Path(s["path"]).parts[-2] for s in suggested.values())


def test_recent_duplicate_is_not_suggested(ctx, conn, sandbox):
    (sandbox / "Downloads" / "photo (2).jpg").write_bytes((sandbox / "Downloads" / "photo.jpg").read_bytes())
    scanner.scan(ctx, conn)
    evidence.refresh(ctx, conn)
    names = {Path(s["path"]).name for s in evidence.load(conn, min_confidence="low")}
    assert "photo (2).jpg" not in names  # brand new copy -> 14-day guard


def test_archive_missing_one_entry_is_not_suggested(ctx, conn, sandbox):
    (sandbox / "Downloads" / "project" / "src" / "util.py").unlink()
    scanner.scan(ctx, conn)
    evidence.refresh(ctx, conn)
    assert "project.zip" not in {Path(s["path"]).name for s in evidence.load(conn, min_confidence="low")}


def test_archive_with_changed_entry_size_is_not_suggested(tmp_path):
    z = tmp_path / "a.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("x.txt", "hello")
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "x.txt").write_text("hello world")
    assert evidence.verify_extracted_zip(z) is None
    (tmp_path / "a" / "x.txt").write_text("hello")
    assert evidence.verify_extracted_zip(z) == tmp_path / "a"


def test_keeps_are_respected(ctx, conn, sandbox):
    scanner.scan(ctx, conn)
    conn.execute("INSERT INTO keeps(pattern, created_at) VALUES ('*.exe', ?)", (time.time(),))
    evidence.refresh(ctx, conn)
    names = {Path(s["path"]).name for s in evidence.load(conn, min_confidence="low")}
    assert not any(n.endswith(".exe") for n in names)
    assert "project.zip" in names


# --------------------------------------------------------------------------- #
# Installed-app matching
# --------------------------------------------------------------------------- #
APPS = ["Discord", "Python 3.14.3 (64-bit)", "Microsoft Visual Studio Code (User)", "Node.js",
        "Google Chrome", "Git", "Zoom Workplace", "OBS Studio"]


@pytest.mark.parametrize(
    "filename,app",
    [
        ("DiscordSetup.exe", "Discord"),
        ("python-3.12.1-amd64.exe", "Python 3.14.3 (64-bit)"),
        ("VSCodeUserSetup-x64-1.95.0.exe", "Microsoft Visual Studio Code (User)"),
        ("node-v24.11.0-x64.msi", "Node.js"),
        ("ChromeSetup.exe", "Google Chrome"),
        ("Git-2.47.0-64-bit.exe", "Git"),
        ("ZoomInstallerFull.exe", "Zoom Workplace"),
        ("OBS-Studio-30.2-Windows.exe", "OBS Studio"),
    ],
)
def test_match_installer(filename, app):
    m = installed_apps.match_installer(filename, APPS)
    assert m is not None and m.app == app and m.via == "filename"


@pytest.mark.parametrize("filename", ["setup.exe", "install.exe", "ObsidianSetup.exe", "ZetaToolSetup.exe", "x64.msi"])
def test_no_false_installer_match(filename):
    assert installed_apps.match_installer(filename, APPS) is None


def test_origin_match_is_only_medium():
    m = installed_apps.match_installer("setup.exe", APPS, origin="dl.discordapp.net")
    assert m is not None and m.app == "Discord" and m.via == "origin"


def test_download_origin_reads_zone_identifier(tmp_path):
    f = tmp_path / "x.exe"
    f.write_bytes(b"MZ")
    with open(f"{f}:Zone.Identifier", "w") as ads:
        ads.write("[ZoneTransfer]\nZoneId=3\nHostUrl=https://dl.discordapp.net/apps/DiscordSetup.exe\n")
    assert installed_apps.download_origin(f) == "dl.discordapp.net"
    assert installed_apps.download_origin(tmp_path / "missing.exe") is None


def test_real_registry_is_readable(monkeypatch):
    from linis.core.config import make_context

    apps = installed_apps.list_installed(make_context(None))
    assert isinstance(apps, list) and len(apps) > 0


# --------------------------------------------------------------------------- #
# Classifier / summaries
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "name,expected",
    [
        ("a.msi", "installer"), ("tool.exe", "installer"), ("photo.JPG", "image"),
        ("Screenshot 2026-01-01 101010.png", "screenshot"), ("movie.mkv", "video"),
        ("notes.md", "document"), ("main.py", "code"), ("x.crdownload", "junk"), ("Thumbs.db", "junk"),
        ("~$report.docx", "junk"), ("archive.7z", "archive"), ("weird.xyz", "other"),
    ],
)
def test_labels(ctx, name, expected):
    assert classifier.label(name, ctx.folders["Downloads"] / name, ctx) == expected


def test_exe_outside_downloads_is_program(ctx):
    assert classifier.label("game.exe", ctx.folders["Desktop"] / "game.exe", ctx) == "program"


def test_peek_never_opens_secrets_or_cloud_only(sandbox):
    assert summarize.peek(sandbox / "Downloads" / ".env", "other").kind == "secret"
    assert summarize.peek(sandbox / "Downloads" / "report.pdf", "document", cloud_only=True).kind == "cloud"
    zip_peek = summarize.peek(sandbox / "Downloads" / "project.zip", "archive")
    assert zip_peek.kind == "archive" and any("README.md" in line for line in zip_peek.lines)


def test_age_text():
    assert summarize.age_text(3600) == "today"
    assert summarize.age_text(86400 * 3) == "3 days old"
    assert summarize.age_text(86400 * 65) == "2 months old"


# --------------------------------------------------------------------------- #
# Real-world false matches found on a real read-only scan (regressions)
# --------------------------------------------------------------------------- #
REAL_APPS = ["Git", "GitHub CLI", "NVIDIA NodeJS", "Node.js", "Java(TM) SE Development Kit 25.0.4.1 (64-bit)",
             "NVIDIA GPX Common OSS binaries (POCO, OpenSSL, libprotobuf)", "Microsoft Visual Studio Code (User)",
             "Microsoft Visual Studio Installer", "Entity Framework 6.5.0 Tools  for Visual Studio 2022",
             "Opera GX Stable 141.0.6089.71", "Brave", "MSYS2", "PixelSee", "Sublime Text"]


@pytest.mark.parametrize(
    "filename,app",
    [
        ("jdk-26_windows-x64_bin.exe", None),  # only JDK 25 installed -> no match
        ("jdk-25_windows-x64_bin.exe", "Java(TM) SE Development Kit 25.0.4.1 (64-bit)"),
        ("OpenJDK21U-jdk_x64_windows_hotspot_21.0.12.1_1.msi", None),  # not "OpenSSL"
        ("GitHubDesktopSetup-x64.exe", None),  # not Git, not GitHub CLI
        ("Git-2.55.0.4-64-bit.exe", "Git"),
        ("node-v24.21.0-x64.msi", "Node.js"),  # not NVIDIA NodeJS
        ("VisualStudioSetup.exe", "Microsoft Visual Studio Installer"),
        ("OperaGXSetup.exe", "Opera GX Stable 141.0.6089.71"),
        ("BraveBrowserSetup-BRV010.exe", "Brave"),
        ("msys2-x86_64-20260322.exe", "MSYS2"),
        ("PixelSee_id2310906id.exe", "PixelSee"),
        ("sublime_text_build_4200_x64_setup.exe", "Sublime Text"),
    ],
)
def test_real_world_installer_matches(filename, app):
    m = installed_apps.match_installer(filename, REAL_APPS)
    assert (m.app if m else None) == app


def test_node_installer_without_nodejs_is_not_matched_to_nvidia():
    assert installed_apps.match_installer("node-v24.21.0-x64.msi", ["NVIDIA NodeJS"]) is None


def test_saved_webpage_parts_are_never_suggested(ctx, conn, sandbox):
    page_dir = sandbox / "Downloads" / "news article_files"
    page_dir.mkdir()
    (sandbox / "Downloads" / "news article.html").write_text("<html></html>")
    (page_dir / "widget.js.download").write_bytes(b"js" * 500)
    (page_dir / "photo.jpg").write_bytes((sandbox / "Downloads" / "photo.jpg").read_bytes())  # duplicate
    # same layout WITHOUT the .html page -> the leftover is still junk
    orphan = sandbox / "Downloads" / "orphan_files"
    orphan.mkdir()
    (orphan / "x.js.download").write_bytes(b"other" * 300)
    for p in (page_dir / "widget.js.download", page_dir / "photo.jpg", orphan / "x.js.download"):
        old = time.time() - 60 * 86400
        set_times(p, created=old, modified=old)
    scanner.scan(ctx, conn)
    evidence.refresh(ctx, conn)
    sugg = {s["path"]: s for s in evidence.load(conn, min_confidence="low")}
    assert not any("news article_files" in p for p in sugg)
    left = [s for p, s in sugg.items() if p.endswith("x.js.download")]
    assert len(left) == 1 and left[0]["kind"] == "webpage" and left[0]["confidence"] == "medium"


def test_exe_inside_extracted_folder_is_a_program_not_installer(ctx, sandbox):
    from linis.core import classifier

    sub = sandbox / "Downloads" / "tool_1.2_windows"
    assert classifier.label("pmtiles.exe", sub / "pmtiles.exe", ctx) == "program"
    assert classifier.label("pmtiles.exe", sandbox / "Downloads" / "pmtiles.exe", ctx) == "installer"


def test_developer_tool_installers_are_never_suggested(suggested):
    for n in ("python-3.14.3-amd64.exe", "VSCodeUserSetup-x64-1.95.0.exe"):
        assert n not in suggested  # installed dev tools: protected, so not even suggested
