"""Real app and folder icons: read from Windows, kept as small PNGs in ~/.linis/icons."""

from __future__ import annotations

import dataclasses
import json
import os
import struct
import sys
from pathlib import Path

import pytest

from linis.core import apps, icons
from linis.core.config import make_context
from linis.gui.api import ICONS_MAX, Api

windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows icons")
NOTEPAD = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "notepad.exe")


@pytest.fixture
def real(tmp_path):
    """A non-sandbox context whose data folder is a temp folder: icons may come from real files."""
    home = tmp_path / "home"
    home.mkdir()
    ctx = dataclasses.replace(make_context(home), sandbox=False)
    assert str(ctx.data_dir).startswith(str(tmp_path))
    return ctx


def _png_size(path: str) -> tuple[int, int]:
    b = Path(path).read_bytes()
    assert b[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", b[16:24])


def test_png_writer():
    png = icons.png_bytes(2, 1, bytes([255, 0, 0, 255, 0, 255, 0, 128]))
    assert png.startswith(b"\x89PNG") and png.endswith(b"IEND\xaeB`\x82")


@pytest.mark.parametrize("value,expect", [
    (r'"C:\Apps\x.exe",0', (r"C:\Apps\x.exe", 0)),
    (r"C:\Apps\x.exe,-101", (r"C:\Apps\x.exe", -101)),
    (r"C:\Apps\x.ico", (r"C:\Apps\x.ico", 0)),
    ("", None), ("x.exe", None), ("   ", None),
])
def test_parse_display_icon(value, expect):
    assert icons.parse_display_icon(value) == expect


@windows
def test_app_icon_from_exe_is_a_48px_png_and_cached(real):
    p = icons.app_icon(real, NOTEPAD)
    assert p and Path(p).parent == icons.icons_dir(real)
    assert _png_size(p) == (48, 48)
    mtime = os.stat(p).st_mtime_ns
    assert icons.app_icon(real, NOTEPAD) == p and os.stat(p).st_mtime_ns == mtime     # reused, not redone


@windows
def test_folder_icon_is_a_png(real, tmp_path):
    p = icons.folder_icon(real, str(tmp_path))
    assert p and _png_size(p)[0] in (16, 24, 32, 48)


@windows
def test_missing_or_broken_source_gives_none_and_caches_nothing(real, tmp_path):
    assert icons.app_icon(real, str(tmp_path / "nope.exe")) is None
    junk = tmp_path / "junk.exe"
    junk.write_bytes(b"not a program")
    assert icons.app_icon(real, str(junk)) is None
    d = icons.icons_dir(real)
    assert not d.exists() or not list(d.iterdir())


@windows
def test_no_handle_leak(real):
    import ctypes
    gr = ctypes.windll.user32.GetGuiResources
    me = ctypes.windll.kernel32.GetCurrentProcess()
    icons._failed.clear()
    before = gr(me, 0)
    for _ in range(200):
        icons._extract_file_icon(NOTEPAD, 0)
        icons._extract_shell_icon(str(real.home))
    assert gr(me, 0) - before < 20          # GDI objects stay flat


def test_sandbox_never_touches_real_paths(ctx):
    assert ctx.sandbox
    assert icons.app_icon(ctx, NOTEPAD) is None
    assert icons.folder_icon(ctx, os.environ.get("SystemRoot", r"C:\Windows")) is None


def test_app_source_falls_back_to_the_install_folder(tmp_path):
    folder = tmp_path / "Tool"
    folder.mkdir()
    (folder / "unins000.exe").write_bytes(b"x" * 900)
    (folder / "tool.exe").write_bytes(b"x" * 100)
    assert icons.app_source("", str(folder), "Tool") == (str(folder / "tool.exe"), 0)
    assert icons.app_source("", "", "Tool") is None


def test_old_apps_report_without_icon_still_loads():
    old = {"created_at": 1, "apps": [{"name": "Old", "data": [["C:\\x", 5]], "retired_field": 1}]}
    rep = apps.AppsReport.from_json(json.dumps(old))
    assert rep.apps[0].icon == "" and rep.apps[0].data == [("C:\\x", 5)]


def test_icons_api_only_folders_linis_listed(ctx):
    a = Api(ctx, opener=lambda t: None)
    try:
        assert "error" in a.icons("app", ["x"] * (ICONS_MAX + 1))
        assert "error" in a.icons("drive", [])
        r = a.icons("folder", [str(ctx.home)])
        assert r == {"icons": {str(ctx.home): None}}                  # never listed: no icon asked for
        a._saw([str(ctx.home)])
        assert str(ctx.home) in a.icons("folder", [str(ctx.home)])["icons"]
        assert a.icons("app", ["No such app"]) == {"icons": {"No such app": None}}
    finally:
        a.close()


@windows
def test_display_icon_from_registry_reads_only_and_never_fails():
    assert icons.display_icon_from_registry("") == ""
    assert icons.display_icon_from_registry("BOGUS\\Software\\x") == ""
    assert icons.display_icon_from_registry("HKLM") == ""
    assert icons.display_icon_from_registry("HKCU\\Software\\Linis-test-no-such-key-41f3") == ""


def test_sandbox_app_icon_never_reads_the_registry(ctx, monkeypatch):
    called = []
    monkeypatch.setattr(icons, "display_icon_from_registry", lambda k: called.append(k) or "")
    a = Api(ctx, opener=lambda t: None)
    try:
        app = apps.App(name="X", reg_key="HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\X")
        assert a._app_icon(app) is None and called == []
    finally:
        a.close()
