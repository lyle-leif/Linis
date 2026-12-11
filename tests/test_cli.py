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


def test_scan_outside_roots_command(sandbox):
    r = run(sandbox, "scan", str(sandbox / "remotes"))
    assert r.exit_code == 2
    assert "not inside a configured scan folder" in r.output
