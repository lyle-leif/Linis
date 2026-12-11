"""``linis watch`` — watch Downloads while this terminal window is open."""

from __future__ import annotations

import queue
import sys
import threading
import time

import typer
from rich.markup import escape

from linis.core import db
from linis.core.watcher import Event, Watcher, WatchError

from .files_cmd import CONF_DOT, CONF_STYLE, _rel
from .ui import console, human_size

HINT = "[muted]   → see everything: linis review · remove what you marked: linis clean[/]"


def _line(e: Event, ctx) -> None:
    stamp = time.strftime("%H:%M:%S", time.localtime(e.at))
    dot = CONF_DOT.get(e.confidence or "", "   ")
    style = CONF_STYLE.get(e.confidence or "", "muted")
    marked = "  [ok](marked)[/]" if e.marked else ""
    console.print(
        f"[muted]{stamp}[/]  [{style}]{dot}[/]  [path]{escape(_rel(e.path, ctx))}[/] "
        f"[muted]{human_size(e.size)}[/]  [{style}]{escape(e.message)}[/]{marked}"
    )


def _show(events: list[Event], ctx, *, verbose: bool, bell: bool) -> None:
    shown = [e for e in events if verbose or not e.quiet]
    for e in shown:
        _line(e, ctx)
    if any(e.can_go for e in shown):
        console.print(HINT)
        if bell and any(e.confidence == "high" for e in shown):
            console.bell()


def _summary(w: Watcher | None, *, stopped: bool) -> None:
    head = "Stopped." if stopped else "Done."
    if w is None:
        console.print(f"[title]{head}[/] [muted]Nothing was deleted.[/]")
        return
    s = w.stats
    can = len(s.can_go)
    marked = f" · {s.marked} marked for linis clean" if s.marked else ""
    console.print(
        f"[title]{head}[/] {s.events} event(s) · {can} file(s) can go ({human_size(s.can_go_bytes)}){marked}. "
        "[muted]Nothing was deleted.[/]"
    )
    if can:
        console.print("[muted]Next:[/] linis review [muted]·[/] linis clean")


def _q_pressed() -> bool:
    if not sys.stdin or not sys.stdin.isatty():
        return False
    try:
        import msvcrt
    except ImportError:
        return False
    hit = False
    while msvcrt.kbhit():
        if msvcrt.getwch() in ("q", "Q"):
            hit = True
    return hit


def watch(
    interval: float = typer.Option(5.0, "--interval", "-i", min=0.5, help="Seconds between looks at Downloads."),
    mark: bool = typer.Option(False, "--mark", help="Also mark high-confidence finds (linis clean still asks)."),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Also show new files that need nothing."),
    once: bool = typer.Option(False, "--once", help="Check Downloads once and exit."),
) -> None:
    """Watch Downloads while this window is open and say which new files can go.

    Read-only: nothing is deleted (and nothing is marked unless --mark). Runs only
    while the window is open — no background service, nothing added to startup.
    Stop with Ctrl+C or q.
    """
    from .main import get_ctx

    ctx = get_ctx()

    if once:
        console.print("[title]Checking Downloads once[/] [muted]— nothing is deleted.[/]")
        conn = db.open_db(ctx)
        try:
            w = Watcher(ctx, conn, interval=interval, mark=mark)
            events = w.poll(report_existing=True)
        except WatchError as e:
            conn.close()
            console.print(f"[warn]{escape(str(e))}[/]")
            raise typer.Exit(2)
        if not events:
            console.print("[muted]Nothing in Downloads can go right now.[/]")
        _show(events, ctx, verbose=verbose, bell=False)
        _summary(w, stopped=False)
        conn.close()
        return

    console.print(
        "[title]Watching Downloads[/] — only while this window is open. "
        "[muted]Ctrl+C or q to stop. Nothing is deleted.[/]"
    )

    # The watcher runs in a daemon thread with its own database connection, so
    # Ctrl+C / q returns at once even in the middle of a scan.
    inbox: queue.Queue = queue.Queue()
    stop = threading.Event()
    holder: dict[str, Watcher] = {}

    def work() -> None:
        try:
            conn = db.open_db(ctx)
            w = Watcher(ctx, conn, interval=interval, mark=mark)
            holder["w"] = w

            def on_events(events: list[Event]) -> None:
                if w.stats.polls == 1:
                    inbox.put(("baseline", w.baseline))
                if events:
                    inbox.put(("events", events))

            w.run(stop, on_events=on_events)
        except WatchError as e:
            inbox.put(("error", str(e)))
        except Exception as e:  # noqa: BLE001 — report, never crash the terminal
            inbox.put(("error", f"Watcher stopped: {e}"))

    threading.Thread(target=work, daemon=True, name="linis-watch").start()

    stopped = True
    try:
        while True:
            if _q_pressed():
                break
            try:
                kind, payload = inbox.get(timeout=0.2)
            except queue.Empty:
                continue
            if kind == "error":
                console.print(f"[warn]{escape(payload)}[/]")
                stopped = False
                break
            if kind == "baseline":
                can = [s for s in payload if s.confidence in ("high", "medium")]
                if can:
                    console.print(
                        f"[muted]Already in Downloads: {len(can)} file(s) that can go "
                        f"({human_size(sum(s.size for s in can))}) — see[/] linis review"
                    )
                console.print("[muted]Waiting for new downloads…[/]")
            elif kind == "events":
                _show(payload, ctx, verbose=verbose, bell=True)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
    _summary(holder.get("w"), stopped=stopped)
    if not stopped:
        raise typer.Exit(2)
