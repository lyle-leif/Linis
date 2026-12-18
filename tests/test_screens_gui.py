"""Desktop app bridge for the Screenshot Analyzer. Fake pictures, fake OCR, fake vision model."""

from __future__ import annotations

import json
import os
import random
import threading
import time
from pathlib import Path

import pytest

from linis.core import cleanup
from linis.devtools.sandbox import set_times
from linis.gui.api import Api

PIL = pytest.importorskip("PIL")
from PIL import Image, ImageDraw  # noqa: E402

SECRET = "SECRET-OCR-9931"
OLD = time.time() - 90 * 86400          # older than recent_days and the 30-day meme rule

# name -> (OCR text, vision answer)
SHOTS = {
    "Screenshot blank.png": ("", {"caption": "", "tags": ["blank"], "personal": False}),
    "Screenshot gcash.png": (f"GCash Ref No 5521 Amount sent PHP 500 {SECRET}",
                             {"caption": "A GCash payment receipt", "tags": ["receipt"], "personal": True}),
    "Screenshot quiz.png": ("Quiz 3 Module 2 Science", {"caption": "A school quiz", "tags": ["school"],
                                                        "personal": False}),
    "Screenshot meme.png": ("me at 3am lol", {"caption": "A funny cat meme", "tags": ["meme"], "personal": False}),
    "Screenshot article a.png": ("Ten facts about lighthouses and the sea",
                                 {"caption": "A web article about lighthouses", "tags": ["other"],
                                  "personal": False}),
    "Screenshot article b.png": ("Ten facts about lighthouses and the sea",
                                 {"caption": "A web article about lighthouses", "tags": ["other"],
                                  "personal": False}),
    "Screenshot chat.png": ("see you later", {"caption": "A private chat", "tags": ["chat"], "personal": True}),
}


def _picture(path: Path, seed: int, *, blank: bool = False, tweak: bool = False) -> None:
    im = Image.new("RGB", (320, 200), "white")
    if not blank:
        rnd = random.Random(seed)
        d = ImageDraw.Draw(im)
        for _ in range(14):
            x, y = rnd.randrange(300), rnd.randrange(180)
            d.rectangle([x, y, x + rnd.randrange(20, 120), y + rnd.randrange(10, 60)],
                        fill=(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)))
    if tweak:                                   # different bytes, same picture
        im.putpixel((0, 0), (250, 250, 250))
    im.save(path, "PNG")
    set_times(path, created=OLD, modified=OLD)


@pytest.fixture
def shots(ctx) -> Path:
    folder = Path(ctx.folders["Screenshots"])
    folder.mkdir(parents=True, exist_ok=True)
    for f in folder.iterdir():                  # the sandbox's own fake (not a real PNG) is not needed
        if f.is_file():
            f.unlink()
    for n, name in enumerate(SHOTS):
        _picture(folder / name, 7 if "article" in name else n, blank="blank" in name, tweak=name.endswith("b.png"))
    # the newer copy of the near-duplicate pair stays
    set_times(folder / "Screenshot article b.png", created=OLD, modified=OLD + 3600)
    return folder


def fake_ocr(path: str) -> str:
    return SHOTS.get(os.path.basename(path), SHOTS["Screenshot meme.png"])[0]


def fake_describe(path: str, text: str, model: str) -> dict:
    return dict(SHOTS.get(os.path.basename(path), SHOTS["Screenshot meme.png"])[1])


def _make(ctx, **extra) -> Api:
    kw = {"ocr_fn": fake_ocr, "describe_fn": fake_describe, "model": "fake-vl"}
    kw.update(extra)
    return Api(ctx, opener=lambda t: None, screens_kwargs=kw)


@pytest.fixture
def api(ctx, shots):
    a = _make(ctx)
    yield a
    _teardown(a, ctx)


def _teardown(a: Api, ctx) -> None:
    a.screens_cancel()
    if a._sc_thread is not None:
        a._sc_thread.join(10)
    for b in a._run(lambda: [dict(r) for r in a.conn.execute("SELECT id FROM batches")])["result"]:
        a._run(lambda b=b: cleanup.undo(ctx, a.conn, b["id"]))
    a.close()


def _wait(api: Api, timeout: float = 30.0) -> dict:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        p = api.screens_progress()
        if not p["running"]:
            return p
        time.sleep(0.05)
    raise AssertionError("analysis did not finish in time")


def _analyze(api: Api) -> dict:
    assert "error" not in api.scan()
    r = api.screens_start()
    assert r == {"started": True, "text_only": False}
    p = _wait(api)
    assert p["done"] and not p["error"] and not p["cancelled"], p
    return p


