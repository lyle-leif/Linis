from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from linis.core import db
from linis.core.config import make_context
from linis.devtools.sandbox import build_sandbox

_TEMPLATE: Path | None = None


@pytest.fixture(scope="session")
def sandbox_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build the (slow, git-heavy) sandbox once per test session."""
    global _TEMPLATE
    if _TEMPLATE is None:
        _TEMPLATE = build_sandbox(tmp_path_factory.mktemp("template") / "home")
    return _TEMPLATE


@pytest.fixture
def sandbox(sandbox_template: Path, tmp_path: Path) -> Path:
    """A fresh copy of the sandbox for each test (tests may delete files)."""
    dest = tmp_path / "home"
    shutil.copytree(sandbox_template, dest, symlinks=True, copy_function=shutil.copy2)
    # copy2 keeps mtimes but not creation times; restore them.
    from linis.devtools.sandbox import set_times
    import os

    for src in sandbox_template.rglob("*"):
        if src.is_file() and ".git" not in src.parts:
            st = os.stat(src)
            set_times(dest / src.relative_to(sandbox_template), created=st.st_birthtime, modified=st.st_mtime)
    return dest.resolve()


@pytest.fixture(autouse=True)
def _return_test_files_from_recycle_bin(tmp_path: Path):
    """Safety net: tests use the real Recycle Bin with fake files.

    If a test fails half-way, its fake files could stay in the user's bin.
    After every test, restore anything that came from this test's temp folder
    (moving it back — nothing is ever permanently deleted).
    """
    yield
    from linis.core import recyclebin
    from linis.core.config import is_within

    for e in recyclebin.list_entries("C:"):
        if is_within(e.original, tmp_path):
            try:
                recyclebin.restore(e)
            except OSError:
                pass


@pytest.fixture
def ctx(sandbox: Path):
    return make_context(sandbox)


@pytest.fixture
def conn(ctx):
    c = db.open_db(ctx)
    yield c
    c.close()
