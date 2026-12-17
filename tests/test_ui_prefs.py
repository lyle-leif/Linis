"""Window look settings (where the mascot sits): saved in ~/.linis/ui.json, only known keys kept."""

from __future__ import annotations

import json

import pytest

from linis.gui.api import UI_PREFS_FILE, Api


@pytest.fixture
def api(ctx):
    a = Api(ctx)
    yield a
    a.close()


def test_empty_when_nothing_saved(api):
    assert api.ui_prefs() == {}


def test_round_trip_and_file_in_data_dir(api, ctx):
    assert api.ui_prefs_set({"mascot": {"x": 0.25, "y": 1}}) == {"mascot": {"x": 0.25, "y": 1.0}}
    assert api.ui_prefs() == {"mascot": {"x": 0.25, "y": 1.0}}
    saved = json.loads((ctx.data_dir / UI_PREFS_FILE).read_text(encoding="utf-8"))
    assert saved == {"mascot": {"x": 0.25, "y": 1.0}}
    # a new window (new Api) sees the same place
    b = Api(ctx)
    try:
        assert b.ui_prefs() == {"mascot": {"x": 0.25, "y": 1.0}}
    finally:
        b.close()


@pytest.mark.parametrize("bad", [
    None, "x", [], {}, {"other": 1}, {"mascot": "corner"}, {"mascot": {"x": 0.5}},
    {"mascot": {"x": -0.1, "y": 0.5}}, {"mascot": {"x": 0.5, "y": 1.5}}, {"mascot": {"x": "a", "y": 0}},
    {"mascot": {"x": float("nan"), "y": 0}},
])
def test_bad_values_are_refused_and_nothing_written(api, ctx, bad):
    r = api.ui_prefs_set(bad)
    assert "error" in r
    assert not (ctx.data_dir / UI_PREFS_FILE).exists()


def test_unknown_keys_dropped(api):
    r = api.ui_prefs_set({"mascot": {"x": 0, "y": 0, "z": 9}, "theme": "pink"})
    assert r == {"mascot": {"x": 0.0, "y": 0.0}}


@pytest.mark.parametrize("content", ["{not json", "[1, 2]", '{"mascot": {"x": 7, "y": 0}}', ""])
def test_broken_file_reads_as_empty(api, ctx, content):
    ctx.data_dir.mkdir(parents=True, exist_ok=True)
    (ctx.data_dir / UI_PREFS_FILE).write_text(content, encoding="utf-8")
    assert api.ui_prefs() == {}
    assert api.ui_prefs_set({"mascot": {"x": 0.5, "y": 0.5}}) == {"mascot": {"x": 0.5, "y": 0.5}}


def test_theme_is_saved_beside_the_mascot(api):
    assert api.ui_prefs_set({"mascot": {"x": 0.5, "y": 0.5}}) == {"mascot": {"x": 0.5, "y": 0.5}}
    assert api.ui_prefs_set({"theme": "mono"}) == {"mascot": {"x": 0.5, "y": 0.5}, "theme": "mono"}
    assert api.ui_prefs_set({"theme": "green"})["theme"] == "green"
    assert "error" in api.ui_prefs_set({"theme": ["mono"]})
    assert api.ui_prefs()["theme"] == "green"
