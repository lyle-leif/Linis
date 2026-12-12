"""``linis gui`` — the desktop window (pywebview on Edge WebView2, black theme).

No web server, no port: the page in ``web/`` calls ``api.Api`` directly through
pywebview's bridge. Everything runs on this laptop.
"""

from __future__ import annotations

from pathlib import Path

from linis import runtime
from linis.core.config import Context

WEB = runtime.resource("gui/web")
ICON = runtime.resource("gui/assets/linis.ico")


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
    try:
        kw = {"icon": str(ICON)} if ICON.is_file() else {}
        try:
            webview.start(debug=debug, private_mode=True, **kw)
        except TypeError:  # older pywebview without icon=
            webview.start(debug=debug, private_mode=True)
    finally:
        api.close()
