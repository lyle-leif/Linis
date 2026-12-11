"""Uninstall strings from the registry are messy: find the real program, never a decoy."""

from __future__ import annotations

from pathlib import Path

import pytest

from linis.core import apps


def _exe(p: Path) -> str:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"MZ")
    return str(p)


def test_unquoted_path_with_space_skips_decoy_file(tmp_path):
    decoy = tmp_path / "Lyle"                       # like C:\Users\Lyle next to C:\Users\Lyle Daniel
    decoy.write_bytes(b"not a program")
    exe = _exe(tmp_path / "Lyle Daniel" / "AppData" / "Local" / "CapCut" / "Apps" / "uninst.exe")
    assert apps.uninstall_command(apps.App("CapCut", uninstall=exe)) == [exe]


def test_unquoted_with_arguments(tmp_path):
    exe = _exe(tmp_path / "Lyle Daniel" / "Discord" / "Update.exe")
    assert apps.uninstall_command(apps.App("Discord", uninstall=f"{exe} --uninstall")) == [exe, "--uninstall"]


def test_longest_existing_exe_wins(tmp_path):
    inner = _exe(tmp_path / "My Tools" / "setup.exe uninstaller" / "real.exe")
    _exe(tmp_path / "My Tools" / "setup.exe")
    cmd = f"{inner} /S"
    assert apps.uninstall_command(apps.App("T", uninstall=cmd)) == [inner, "/S"]


def test_quoted_path_with_quoted_argument(tmp_path):
    exe = _exe(tmp_path / "Program Files" / "Epson" / "setup.exe")
    cmd = f'"{exe}" /R /P:"EPSON L3210 Series"'
    assert apps.uninstall_command(apps.App("E", uninstall=cmd)) == [exe, "/R", "/P:EPSON L3210 Series"]


def test_msi_and_bare_program_names():
    a = apps.App("X", uninstall="MsiExec.exe /I{11111111-2222-3333-4444-555555555555}")
    assert apps.uninstall_command(a) == ["msiexec.exe", "/x", "{11111111-2222-3333-4444-555555555555}"]
    b = apps.App("Y", uninstall="rundll32.exe dfshim.dll,ShArpMaintain app.application")
    assert apps.uninstall_command(b, exists=lambda p: False)[0] == "rundll32.exe"


def test_missing_uninstaller_is_a_clear_error(tmp_path):
    with pytest.raises(apps.UninstallerMissing, match="missing"):
        apps.uninstall_command(apps.App("Gone", uninstall=str(tmp_path / "Gone App" / "uninst.exe")))
    with pytest.raises(apps.UninstallerMissing):
        apps.uninstall_command(apps.App("Gone", uninstall=f'"{tmp_path / "nope.exe"}" /S'))


def test_uninstall_reports_missing_file_and_offers_force(ctx, tmp_path):
    a = apps.App("Gone", uninstall=str(tmp_path / "Gone App" / "uninst.exe"))
    import dataclasses

    ctx_real = dataclasses.replace(ctx, sandbox=False)   # real path check; the runner is still fake
    r = apps.uninstall(ctx_real, a, runner=lambda c: pytest.fail("must not run"))
    assert not r.started and "missing" in r.message and "Force remove" in r.message


def test_dev_tool_needs_explicit_permission(ctx):
    py = apps.App("Python 3.14.3 (64-bit)", uninstall="py-uninstall.exe")
    py.protected = apps.protection(py)
    assert apps.is_dev_tool(py) and apps.hard_block(py) is None
    ran = []
    assert not apps.uninstall(ctx, py, runner=ran.append).started and ran == []
    r = apps.uninstall(ctx, py, runner=lambda c: ran.append(c) or 0, allow_dev_tool=True, timeout=0, poll=0,
                       sleep=lambda s: None)
    assert r.started and ran == [["py-uninstall.exe"]]


def test_windows_parts_stay_blocked_even_when_dev_allowed(ctx):
    drv = apps.App("Realtek Audio Driver", publisher="Realtek", uninstall="x.exe", system_component=True)
    drv.protected = apps.protection(drv)
    assert apps.hard_block(drv)
    assert not apps.uninstall(ctx, drv, runner=lambda c: 0, allow_dev_tool=True).started
