from __future__ import annotations

import builtins
import time

import pytest

from linis.core import browser, cleanup, evidence, scanner


@pytest.fixture
def scanned(ctx, conn):
    scanner.scan(ctx, conn)
    evidence.refresh(ctx, conn)
    return conn


def entry(entries, name):
    return next(e for e in entries if e.name == name)


def test_lists_files_and_folders(ctx, scanned, sandbox):
    es = browser.list_dir(ctx, scanned, sandbox / "Downloads")
    names = {e.name for e in es}
    assert {"report.pdf", "photo.jpg", "project", "partial", ".env"} <= names
    assert entry(es, "project").is_dir and not entry(es, "report.pdf").is_dir
    dup = entry(es, "photo (1).jpg")
    assert dup.selectable and dup.file_id and dup.size > 0


def test_blocked_entries_are_locked_with_a_reason(ctx, scanned, sandbox):
    dl = browser.list_dir(ctx, scanned, sandbox / "Downloads")
    for name in (".env", "id_rsa", "python-3.14.3-amd64.exe"):
        e = entry(dl, name)
        assert not e.selectable and e.reason, name
    # Repo contents: locked.
    repo = browser.list_dir(ctx, scanned, sandbox / "OneDrive" / "Desktop" / "hello-repo")
    assert repo and all(not e.selectable for e in repo)
    assert any("project" in (e.reason or "") for e in repo)
    # Repo folder from outside: locked too.
    desk = browser.list_dir(ctx, scanned, sandbox / "OneDrive" / "Desktop")
    assert not entry(desk, "hello-repo").selectable
    # AppData / outside the scan folders: view only.
    ad = browser.list_dir(ctx, scanned, sandbox / "AppData" / "Local" / "Temp")
    assert ad and all(not e.selectable and "view only" in e.reason for e in ad)
    home = browser.list_dir(ctx, scanned, sandbox)
    assert not entry(home, ".ssh").selectable


def test_tick_file_is_an_ordinary_mark(ctx, scanned, sandbox):
    state = browser.BrowserState(ctx, scanned, sandbox / "Downloads")
    state.focus = "files"
    state.file_cursor = next(i for i, e in enumerate(state.files) if e.name == "photo (1).jpg")
    state.toggle()
    assert "ticked" in state.message
    marks = cleanup.list_marks(scanned)
    assert [m["name"] for m in marks] == ["photo (1).jpg"] and marks[0]["source"] == "browse"
    assert browser.picked(scanned)[0] == 1
    # Toggling again removes it.
    state.file_cursor = next(i for i, e in enumerate(state.files) if e.name == "photo (1).jpg")
    state.toggle()
    assert cleanup.list_marks(scanned) == []


def test_locked_file_cannot_be_ticked(ctx, scanned, sandbox):
    state = browser.BrowserState(ctx, scanned, sandbox / "Downloads")
    state.focus = "files"
    state.file_cursor = next(i for i, e in enumerate(state.files) if e.name == ".env")
    state.toggle()
    assert "can't tick" in state.message
    assert cleanup.list_marks(scanned) == []


def test_tick_folder_ticks_only_allowed_files(ctx, scanned, sandbox):
    desk = browser.list_dir(ctx, scanned, sandbox / "OneDrive" / "Desktop")
    res = browser.toggle_folder(ctx, scanned, entry(desk, "py-notes"))
    names = {m["name"] for m in cleanup.list_marks(scanned)}
    # main.py and pyproject.toml are programming files -> skipped; cache.tmp is allowed.
    assert "main.py" not in names and "pyproject.toml" not in names
    assert res.refused >= 2
    dl = browser.list_dir(ctx, scanned, sandbox / "Downloads")
    res = browser.toggle_folder(ctx, scanned, entry(dl, "partial"))
    assert res.ticked == 1 and "a.txt" in {m["name"] for m in cleanup.list_marks(scanned)}
    # Folder shows how many ticked files it holds; toggling again unticks them.
    dl = browser.list_dir(ctx, scanned, sandbox / "Downloads")
    assert entry(dl, "partial").ticked_inside == 1
    res = browser.toggle_folder(ctx, scanned, entry(dl, "partial"))
    assert res.unticked == 1 and "a.txt" not in {m["name"] for m in cleanup.list_marks(scanned)}