def test_start_poll_status(api):
    p = _analyze(api)
    assert p["n"] == len(SHOTS) and p["i"] == len(SHOTS)
    assert p["current_name"] in SHOTS and "Analyzed 7" in p["message"]
    assert p["result"]["analyzed"] == len(SHOTS) and p["result"]["vision_model"] == "fake-vl"
    st = api.screens_status()
    assert st["total"] == len(SHOTS) and st["analyzed"] == len(SHOTS) and st["pending"] == 0
    assert st["vision_model"] == "fake-vl" and st["running"] is False
    assert st["by_tag"]["receipt"] == 1 and st["by_tag"]["school"] == 1 and st["by_tag"]["blank"] == 1
    assert st["kept"] >= 3                       # receipt, school, private chat
    assert st["suggested"] >= 3 and st["suggested_bytes"] > 0
    o = api.overview()["screens"]
    assert o == {"analyzed": len(SHOTS), "total": len(SHOTS), "suggested": st["suggested"],
                 "suggested_bytes": st["suggested_bytes"]}


def test_list_by_tag_query_and_privacy(api):
    _analyze(api)
    all_ = api.screens_list()
    assert all_["count"] == len(SHOTS)
    blob = json.dumps(all_)
    assert SECRET not in blob and "GCash Ref No" not in blob and "ocr" not in blob   # OCR text never listed
    by = {i["name"]: i for i in all_["items"]}
    for i in all_["items"]:
        assert i["thumb"] and i["thumb"].startswith("file:///") and Path(i["folder"]).is_dir()

    # kept ones have no suggestion, so the page shows no tick box
    for name in ("Screenshot gcash.png", "Screenshot quiz.png", "Screenshot chat.png"):
        assert by[name]["kept_reason"] and by[name]["suggestion"] is None
    assert by["Screenshot blank.png"]["suggestion"]["confidence"] == "medium"
    assert by["Screenshot meme.png"]["suggestion"]["confidence"] == "low"
    dup = by["Screenshot article a.png"]["suggestion"]
    assert dup["confidence"] == "medium" and dup["keeper_name"] == "Screenshot article b.png"
    assert by["Screenshot article b.png"]["suggestion"] is None

    assert [i["name"] for i in api.screens_list("receipt")["items"]] == ["Screenshot gcash.png"]
    assert {i["name"] for i in api.screens_list("kept")["items"]} >= {"Screenshot gcash.png", "Screenshot quiz.png"}
    sug = {i["name"] for i in api.screens_list("suggested")["items"]}
    assert sug == {"Screenshot blank.png", "Screenshot meme.png", "Screenshot article a.png"}
    # the search reads the stored text server-side, but only names come back
    hit = api.screens_list(None, "5521 gcash")
    assert [i["name"] for i in hit["items"]] == ["Screenshot gcash.png"] and SECRET not in json.dumps(hit)
    assert [i["name"] for i in api.screens_list(None, "lighthouses")["items"]] == \
        ["Screenshot article b.png", "Screenshot article a.png"]
    assert api.screens_list("meme", "lighthouses")["items"] == []
    assert "error" in api.screens_list("nope")


def test_mark_suggested_blank_then_clean_preview(api):
    _analyze(api)
    by = {i["name"]: i for i in api.screens_list()["items"]}
    blank = by["Screenshot blank.png"]
    assert not blank["marked"]
    api.quick()                                     # "Tick all proven" never ticks screenshots
    assert not any(i["marked"] for i in api.screens_list()["items"])
    others = api._run(lambda: [r[0] for r in api.conn.execute("SELECT file_id FROM marks")])["result"]
    api.unmark(others)                              # the sandbox's own proven files: not part of this test
    r = api.mark([blank["id"]])
    assert r["marked"] == [blank["id"]] and not r["refused"]
    after = {i["name"]: i for i in api.screens_list("suggested")["items"]}
    assert after["Screenshot blank.png"]["marked"] and after["Screenshot blank.png"]["checked"]
    prev = api.clean_preview()
    assert [i["id"] for i in prev["items"] if i["reason"] is None] == [blank["id"]]
    assert api.unmark([blank["id"]])["ok"]
    assert api.clean_preview()["items"] == []


