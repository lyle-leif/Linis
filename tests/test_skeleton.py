from __future__ import annotations

import os
import subprocess
import sys
import time

from typer.testing import CliRunner

from linis.cli.main import app
from linis.core import db
from linis.core.config import dedupe_roots, is_within, make_context


def test_sandbox_layout(sandbox):
    assert (sandbox / "Downloads" / "DiscordSetup.exe").is_file()
    assert (sandbox / "OneDrive" / "Desktop" / "hello-repo" / ".git").is_dir()
    assert (sandbox / "OneDrive" / "Desktop" / "hello-repo-wt" / ".git").is_file()  # worktree
    # Old files really are old (creation time too).
    st = os.stat(sandbox / "Downloads" / "DiscordSetup.exe")
    assert time.time() - st.st_birthtime > 50 * 86400
    assert time.time() - st.st_mtime > 50 * 86400


def test_context_sandbox_paths(ctx, sandbox):
    assert ctx.sandbox
    assert ctx.home == sandbox
    assert ctx.folders["Desktop"] == sandbox / "OneDrive" / "Desktop"
    assert ctx.folders["Downloads"] == sandbox / "Downloads"
    assert ctx.data_dir == sandbox / ".linis"
    roots = ctx.default_roots()
    # Screenshots is inside Pictures, so it is deduplicated away.
    assert sandbox / "OneDrive" / "Pictures" in roots
    assert all("Screenshots" not in str(r) for r in roots)


def test_is_within_case_insensitive(tmp_path):
    assert is_within(tmp_path / "A" / "b.txt", tmp_path / "a")
    assert not is_within(tmp_path / "ab", tmp_path / "a")
    assert is_within(tmp_path, tmp_path)


def test_dedupe_roots_drops_missing(tmp_path):
    (tmp_path / "x").mkdir()
    assert dedupe_roots([tmp_path / "x", tmp_path / "missing"]) == [tmp_path / "x"]


def test_db_schema_and_settings(conn):
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"files", "repos", "marks", "keeps", "batches", "batch_items", "suggestions"} <= tables
    assert db.get_setting(conn, "recent_days") == 14
    db.set_setting(conn, "recent_days", 7)
    assert db.get_setting(conn, "recent_days") == 7


def test_cli_info_runs_in_sandbox(sandbox):
    result = CliRunner().invoke(app, ["--sandbox", str(sandbox), "info"])
    assert result.exit_code == 0, result.output
    assert "SANDBOX" in result.output


def test_real_context_uses_known_folders():
    ctx = make_context(None) if not os.environ.get("LINIS_SANDBOX") else None
    if ctx:
        assert not ctx.sandbox
        assert ctx.folders["Downloads"].name.lower() == "downloads"