def test_last_copy_of_duplicate_is_refused(ctx, scanned, sandbox):
    dl = browser.list_dir(ctx, scanned, sandbox / "Downloads")
    browser.toggle_file(ctx, scanned, entry(dl, "photo.jpg"))
    browser.toggle_file(ctx, scanned, entry(dl, "photo (1).jpg"))
    pics = browser.list_dir(ctx, scanned, sandbox / "OneDrive" / "Pictures")
    res = browser.toggle_file(ctx, scanned, entry(pics, "photo.jpg"))
    assert res.refused == 1 and "last" in res.message


def test_navigation_sort_filter(ctx, scanned, sandbox):
    state = browser.BrowserState(ctx, scanned, sandbox / "Downloads")
    state.set_filter("photo")
    assert {e.name for e in state.files} == {"photo.jpg", "photo (1).jpg"}
    state.set_filter("")
    state.cycle_sort()
    assert state.sort == "size"
    sizes = [e.size for e in state.files]
    assert sizes == sorted(sizes, reverse=True)
    state.focus = "dirs"
    state.dir_cursor = next(i for i, d in enumerate(state.dirs) if d.name == "project")
    state.open_current()
    assert state.cwd.name == "project"
    state.up()
    assert state.cwd.name == "Downloads" and state.current.name == "project"


def test_folder_sizes_measured_in_background(ctx, scanned, sandbox):
    sizer = browser.FolderSizer()
    try:
        es = browser.list_dir(ctx, scanned, sandbox / "Downloads", sizer)
        assert entry(es, "project").size is None
        assert sizer.wait(str(sandbox / "Downloads" / "project")) is not None
        es = browser.list_dir(ctx, scanned, sandbox / "Downloads", sizer)
        assert entry(es, "project").size > 0
    finally:
        sizer.close()


def test_browsing_never_opens_files(ctx, scanned, sandbox, monkeypatch):
    opened = []
    real = builtins.open

    def spy(file, *a, **k):
        opened.append(str(file))
        return real(file, *a, **k)

    monkeypatch.setattr(builtins, "open", spy)
    for p in (sandbox / "Downloads", sandbox / "OneDrive" / "Documents", sandbox / "AppData" / "Local" / "Temp"):
        browser.list_dir(ctx, scanned, p)
    assert not [o for o in opened if str(sandbox) in o]


def test_peek_never_shows_secrets(ctx, scanned, sandbox):
    state = browser.BrowserState(ctx, scanned, sandbox / "Downloads")
    state.focus = "files"
    state.file_cursor = next(i for i, e in enumerate(state.files) if e.name == ".env")
    state.load_preview()
    assert "fake-sandbox-value" not in "\n".join(state.preview)


def _drive(state, keys: str):
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    from linis.cli.browse_cmd import run_browser

    with create_pipe_input() as inp:
        inp.send_text(keys)
        with create_app_session(input=inp, output=DummyOutput()):
            return run_browser(state)


def test_browser_screen_keys(ctx, scanned, sandbox):
    state = browser.BrowserState(ctx, scanned, sandbox / "Downloads")
    state.sizer.close()
    # filter to "photo (1)", keep filter, tick it, then r = go to review
    action = _drive(state, "/photo (1)\r r")
    assert action == "review"
    assert [m["name"] for m in cleanup.list_marks(scanned)] == ["photo (1).jpg"]


def test_browser_screen_quit(ctx, scanned, sandbox):
    state = browser.BrowserState(ctx, scanned, sandbox / "Downloads")
    state.sizer.close()
    assert _drive(state, "q") is None


def test_browse_cli(sandbox):
    from tests.test_cli import run

    r = run(sandbox, "browse")
    assert r.exit_code == 1 and "No scan yet" in r.output
    r = run(sandbox, "--help")
    assert "browse" in r.output


def test_quitting_never_waits_for_folder_sizes(sandbox, tmp_path):
    """Regression: Python used to wait for background measuring before giving the prompt back."""
    import subprocess
    import sys

    code = (
        "import time, linis.core.storage as st\n"
        "st.measure = lambda p, **k: (time.sleep(60), (0, 0, {}, 0))[1]\n"
        "from linis.core.browser import FolderSizer\n"
        f"s = FolderSizer(); s.get(r'{sandbox}'); time.sleep(0.5); s.close()\n"
    )
    t = time.time()
    subprocess.run([sys.executable, "-c", code], check=True, timeout=30)
    assert time.time() - t < 15
