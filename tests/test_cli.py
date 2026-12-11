"""End-to-end CLI checks against the sandbox."""

from __future__ import annotations

from typer.testing import CliRunner

from linis.cli.main import app

runner = CliRunner()


class Out:
    """CLI result with whitespace collapsed (Rich wraps long lines)."""

    def __init__(self, r):
        self.exit_code = r.exit_code
        self.raw = r.output
        self.output = " ".join(r.output.split())


def run(sandbox, *args, input=None) -> Out:
    return Out(runner.invoke(app, ["--sandbox", str(sandbox), *args], input=input, env={"COLUMNS": "200"}))


def test_scan_command(sandbox):
    r = run(sandbox, "scan")
    assert r.exit_code == 0, r.output
    assert "Scan complete" in r.output
    assert "Nothing was changed" in r.output


def test_projects_command(sandbox):
    run(sandbox, "scan")
    r = run(sandbox, "projects")
    assert r.exit_code == 0, r.output
    for name in ("hello-repo", "dirty-repo", "unpushed-repo", "cosmic", "py-notes"):
        assert name in r.output
    assert "uncommitted" in r.output and "unpushed" in r.output and "no git" in r.output
    assert "delete" not in r.output.lower().replace("never deletes", "")


def test_status_files_dupes_show(sandbox):
    assert run(sandbox, "files").exit_code == 1  # no scan yet
    run(sandbox, "scan")
    r = run(sandbox, "status")
    assert r.exit_code == 0 and "can be cleaned" in r.output and "protected projects" in r.output
    r = run(sandbox, "files")
    assert r.exit_code == 0 and "DiscordSetup.exe" in r.output and "resume.pdf" not in r.output
    assert "[/]" not in r.output  # markup is escaped properly
    r = run(sandbox, "files", "--type", "installer")
    assert "ZetaToolSetup.exe" in r.output and "project.zip" not in r.output
    r = run(sandbox, "dupes")
    assert r.exit_code == 0 and "★ keep" in r.output and "photo.jpg" in r.output
    r = run(sandbox, "files", "--every", "--in", "documents")
    assert "thesis.docx" in r.output
    import sqlite3

    conn = sqlite3.connect(sandbox / ".linis" / "linis.db")
    fid = conn.execute("SELECT id FROM files WHERE name = 'project.zip'").fetchone()[0]
    r = run(sandbox, "show", str(fid))
    assert r.exit_code == 0 and "already extracted" in r.output and "README.md" in r.output
    fid = conn.execute("SELECT id FROM files WHERE name = '.env'").fetchone()[0]
    r = run(sandbox, "show", str(fid))
    assert "secret" in r.output and "API_KEY" not in r.output


def test_quick_review_mark_keep_flow(sandbox):
    run(sandbox, "scan")
    r = run(sandbox, "quick")  # not a TTY -> prints the list instead of the checklist
    assert r.exit_code == 0, r.output
    assert "pre-ticked 4" in r.output and "Nothing is deleted yet" in r.output
    import sqlite3

    conn = sqlite3.connect(sandbox / ".linis" / "linis.db")
    env_id = conn.execute("SELECT id FROM files WHERE name = '.env'").fetchone()[0]
    r = run(sandbox, "mark", str(env_id))
    assert r.exit_code == 1 and "refused" in r.output and "secret" in r.output
    thumbs = conn.execute("SELECT id FROM files WHERE name = 'Thumbs.db'").fetchone()[0]
    r = run(sandbox, "review", "--uncheck", str(thumbs))
    assert "3 file(s) ticked" in r.output
    r = run(sandbox, "keep", "--pattern", "*.exe")
    assert r.exit_code == 0
    r = run(sandbox, "review", "--list")
    assert "DiscordSetup.exe" not in r.output and "project.zip" in r.output
    r = run(sandbox, "unmark", "--all")
    assert "Unmarked" in r.output


def test_clean_undo_history_cli(sandbox):
    run(sandbox, "scan")
    run(sandbox, "quick")
    r = run(sandbox, "clean", "--dry-run")
    assert r.exit_code == 0 and "Dry run" in r.output and (sandbox / "Downloads" / "DiscordSetup.exe").exists()
    r = run(sandbox, "clean", input="n\n")
    assert r.exit_code == 1 and "Cancelled" in r.output and (sandbox / "Downloads" / "DiscordSetup.exe").exists()
    r = run(sandbox, "clean", input="y\n")
    assert r.exit_code == 0, r.output
    assert "Moved 4 file(s)" in r.output and not (sandbox / "Downloads" / "DiscordSetup.exe").exists()
    r = run(sandbox, "history")
    assert "linis undo 1" in r.output
    r = run(sandbox, "undo")
    assert r.exit_code == 0 and "4 restored" in r.output and (sandbox / "Downloads" / "DiscordSetup.exe").exists()
    assert "restored" in run(sandbox, "history").output


def test_big_batch_needs_typed_count(sandbox):
    run(sandbox, "scan")
    import sqlite3, json

    conn = sqlite3.connect(sandbox / ".linis" / "linis.db")
    conn.execute("INSERT INTO settings(key, value) VALUES ('big_batch_files', ?)", (json.dumps(2),))
    conn.commit()
    run(sandbox, "quick")
    r = run(sandbox, "clean", input="y\n")  # 'y' is not the count
    assert r.exit_code == 1 and "Cancelled" in r.output
    assert (sandbox / "Downloads" / "DiscordSetup.exe").exists()
    r = run(sandbox, "clean", input="4\n")
    assert r.exit_code == 0 and "Moved 4" in r.output
    run(sandbox, "undo")


def test_scan_outside_roots_command(sandbox):
    r = run(sandbox, "scan", str(sandbox / "remotes"))
    assert r.exit_code == 2
    assert "not inside a configured scan folder" in r.output


def test_review_list_shows_ticked_boxes(sandbox):
    run(sandbox, "scan")
    run(sandbox, "quick", "--no-review")
    r = run(sandbox, "review", "--list")
    assert r.output.count("[x]") == 4 and r.output.count("[ ]") == 1