def test_second_start_refused_and_cancel(ctx, shots):
    gate = threading.Event()

    def slow_ocr(path: str) -> str:
        gate.wait(10)
        return fake_ocr(path)

    a = _make(ctx, ocr_fn=slow_ocr)
    try:
        assert "error" not in a.scan()
        assert a.screens_start()["started"]
        end = time.monotonic() + 10
        while a.screens_progress()["i"] < 1 and time.monotonic() < end:
            time.sleep(0.02)
        p = a.screens_progress()
        assert p["running"] and p["i"] == 1 and p["n"] == len(SHOTS)
        assert "already" in a.screens_start()["error"]
        assert "error" in a.scan()                   # no scan while the analysis runs
        assert "error" in a.screens_forget("forget")  # nor forget
        assert a.screens_cancel() == {"ok": True, "running": True}
        gate.set()
        p = _wait(a)
        assert p["cancelled"] and p["done"] and "Stopped early" in p["message"]
        assert a.screens_status()["analyzed"] == 1
        assert a.screens_cancel() == {"ok": True, "running": False}
        assert a.screens_start(True) == {"started": True, "text_only": True}   # a new run is allowed again
        p = _wait(a)
        assert not p["cancelled"] and p["result"]["vision_model"] is None
    finally:
        gate.set()
        _teardown(a, ctx)


def test_forget_needs_the_typed_word(api, ctx):
    _analyze(api)
    thumbs = Path(ctx.data_dir) / "thumbs"
    api.screens_list()
    assert thumbs.is_dir() and any(thumbs.iterdir())
    for word in ("", "delete", "yes", None):
        assert "error" in api.screens_forget(word)
    assert api.screens_status()["analyzed"] == len(SHOTS)
    assert api.screens_forget(" Forget ") == {"forgotten": len(SHOTS)}
    st = api.screens_status()
    assert st["analyzed"] == 0 and st["suggested"] == 0 and not thumbs.exists()
    assert api.screens_list()["items"] == []
    assert all(p.exists() for p in Path(ctx.folders["Screenshots"]).iterdir())   # pictures untouched


def _ids(api, *names):
    items = {i["name"]: i["id"] for i in api.screens_list()["items"]}
    return [items[n] for n in names]


def test_delete_selected_moves_only_those_and_undo_restores(api, shots):
    _analyze(api)
    pick = _ids(api, "Screenshot meme.png", "Screenshot quiz.png")
    other = _ids(api, "Screenshot article a.png")
    assert api.mark(other)["marked"] == other     # ticked on the Clean page; must not be cleaned here
    pre = api.screens_delete_preview(pick)
    assert [i["reason"] for i in pre["items"]] == [None, None] and pre["total"] > 0
    assert (shots / "Screenshot meme.png").exists()            # a preview moves nothing
    assert "error" in api.screens_delete(pick) and "error" in api.screens_delete(pick, "yes")
    assert (shots / "Screenshot quiz.png").exists()            # no confirmation, nothing moved
    r = api.screens_delete(pick, True)
    assert r["recycled"] == 2 and not r["skipped"] and not r["error"]
    assert not (shots / "Screenshot meme.png").exists() and not (shots / "Screenshot quiz.png").exists()
    assert (shots / "Screenshot article a.png").exists()       # a tick elsewhere is not cleaned
    assert {i["name"] for i in api.screens_list()["items"]} == set(SHOTS) - {"Screenshot meme.png", "Screenshot quiz.png"}
    listed = {b["id"]: b["label"] for b in api.bin_list()["batches"]}   # shown on the Recycle Bin page
    assert listed.get(r["batch_id"]) == "Screenshots: 2 files"
    u = api.undo(r["batch_id"])
    assert len(u["restored"]) == 2 and not u["failed"]
    assert (shots / "Screenshot meme.png").exists() and (shots / "Screenshot quiz.png").exists()


def test_delete_refuses_unknown_empty_and_last_exact_copy(api, shots):
    import shutil
    shutil.copy2(shots / "Screenshot meme.png", shots / "Screenshot meme copy.png")   # exact same bytes
    _analyze(api)
    for bad in ([], None, ["x"], [999999]):
        assert "error" in api.screens_delete_preview(bad)
        assert "error" in api.screens_delete(bad, True)
    both = _ids(api, "Screenshot meme.png", "Screenshot meme copy.png")
    pre = api.screens_delete_preview(both)
    assert sorted(bool(i["reason"]) for i in pre["items"]) == [False, True]   # one copy must stay
    r = api.screens_delete(both, True)
    assert r["recycled"] == 1
    assert (shots / "Screenshot meme.png").exists() != (shots / "Screenshot meme copy.png").exists()


def test_delete_sends_ids_and_returns_no_surprises(api, shots):
    _analyze(api)
    pre = api.screens_delete_preview(_ids(api, "Screenshot meme.png"))
    assert set(pre) == {"items", "total", "big_batch"}


