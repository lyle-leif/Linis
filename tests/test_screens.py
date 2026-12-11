"""Screenshot Analyzer core: tags, suggestions and the cache. Fake images only."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from linis.core import cleanup, evidence, scanner, screens
from linis.devtools.sandbox import set_times

Image = pytest.importorskip("PIL.Image")
ImageDraw = pytest.importorskip("PIL.ImageDraw")

DAY = 86400


def _shot(folder: Path, name: str, *, color="white", lines=(), size=(800, 450), age_days=60, seed=0,
          dot: bool = False) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", size, color)
    d = ImageDraw.Draw(im)
    for i, line in enumerate(lines):
        d.text((20, 20 + 30 * i), line, fill="black")
    if seed:                                   # a different picture (block pattern)
        for k in range(8):
            if seed >> k & 1:
                d.rectangle([k * 100, 300, k * 100 + 90, 440], fill="navy")
    if dot:                                    # one pixel off: same picture, not the same bytes
        im.putpixel((size[0] - 1, size[1] - 1), (255, 0, 0))
    p = folder / name
    im.save(p)
    t = time.time() - age_days * DAY
    set_times(p, created=t, modified=t)         # created AND modified: Linis checks both for "recent"
    return p


def _texts(mapping: dict[str, str]):
    return lambda path: mapping.get(Path(path).name, "")


def _desc(mapping: dict[str, dict]):
    def f(path, text, model):
        return mapping.get(Path(path).name, {"caption": "", "tags": ["other"], "personal": False})
    return f


@pytest.fixture
def shots(ctx) -> Path:
    folder = ctx.folders["Screenshots"]
    for old in folder.glob("*"):          # the shared sandbox ships a fake screenshot: start clean
        if old.is_file():
            old.unlink()
    return folder


def _run(ctx, conn, texts, desc=None, **kw):
    scanner.scan(ctx, conn)
    return screens.analyze(ctx, conn, ocr_fn=_texts(texts), describe_fn=_desc(desc or {}), model="fake-vl", **kw)


def _sugg(conn) -> dict[str, dict]:
    out = {}
    for s in evidence.load(conn, min_confidence="low"):
        if s.get("kind") == "screenshot" or Path(s["path"]).suffix == ".png":
            out[Path(s["path"]).name] = s
    return out


def test_rule_tags_and_keep_reasons():
    assert screens.rule_tags("GCash Ref No 123 Amount sent PHP 500") == ["receipt"]
    assert "school" in screens.rule_tags("Module 3 Quiz - Grade 10")
    assert "id_document" in screens.rule_tags("REPUBLIC OF THE PHILIPPINES PhilSys")
    assert "code" in screens.rule_tags("def main():\n    import os")
    assert screens.keep_reason(["meme"], False) is None
    assert "receipt" in screens.keep_reason(["meme", "receipt"], False)
    assert screens.keep_reason(["chat"], True) == "Looks personal"


def test_fingerprint_blank_and_near_duplicate(tmp_path):
    a = _shot(tmp_path, "a.png", lines=["hello world"], seed=0b1011)
    b = _shot(tmp_path, "b.png", lines=["hello world"], seed=0b1011)
    blank = _shot(tmp_path, "blank.png", color="black")
    fa, fb = screens.fingerprint(str(a)), screens.fingerprint(str(b))
    assert screens.fingerprint(str(blank))["blank"] and not fa["blank"]
    fa["ocr_text"] = fb["ocr_text"] = "hello world"
    assert screens.near_duplicate(fa, fb)
    fb["ocr_text"] = "a completely different chat message here"
    assert not screens.near_duplicate(fa, fb)           # same UI, different content: not a duplicate


def test_suggestions_blank_neardup_meme_and_kept(ctx, conn, shots):
    _shot(shots, "Screenshot blank.png", color="black")
    _shot(shots, "Screenshot chat 1.png", lines=["hey see you later"], age_days=40)
    _shot(shots, "Screenshot chat 2.png", lines=["hey see you later"], age_days=20, dot=True)
    _shot(shots, "Screenshot meme.png", lines=["lol"], seed=0b10101010)
    _shot(shots, "Screenshot receipt.png", lines=["GCash"], seed=0b01010101)
    _shot(shots, "Screenshot school.png", lines=["quiz"], seed=0b11001100)
    _shot(shots, "Screenshot private.png", lines=["dm"], seed=0b00110011)
    texts = {"Screenshot chat 1.png": "hey see you later", "Screenshot chat 2.png": "hey see you later",
             "Screenshot meme.png": "when the code works lol",
             "Screenshot receipt.png": "GCash Ref No 99 Amount sent PHP 500",
             "Screenshot school.png": "Module 2 Quiz Grade 10", "Screenshot private.png": "my address is"}
    desc = {"Screenshot meme.png": {"caption": "a funny cat", "tags": ["meme"], "personal": False},
            "Screenshot private.png": {"caption": "a private chat", "tags": ["chat"], "personal": True},
            "Screenshot chat 1.png": {"caption": "chat", "tags": ["chat"], "personal": False},
            "Screenshot chat 2.png": {"caption": "chat", "tags": ["chat"], "personal": False}}
    r = _run(ctx, conn, texts, desc)
    assert r.done == 7 and not r.failed
    s = _sugg(conn)
    assert s["Screenshot blank.png"]["confidence"] == "medium"
    assert "Almost the same as" in " ".join(s["Screenshot chat 1.png"]["reasons"])     # older copy goes
    assert "Screenshot chat 2.png" not in s                                            # newest stays
    assert s["Screenshot meme.png"]["confidence"] == "low"
    for kept in ("Screenshot receipt.png", "Screenshot school.png", "Screenshot private.png"):
        assert kept not in s
    by = {i.name: i for i in screens.listing(conn)}
    assert "receipt" in by["Screenshot receipt.png"].kept_reason.lower()
    assert by["Screenshot private.png"].kept_reason == "Looks personal"


def test_model_cannot_tag_code_or_error(ctx, conn, shots):
    _shot(shots, "Screenshot meme.png", lines=["haha"])
    _run(ctx, conn, {"Screenshot meme.png": "haha"},
         {"Screenshot meme.png": {"caption": "meme", "tags": ["meme", "code"], "personal": False}})
    assert screens.listing(conn)[0].tags == ["meme"]


def test_recent_screenshots_are_not_suggested(ctx, conn, shots):
    _shot(shots, "Screenshot new blank.png", color="black", age_days=2)
    _run(ctx, conn, {})
    assert "Screenshot new blank.png" not in _sugg(conn)
    assert screens.listing(conn)[0].tags == ["blank"]          # analyzed and tagged, just held back


def test_quick_never_ticks_screenshots(ctx, conn, shots):
    _shot(shots, "Screenshot blank.png", color="black")
    _run(ctx, conn, {})
    assert "Screenshot blank.png" in _sugg(conn)
    q = cleanup.quick(ctx, conn)
    assert q.skipped_personal >= 1
    marked = {Path(r["path"]).name for r in conn.execute("SELECT f.path FROM marks m JOIN files f ON f.id = m.file_id")}
    assert "Screenshot blank.png" not in marked


def test_cache_and_redo(ctx, conn, shots):
    p = _shot(shots, "Screenshot a.png", lines=["one"])
    calls = []
    scanner.scan(ctx, conn)
    ocr = lambda path: calls.append(path) or "one"  # noqa: E731
    screens.analyze(ctx, conn, ocr_fn=ocr, describe_fn=_desc({}), model="m")
    r = screens.analyze(ctx, conn, ocr_fn=ocr, describe_fn=_desc({}), model="m")
    assert len(calls) == 1 and r.skipped == 1 and r.done == 0
    _shot(shots, "Screenshot a.png", lines=["two"], age_days=59)          # content changed
    scanner.scan(ctx, conn)
    assert screens.analyze(ctx, conn, ocr_fn=ocr, describe_fn=_desc({}), model="m").done == 1
    assert screens.analyze(ctx, conn, ocr_fn=ocr, describe_fn=_desc({}), model="m", redo=True).done == 1
    assert p.exists()


def test_text_only_when_no_vision_model(ctx, conn, shots, monkeypatch):
    _shot(shots, "Screenshot a.png", lines=["x"])
    scanner.scan(ctx, conn)
    monkeypatch.setattr(screens, "vision_model", lambda conn, installed=None: None)
    r = screens.analyze(ctx, conn, ocr_fn=lambda p: "GCash Amount sent PHP 5",
                        describe_fn=lambda *a: pytest.fail("no model: must not be called"))
    assert r.done == 1 and r.vision_model is None and "qwen2.5vl" in r.message
    assert screens.listing(conn)[0].tags == ["receipt"]


def test_cancel_limit_failures_and_search(ctx, conn, shots):
    for i in range(4):
        _shot(shots, f"Screenshot {i}.png", lines=[f"n{i}"], seed=i + 1)
    (shots / "Screenshot broken.png").write_bytes(b"not an image")
    scanner.scan(ctx, conn)
    r = screens.analyze(ctx, conn, ocr_fn=lambda p: "", describe_fn=_desc({}), model="m", limit=2)
    assert r.done + len(r.failed) == 2
    r = screens.analyze(ctx, conn, ocr_fn=lambda p: "", describe_fn=_desc({}), model="m", cancel=lambda: True)
    assert r.cancelled and r.done == 0
    r = screens.analyze(ctx, conn, ocr_fn=lambda p: "GCash 500" if Path(p).name == "Screenshot 3.png" else "", describe_fn=_desc({}),
                        model="m")
    assert any("broken" in p for p, _ in r.failed)
    hits = screens.search(conn, "gcash 500")
    assert [h.name for h in hits] == ["Screenshot 3.png"]
    assert screens.search(conn, "nothing like this") == []


def test_vision_errors_do_not_stop_the_run(ctx, conn, shots):
    _shot(shots, "Screenshot a.png", lines=["a"])
    scanner.scan(ctx, conn)

    def boom(*a):
        raise RuntimeError("model crashed")
    r = screens.analyze(ctx, conn, ocr_fn=lambda p: "a", describe_fn=boom, model="m")
    assert r.done == 1 and "vision" in r.failed[0][1]


def test_thumbnail_and_forget(ctx, conn, shots):
    p = _shot(shots, "Screenshot a.png", lines=["a"], size=(1600, 900))
    _run(ctx, conn, {"Screenshot a.png": "a"})
    info = screens.listing(conn)[0]
    t = screens.thumbnail(ctx, info)
    assert t and Path(t).is_file() and str(ctx.data_dir) in t
    with Image.open(t) as im:
        assert max(im.size) <= screens.THUMB
    assert screens.forget(ctx, conn) == 1
    assert screens.listing(conn) == [] and not screens.thumbs_dir(ctx).exists() and p.exists()


def test_vision_model_choice(conn):
    from linis.core import db

    assert screens.vision_model(conn, installed=["qwen2.5:7b", "qwen2.5vl:3b"]) == "qwen2.5vl:3b"
    assert screens.vision_model(conn, installed=["qwen2.5:7b"]) is None
    db.set_setting(conn, "vision_model", "off")
    assert screens.vision_model(conn, installed=["qwen2.5vl:3b"]) is None


def test_real_windows_ocr_smoke(tmp_path):
    if not screens.ocr_available():
        pytest.skip("Windows OCR not available")
    from PIL import ImageFont

    try:
        font = ImageFont.truetype("arial.ttf", 40)
    except OSError:
        pytest.skip("no Arial font")
    im = Image.new("RGB", (900, 200), "white")
    ImageDraw.Draw(im).text((20, 60), "Linis test 2026", fill="black", font=font)
    p = tmp_path / "s.png"
    im.save(p)
    assert "Linis test 2026" in screens.ocr(str(p))


def test_vision_failure_is_retried_next_run(ctx, conn, shots):
    _shot(shots, "Screenshot a.png", lines=["a"])
    scanner.scan(ctx, conn)

    def boom(*a):
        raise RuntimeError("Ollama answered with HTTP 500.")
    r = screens.analyze(ctx, conn, ocr_fn=lambda p: "a", describe_fn=boom, model="m")
    assert r.vision_failed == 1 and "retried next time" in r.message
    assert screens.listing(conn)[0].model is None
    r = screens.analyze(ctx, conn, ocr_fn=lambda p: "a",
                        describe_fn=lambda *a: {"caption": "a meme", "tags": ["meme"], "personal": False}, model="m")
    assert r.done == 1 and screens.listing(conn)[0].caption == "a meme"
    assert screens.analyze(ctx, conn, ocr_fn=lambda p: "a", describe_fn=boom, model="m").skipped == 1


def test_describe_reloads_model_after_ollama_error(conn, tmp_path, monkeypatch):
    from linis.core import llm

    p = _shot(tmp_path, "s.png", lines=["x"])
    calls, unloaded = [], []

    def chat(url, model, messages, **kw):
        calls.append(model)
        if len(calls) == 1:
            raise llm.LLMError("Ollama answered with HTTP 500.", "http")
        return {"content": '{"caption": "a chat", "tags": ["chat"], "personal": false}'}
    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(llm, "unload", lambda url, model: unloaded.append(model))
    d = screens.describe(conn, str(p), "x", "qwen2.5vl:3b")
    assert d["tags"] == ["chat"] and unloaded == ["qwen2.5vl:3b"] and len(calls) == 2
