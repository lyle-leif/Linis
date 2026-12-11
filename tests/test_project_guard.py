from __future__ import annotations

import shutil
import subprocess

import pytest

from linis.core import project_guard as pg


@pytest.fixture
def projects(ctx, conn):
    pg.run(ctx, conn)
    return {p.name: p for p in pg.load(conn)}


def test_finds_all_repos_and_code_folders(projects):
    assert {"hello-repo", "hello-repo-wt", "dirty-repo", "unpushed-repo", "cosmic"} <= set(projects)
    assert projects["hello-repo-wt"].kind == "git"  # .git FILE counts
    assert projects["py-notes"].kind == "code"
    # Things that are not projects
    assert "Downloads" not in projects and "project" not in projects
    # Never descends into a repo to find more "projects" (node_modules/pkg etc.)
    assert "pkg" not in projects


def test_clean_repo_with_github_remote(projects):
    p = projects["hello-repo"]
    assert p.dirty == 0
    assert p.github_url == "https://github.com/example/hello-repo"
    assert p.branch == "main"
    assert p.last_commit and p.last_commit["subject"] == "initial commit"
    assert not p.error


def test_dirty_repo(projects):
    p = projects["dirty-repo"]
    assert p.dirty == 1
    assert p.github_url == "https://github.com/example/dirty-repo"  # from the SSH form
    assert p.needs_attention


def test_unpushed_repo_with_upstream(projects):
    p = projects["unpushed-repo"]
    assert p.has_upstream is True
    assert p.unpushed == 1
    assert p.github_url is None  # local bare remote, not GitHub


def test_repo_without_remote(projects):
    p = projects["cosmic"]
    assert p.remote_url is None
    assert p.has_upstream is False
    assert p.unpushed == 1  # one commit that exists nowhere else
    assert p.needs_attention


def test_repo_with_remote_but_no_upstream(ctx, conn, sandbox):
    repo = sandbox / "OneDrive" / "Desktop" / "hello-repo"
    # hello-repo has a remote but its branch tracks nothing and the remote was never fetched.
    pg.run(ctx, conn)
    p = {x.name: x for x in pg.load(conn)}["hello-repo"]
    assert p.has_upstream is False
    assert p.unpushed == 1  # not on any remote-tracking branch


def test_bloat_is_measured(projects):
    assert projects["hello-repo"].bloat.get("node_modules", 0) > 0


def test_empty_repo_does_not_crash(ctx, conn, sandbox):
    empty = sandbox / "Projects" / "empty"
    empty.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=empty, check=True)
    pg.run(ctx, conn)
    p = {x.name: x for x in pg.load(conn)}["empty"]
    assert p.last_commit is None and p.unpushed == 0


def test_removed_repo_disappears(ctx, conn, sandbox):
    pg.run(ctx, conn)
    shutil.rmtree(sandbox / "Projects" / "cosmic", onerror=lambda f, p, e: (__import__("os").chmod(p, 0o777), f(p)))
    pg.run(ctx, conn)
    assert "cosmic" not in {x.name for x in pg.load(conn)}


def test_other_sandboxes_are_ignored(ctx, conn, sandbox, sandbox_template):
    # A second sandbox living inside this home (like ~/LinisSandbox inside the real home).
    nested = sandbox / "Downloads" / "OtherSandbox"
    nested.mkdir()
    (nested / ".linis-sandbox").write_text("x")
    repo = nested / "fake-repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    pg.run(ctx, conn)
    assert "fake-repo" not in {x.name for x in pg.load(conn)}


@pytest.mark.parametrize(
    "remote,expected",
    [
        ("https://github.com/a/b.git", "https://github.com/a/b"),
        ("https://github.com/a/b", "https://github.com/a/b"),
        ("https://user@github.com/a/b.git", "https://github.com/a/b"),
        ("git@github.com:a/b.git", "https://github.com/a/b"),
        ("ssh://git@github.com/a/b.git", "https://github.com/a/b"),
        ("https://gitlab.com/a/b.git", None),
        (None, None),
    ],
)
def test_github_url(remote, expected):
    assert pg.github_url(remote) == expected


def test_git_is_called_read_only(ctx, conn, sandbox):
    """Running Project Guard must not modify any repo (no index refresh, no lock files)."""
    repo = sandbox / "OneDrive" / "Desktop" / "dirty-repo"
    index = repo / ".git" / "index"
    before = (index.stat().st_mtime_ns, index.read_bytes())
    pg.run(ctx, conn)
    after = (index.stat().st_mtime_ns, index.read_bytes())
    assert before == after
    assert not (repo / ".git" / "index.lock").exists()
