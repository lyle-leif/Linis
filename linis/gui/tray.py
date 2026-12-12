"""The tray icon: watches Downloads in the background and says what can go (PRD S18).

Started only by ``Linis.exe --tray`` (Start with Windows, off by default) or by hand.
It only notifies: the watcher runs with ``mark=False``, so nothing is ticked and
nothing is deleted. "Open Linis" opens the normal window, where the user decides.
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from linis import runtime
from linis.core import audit, db, startup, summarize
from linis.core.config import Context
from linis.core.watcher import Event, WatchError, Watcher

TITLE = "Linis"


class Notifier:
    """Collects new finds and turns them into at most one notification every ``every`` seconds."""

    def __init__(self, notify: Callable[[str, str], None], *, every: float = 30.0,
                 clock: Callable[[], float] = time.time) -> None:
        self.notify, self.every, self.clock = notify, every, clock
        self.pending: list[Event] = []
        self._last = float("-inf")
        self.sent = 0

    def add(self, events: list[Event]) -> None:
        seen = {e.path for e in self.pending}
        for e in events:
            if e.can_go and e.path not in seen:
                self.pending.append(e)
                seen.add(e.path)

    def flush(self) -> str | None:
        if not self.pending or self.clock() - self._last < self.every:
            return None
        text = message(self.pending)
        self.pending = []
        self._last = self.clock()
        self.sent += 1
        try:
            self.notify(TITLE, text)
        except Exception:  # noqa: BLE001 - a failed balloon must never stop the watcher
            pass
        return text


def message(events: list[Event]) -> str:
    if len(events) == 1:
        e = events[0]
        why = e.message.split(" → ")[0]
        return f"{Path(e.path).name} ({summarize.size_text(e.size)}) can go: {why}. Open Linis to review."
    total = sum(e.size for e in events)
    return (f"{len(events)} new files in Downloads can go ({summarize.size_text(total)}). "
            "Open Linis to review. Nothing was deleted.")


class Tray:
    def __init__(self, ctx: Context, *, interval: float = 10.0,
                 watcher_factory: Callable | None = None,
                 launcher: Callable[[list[str]], None] | None = None) -> None:
        self.ctx = ctx
        self.interval = interval
        self.watcher_factory = watcher_factory or (lambda c, conn: Watcher(c, conn, interval=interval, mark=False))
        self.launcher = launcher or _launch
        self.stop = threading.Event()
        self.paused = threading.Event()
        self.icon = None
        self.notifier = Notifier(self._notify)
        self.error: str | None = None

    # ------------------------------------------------------------------ watching
    def _notify(self, title: str, text: str) -> None:
        if self.icon is not None:
            self.icon.notify(text, title)

    def watch_loop(self, *, max_polls: int | None = None) -> None:
        """Poll Downloads until stopped. Own DB connection; read-only (mark=False)."""
        conn = db.open_db(self.ctx)
        try:
            try:
                w = self.watcher_factory(self.ctx, conn)
            except WatchError as e:
                self.error = str(e)
                self._notify(TITLE, f"Can't watch Downloads: {e}")
                return
            assert not getattr(w, "mark", False), "the tray never ticks files"
            polls = 0
            while not self.stop.is_set():
                if not self.paused.is_set():
                    try:
                        self.notifier.add(w.poll())
                    except Exception as e:  # noqa: BLE001 - keep watching after one bad look
                        audit.log(self.ctx, "tray_error", error=str(e))
                    self.notifier.flush()
                    polls += 1
                    if max_polls is not None and polls >= max_polls:
                        break
                self.stop.wait(self.interval)
        finally:
            conn.close()

    # ------------------------------------------------------------------ menu actions
    def open_app(self, *_a) -> None:
        self.launcher(runtime.self_argv())

    def toggle_watching(self, *_a) -> None:
        if self.paused.is_set():
            self.paused.clear()
        else:
            self.paused.set()

    def toggle_startup(self, *_a) -> None:
        startup.set_enabled(self.ctx, not startup.status(self.ctx).enabled)

    def quit(self, *_a) -> None:
        self.stop.set()
        if self.icon is not None:
            self.icon.stop()

    # ------------------------------------------------------------------ run
    def run(self) -> None:  # pragma: no cover - needs a real desktop
        import pystray

        menu = pystray.Menu(
            pystray.MenuItem("Open Linis", self.open_app, default=True),
            pystray.MenuItem("Watching Downloads", self.toggle_watching,
                             checked=lambda _i: not self.paused.is_set()),
            pystray.MenuItem("Start with Windows", self.toggle_startup,
                             checked=lambda _i: startup.status(self.ctx).enabled),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", self.quit),
        )
        self.icon = pystray.Icon("Linis", icon_image(), "Linis · watching Downloads", menu)
        audit.log(self.ctx, "tray_start", sandbox=bool(self.ctx.sandbox))
        threading.Thread(target=self.watch_loop, daemon=True, name="linis-tray-watch").start()
        self.icon.run()
        self.stop.set()


def icon_image():
    """The app icon as a Pillow image (drawn plainly if the .ico is missing)."""
    from PIL import Image, ImageDraw

    p = runtime.resource("gui/assets/linis.ico")
    try:
        with Image.open(p) as im:
            im.size = (64, 64) if hasattr(im, "ico") else im.size
            return im.convert("RGBA").resize((64, 64))
    except Exception:  # noqa: BLE001
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 255))
        ImageDraw.Draw(img).ellipse((14, 14, 50, 50), fill=(52, 211, 153, 255))
        return img


def _launch(argv: list[str]) -> None:  # pragma: no cover - starts a real program
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(argv, creationflags=flags, close_fds=True, cwd=os.path.expanduser("~"))
