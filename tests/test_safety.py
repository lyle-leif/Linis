"""The core guarantee: protected things can never be deleted."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from linis.core import safety
from linis.core.safety import ProtectedPathError, assert_deletable, assert_safe_destination, check_path


def blocked(path, ctx) -> list[str]:
    return check_path(path, ctx).blocked


def _make_old(path: Path) -> None:
    from linis.devtools.sandbox import set_times
    import time

    t = time.time() - 60 * 86400
    set_times(path, created=t, modified=t)


# --------------------------------------------------------------------------- #
# Allowed
# --------------------------------------------------------------------------- #
def test_ordinary_download_is_deletable(ctx, sandbox):
    v = assert_deletable(sandbox / "Downloads" / "DiscordSetup.exe", ctx)
    assert v.ok
    assert v.warnings == []


def test_onedrive_file_is_deletable_with_warning(ctx, sandbox):
    v = check_path(sandbox / "OneDrive" / "Desktop" / "notes.txt", ctx)
    assert v.ok
    assert any("OneDrive" in w for w in v.warnings)


# --------------------------------------------------------------------------- #
# Protected projects (S1)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "rel",
    [
        "OneDrive/Desktop/hello-repo/main.py",                     # file in a repo
        "OneDrive/Desktop/hello-repo/node_modules/pkg/index.js",   # deep inside a repo
        "OneDrive/Desktop/hello-repo/.git/HEAD",                   # .git internals
        "OneDrive/Desktop/hello-repo-wt/main.py",                  # worktree: .git is a FILE
        "OneDrive/Desktop/dirty-repo/app.py",
    ],
)
def test_files_in_repos_are_blocked(ctx, sandbox, rel):
    with pytest.raises(ProtectedPathError) as e:
        assert_deletable(sandbox / rel, ctx)
    assert any("protected project" in r for r in e.value.reasons)


def test_repo_root_and_parent_of_repo_are_blocked(ctx, sandbox):
    repo = sandbox / "OneDrive" / "Desktop" / "hello-repo"
    assert any("protected project" in r for r in blocked(repo, ctx))
    parent = sandbox / "OneDrive" / "Desktop"
    reasons = blocked(parent, ctx)
    assert any("is a folder" in r for r in reasons)
    # Even when folders are allowed (e.g. a future 'move folder'), a parent of a repo is protected.
    reasons = check_path(parent, ctx, for_delete=False).blocked
    assert any("contains a protected project" in r for r in reasons)


def test_nested_repo_is_blocked(ctx, sandbox):
    outer = sandbox / "OneDrive" / "Desktop" / "hello-repo"
    nested = outer / "vendor" / "lib"
    nested.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=nested, check=True)
    f = nested / "x.py"
    f.write_text("x")
    with pytest.raises(ProtectedPathError):
        assert_deletable(f, ctx)


def test_file_becomes_protected_when_folder_turns_into_repo(ctx, sandbox):
    f = sandbox / "Downloads" / "project" / "README.md"
    _make_old(f)
    assert check_path(f, ctx).ok
    subprocess.run(["git", "init", "-q"], cwd=f.parent, check=True)
    with pytest.raises(ProtectedPathError):
        assert_deletable(f, ctx)  # re-checked at execution time


def test_dot_git_file_counts_as_repo(tmp_path):
    (tmp_path / ".git").write_text("gitdir: elsewhere")
    assert safety.has_git(tmp_path)
    assert safety.find_repo(tmp_path / "a" / "b") == tmp_path


# --------------------------------------------------------------------------- #
# System folders, dotfolders, roots (S6)
# --------------------------------------------------------------------------- #
def test_appdata_is_blocked(ctx, sandbox):
    reasons = blocked(sandbox / "AppData" / "Local" / "Temp" / "cache.tmp", ctx)
    assert any("system folder" in r for r in reasons)


@pytest.mark.parametrize("p", [r"C:\Windows\notepad.exe", r"C:\Program Files", r"C:\ProgramData"])
def test_real_system_paths_are_blocked(ctx, p):
    reasons = blocked(p, ctx)
    assert reasons  # system folder and/or outside roots


def test_dotfolder_is_blocked(ctx, sandbox):
    assert any("dotfolder" in r or "outside" in r for r in blocked(sandbox / ".ssh" / "id_rsa", ctx))
    hidden = sandbox / "Downloads" / ".config" / "settings.json"
    hidden.parent.mkdir()
    hidden.write_text("{}")
    assert any("dotfolder" in r for r in blocked(hidden, ctx))


def test_outside_roots_is_blocked(ctx, sandbox):
    f = sandbox / "remotes" / "unpushed.git" / "HEAD"
    assert any("outside" in r for r in blocked(f, ctx))


def test_dotdot_traversal_is_normalised(ctx, sandbox):
    sneaky = str(sandbox / "Downloads" / ".." / "OneDrive" / "Desktop" / "hello-repo" / "main.py")
    assert any("protected project" in r for r in blocked(sneaky, ctx))
    sneaky2 = str(sandbox / "Downloads" / ".." / "AppData" / "Local" / "Temp" / "cache.tmp")
    assert blocked(sneaky2, ctx)


# --------------------------------------------------------------------------- #
# Links / junctions
# --------------------------------------------------------------------------- #
def test_junction_into_repo_is_blocked(ctx, sandbox):
    link = sandbox / "Downloads" / "shortcut"
    target = sandbox / "OneDrive" / "Desktop" / "hello-repo"
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
    if r.returncode != 0:
        pytest.skip("could not create junction")
    reasons = blocked(link / "main.py", ctx)
    assert any("link/junction" in x for x in reasons)
    assert any("protected project" in x for x in reasons)


def test_junction_to_plain_folder_is_still_blocked(ctx, sandbox):
    link = sandbox / "Downloads" / "videos-link"
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(sandbox / "Videos")], capture_output=True)
    if r.returncode != 0:
        pytest.skip("could not create junction")
    assert any("link/junction" in x for x in blocked(link / "old_lecture.mp4", ctx))


# --------------------------------------------------------------------------- #
# Secrets (S8), cloud-only (S10), drives, folders, missing files
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("name", [".env", "id_rsa", "prod.env", "vault.kdbx", "server.pem", "id_ed25519.pub", "wallet.dat"])
def test_secret_names(name):
    assert safety.is_secret_name(name)


@pytest.mark.parametrize("name", ["environment.txt", "keynote.pdf", "DiscordSetup.exe", "notes.md"])
def test_not_secret_names(name):
    assert not safety.is_secret_name(name)


def test_secrets_are_hard_blocked(ctx, sandbox):
    for name in (".env", "id_rsa"):
        with pytest.raises(ProtectedPathError) as e:
            assert_deletable(sandbox / "Downloads" / name, ctx)
        assert any("secret" in r for r in e.value.reasons)


def test_cloud_only_attributes():
    assert safety.is_cloud_only(0x400000)
    assert safety.is_cloud_only(0x40000 | 0x20)
    assert not safety.is_cloud_only(0x20)  # FILE_ATTRIBUTE_ARCHIVE only


def test_cloud_only_file_is_blocked(ctx, sandbox, monkeypatch):
    target = sandbox / "OneDrive" / "Desktop" / "notes.txt"
    real_stat = os.stat

    class FakeStat:
        def __init__(self, st):
            self._st = st

        def __getattr__(self, k):
            if k == "st_file_attributes":
                return self._st.st_file_attributes | 0x400000
            return getattr(self._st, k)

    def fake_stat(p, *a, **kw):
        st = real_stat(p, *a, **kw)
        return FakeStat(st) if Path(p) == target else st

    monkeypatch.setattr(safety.os, "stat", fake_stat)
    assert any("cloud-only" in r for r in blocked(target, ctx))


def test_other_drive_is_blocked(ctx):
    assert any("system drive" in r for r in blocked(r"Z:\Downloads\x.exe", ctx))


def test_missing_file_and_folder_are_blocked(ctx, sandbox):
    assert any("no longer exists" in r for r in blocked(sandbox / "Downloads" / "nope.exe", ctx))
    assert any("is a folder" in r for r in blocked(sandbox / "Downloads" / "project", ctx))


# --------------------------------------------------------------------------- #
# Soft warnings (never auto-suggested, still markable)
# --------------------------------------------------------------------------- #
def test_code_folder_without_git_warns(ctx, sandbox):
    v = check_path(sandbox / "OneDrive" / "Desktop" / "py-notes" / "cache.tmp", ctx)
    assert v.ok
    assert v.code_folder is not None
    assert any("code folder" in w for w in v.warnings)


def test_important_names_warn(ctx, sandbox):
    v = check_path(sandbox / "Downloads" / "resume.pdf", ctx)
    assert v.ok and any("important" in w for w in v.warnings)
    assert safety.is_important_name("My_Thesis_Final.docx")
    assert safety.is_important_name("NBI-clearance.pdf")
    assert not safety.is_important_name("tutorial.pdf")  # 'tor' inside a word doesn't count


def test_documents_and_recent_warn(ctx, sandbox):
    assert any("Documents" in w for w in check_path(sandbox / "OneDrive" / "Documents" / "report.pdf", ctx).warnings)
    assert any("last 14 days" in w for w in check_path(sandbox / "Downloads" / "fresh.crdownload", ctx).warnings)


# --------------------------------------------------------------------------- #
# Move destinations
# --------------------------------------------------------------------------- #
def test_move_destination_rules(ctx, sandbox):
    assert assert_safe_destination(sandbox / "Videos", ctx)
    for bad in (
        sandbox / "OneDrive" / "Desktop" / "hello-repo",
        sandbox / "AppData",
        sandbox / ".ssh",
        sandbox / "does-not-exist",
    ):
        with pytest.raises(ProtectedPathError):
            assert_safe_destination(bad, ctx)


# --------------------------------------------------------------------------- #
# Programming files are protected everywhere (not only inside projects)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("name", [
    "script.py", "SCRIPT (1).PY", "app.js", "index.html", "style.css", "data.json", "query.sql", "run.ps1",
    "build.gradle", "Dockerfile", "package.json", "notebook.ipynb", "diagram.puml", "tool.vsix", "lib.whl",
    "python-3.14.3-amd64.exe", "jdk-26_windows-x64_bin.exe", "VSCodeUserSetup-x64-1.114.0.exe",
    "node-v24.21.0-x64.msi", "Git-2.55.0.4-64-bit.exe", "GitHubDesktopSetup-x64.exe",
    "postgresql-18.6-4-windows-x64.exe", "pycharm-2025.3.3.exe", "msys2-x86_64-20260322.exe",
    "sublime_text_build_4200_x64_setup.exe", "Antigravity-x64.exe", "T3-Code-0.1.11-x64.exe", "OpenJDK21U-jdk_x64_windows_hotspot_21.0.12.1_1.msi",
])
def test_programming_files_are_hard_blocked(sandbox, ctx, name):
    f = sandbox / "Downloads" / name
    f.write_bytes(b"x")
    v = safety.check_path(f, ctx)
    assert not v.ok and any("programming" in b or "developer tool" in b for b in v.blocked)
    with pytest.raises(safety.ProtectedPathError):
        safety.assert_deletable(f, ctx)


@pytest.mark.parametrize("name", ["DiscordSetup.exe", "ChromeSetup.exe", "photo (1).jpg", "report.pdf", "Thumbs.db",
                                  "FigmaSetup.exe", "SteamSetup.exe", "big.mp4.crdownload"])
def test_non_programming_files_are_not_blocked_by_this_rule(sandbox, ctx, name):
    f = sandbox / "Downloads" / name
    f.write_bytes(b"x")
    v = safety.check_path(f, ctx)
    assert not any("programming" in b or "developer tool" in b for b in v.blocked)


def test_saved_webpage_scripts_are_not_treated_as_your_code(sandbox, ctx):
    page = sandbox / "Downloads" / "news_files"
    page.mkdir()
    (sandbox / "Downloads" / "news.html").write_text("<html>")
    f = page / "widget.js"
    f.write_bytes(b"x")
    assert not any("programming" in b for b in safety.check_path(f, ctx).blocked)


def test_programming_files_cannot_be_marked_cleaned_or_moved(sandbox, ctx, conn):
    from linis.core import cleanup, scanner

    (sandbox / "Downloads" / "helper.py").write_text("print(1)")
    (sandbox / "Downloads" / "python-3.12.0-amd64.exe").write_bytes(b"MZ")
    scanner.scan(ctx, conn)
    ids = [r["id"] for r in conn.execute("SELECT id FROM files WHERE name IN ('helper.py', 'python-3.12.0-amd64.exe')")]
    assert len(ids) == 2
    res = cleanup.mark(ctx, conn, ids)
    assert not res.marked and len(res.refused) == 2
    dest = sandbox / "Downloads" / "keep"
    dest.mkdir()
    for i in ids:
        with pytest.raises(safety.ProtectedPathError):
            cleanup.move(ctx, conn, i, dest)
