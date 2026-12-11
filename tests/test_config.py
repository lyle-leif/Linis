from __future__ import annotations

from typer.testing import CliRunner

from linis.cli.main import app

runner = CliRunner()


def run(sandbox, *args):
    r = runner.invoke(app, ["--sandbox", str(sandbox), *args], env={"COLUMNS": "200"})
    return r.exit_code, " ".join(r.output.split())


def test_folders_add_list_remove_reset(sandbox):
    extra = sandbox / "Projects"
    code, out = run(sandbox, "config", "folders", "add", str(extra))
    assert code == 0 and "added" in out
    assert "inside a protected project" not in out  # Projects itself isn't a repo
    code, out = run(sandbox, "config", "folders", "list")
    assert "Projects" in out and "customised" in out
    code, out = run(sandbox, "config", "folders", "remove", str(extra))
    assert code == 0
    code, out = run(sandbox, "config", "folders", "reset")
    assert "defaults" in out


def test_folders_add_refuses_dangerous(sandbox):
    for bad in (sandbox / "AppData", sandbox / ".ssh", sandbox, sandbox / "nope", "C:\\Windows", "C:\\"):
        code, out = run(sandbox, "config", "folders", "add", str(bad))
        assert code == 1 and "refused" in out, (bad, out)


def test_added_folder_inside_repo_warns(sandbox):
    code, out = run(sandbox, "config", "folders", "add", str(sandbox / "OneDrive" / "Desktop" / "hello-repo"))
    assert "protected project" in out


def test_rules_and_set(sandbox):
    code, out = run(sandbox, "config", "rules")
    assert code == 0 and "installer_age_days" in out
    code, out = run(sandbox, "config", "set", "installer_age_days", "60")
    assert code == 0 and "= 60" in out
    code, out = run(sandbox, "config", "set", "installer_age_days", "soon")
    assert code == 1
    code, out = run(sandbox, "config", "set", "recent_days", "0")
    assert code == 1
    code, out = run(sandbox, "config", "set", "nope", "1")
    assert code == 1


def test_rule_change_changes_suggestions(sandbox):
    run(sandbox, "scan")
    _, out = run(sandbox, "files")
    assert "ZetaToolSetup.exe" in out  # 90 days old > 30
    run(sandbox, "config", "set", "installer_age_days", "120")
    run(sandbox, "scan")
    _, out = run(sandbox, "files")
    assert "ZetaToolSetup.exe" not in out


def test_help_is_grouped():
    r = runner.invoke(app, ["--help"], env={"COLUMNS": "200"})
    assert r.exit_code == 0
    for panel in ("Look", "Decide", "Act", "Settings"):
        assert panel in r.output
