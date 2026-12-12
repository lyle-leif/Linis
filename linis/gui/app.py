"""``linis gui`` — the desktop window (pywebview on Edge WebView2, black theme).

No web server, no port: the page in ``web/`` calls ``api.Api`` directly through
pywebview's bridge. Everything runs on this laptop.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from linis import runtime
from linis.core.config import Context

WEB = runtime.resource("gui/web")
ICON = runtime.resource("gui/assets/linis.ico")


def profile_dir(ctx: Context, running: set[int] | None = None) -> str:
    """This window's WebView2 folder, ``.linis/webview/<process id>``.

    Without a fixed place, private mode makes a new folder in Temp each run and often fails to
    remove it. One per process, so closing one window can't delete another's (``linis gui``
    can open a second one). Folders left by processes that have ended are removed here.
    """
    base = ctx.data_dir / "webview"
    if running is None:
        from linis.core import inuse

        running = {p.pid for p in inuse.processes()}
    if running:     # no process list: can't tell what's stale, so leave everything
        try:
            old = [d for d in base.iterdir() if d.name.isdigit() and int(d.name) not in running]
        except OSError:
            old = []
        for d in old:
            shutil.rmtree(d, ignore_errors=True)
    return str(base / str(os.getpid()))


def run(ctx: Context, *, debug: bool = False) -> None:
    try:
        import webview
    except ImportError as e:  # pragma: no cover - depends on the install
        raise SystemExit("The desktop app needs pywebview:  pip install \"linis[gui]\"  (or  pip install pywebview)") from e

    from .api import Api

    api = Api(ctx)
    index = WEB / "index.html"
    if not index.is_file():
        raise SystemExit(f"The app's page is missing: {index}")
    webview.create_window("Linis" + (" · sandbox" if ctx.sandbox else ""), url=index.as_uri(),
                          js_api=api, width=1280, height=820, min_size=(1000, 640),
                          background_color="#000000", text_select=True)
    profile = profile_dir(ctx)
    try:
        kw = {"icon": str(ICON)} if ICON.is_file() else {}
        try:
            webview.start(debug=debug, private_mode=True, storage_path=profile, **kw)
        except TypeError:  # older pywebview without icon=
            webview.start(debug=debug, private_mode=True, storage_path=profile)
    finally:
        api.close()