# ---------------------------------------------------------------- automatic: no scan, no button
def test_find_new_reads_only_the_screenshots_folder(ctx, shots):
    from linis.core import db, screens

    assert str(ctx.home).lower() in str(shots).lower()         # sandbox only
    other = Path(ctx.folders["Downloads"]) / "Screenshot elsewhere.png"
    _picture(other, 99)
    conn = db.open_db(ctx)
    try:
        r = screens.find_new(ctx, conn)                        # no full scan before it
        assert r["found"] == len(SHOTS) and r["pending"] == len(SHOTS) and r["folder"]
        paths = {c["path"] for c in screens.candidates(ctx, conn)}
        assert str(other) not in paths and len(paths) == len(SHOTS)
        # a one-folder look is not "the last scan" of the Overview or the assistant
        assert conn.execute("SELECT 1 FROM scans WHERE status = 'done'").fetchone() is None
        assert screens.find_new(ctx, conn)["found"] == 0       # nothing new the second time
    finally:
        conn.close()


def test_find_new_skips_a_missing_folder(ctx, shots):
    import shutil

    from linis.core import db, screens

    assert str(ctx.home).lower() in str(shots).lower()
    shutil.rmtree(shots)
    conn = db.open_db(ctx)
    try:
        r = screens.find_new(ctx, conn)
        assert r["found"] == 0 and r["pending"] == 0 and r["skipped"]
    finally:
        conn.close()


def test_screens_auto_finds_and_analyzes_without_a_scan(api):
    r = api.screens_auto()
    assert r["found"] == len(SHOTS) and r["started"] and r["auto"] is True
    p = _wait(api)
    assert p["done"] and not p["error"]
    st = api.screens_status()
    assert st["analyzed"] == len(SHOTS) and st["pending"] == 0 and st["auto"] is True
    again = api.screens_auto()
    assert again["pending"] == 0 and not again["started"]
    assert api._run(lambda: api.conn.execute("SELECT COUNT(*) FROM marks").fetchone()[0])["result"] == 0


def test_screens_auto_respects_the_switch(api):
    assert api.ui_prefs_set({"screens_auto": False})["screens_auto"] is False
    r = api.screens_auto()
    assert r["found"] == len(SHOTS) and r["pending"] == len(SHOTS) and not r["started"] and r["auto"] is False
    st = api.screens_status()
    assert st["analyzed"] == 0 and st["pending"] == len(SHOTS) and st["auto"] is False


def test_screens_auto_does_not_start_twice(ctx, shots):
    gate = threading.Event()

    def slow(path, text, model):
        gate.wait(10)
        return fake_describe(path, text, model)

    a = _make(ctx, describe_fn=slow)
    try:
        assert a.screens_auto()["started"]
        second = a.screens_auto()
        assert second["running"] and not second["started"]
        gate.set()
        assert _wait(a)["done"]
    finally:
        gate.set()
        _teardown(a, ctx)


def test_tray_analyzes_new_screenshots_only_when_the_folder_changes(ctx, shots):
    from linis.core import db
    from linis.gui import tray

    assert str(ctx.home).lower() in str(shots).lower()
    calls = []
    kw = {"ocr_fn": lambda p: calls.append(p) or fake_ocr(p), "describe_fn": fake_describe, "model": "fake-vl"}
    t = tray.Tray(ctx, interval=0, screens_every=0, launcher=lambda argv: None, screens_kwargs=kw)
    notes = []
    t._notify = lambda title, text: notes.append(text)
    conn = db.open_db(ctx)
    try:
        new = t.screens_poll(conn)
        assert len(calls) == len(SHOTS) and new >= 1
        assert len(notes) == 1 and "Nothing was deleted" in notes[0]
        assert t.screens_poll(conn) == 0 and len(calls) == len(SHOTS)   # unchanged folder: nothing read
        _picture(shots / "Screenshot new.png", 42)
        t.screens_poll(conn)
        assert len(calls) == len(SHOTS) + 1                              # only the new one
        assert conn.execute("SELECT COUNT(*) FROM screens").fetchone()[0] == len(SHOTS) + 1
        assert conn.execute("SELECT COUNT(*) FROM marks").fetchone()[0] == 0   # the tray never ticks
        (ctx.data_dir / "ui.json").write_text(json.dumps({"screens_auto": False}), encoding="utf-8")
        _picture(shots / "Screenshot newer.png", 43)
        assert t.screens_poll(conn) == 0 and len(calls) == len(SHOTS) + 1   # the switch is off
    finally:
        conn.close()
