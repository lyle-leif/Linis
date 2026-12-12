"""``linis screens`` — read your screenshots (text + a local AI caption) and suggest only the safe ones.

    linis screens                 analyze new screenshots, then show the summary
    linis screens show <name>     one screenshot: caption, tags, why it's kept or suggested (--text: its text)
    linis screens find <words>    find screenshots by their text, caption or tags
    linis screens forget          erase everything the analyzer stored (asks for the typed word forget)

Read-only on your files. Screenshots are personal: nothing is ever ticked for you.
"""

from __future__ import annotations

import re
import signal
import sqlite3
import threading
import time
from pathlib import Path
from typing import List

import typer
from rich.markup import escape
from rich.panel import Panel
from rich.progress import BarColumn, MofNCompleteColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
from rich.table import Table
from rich.text import Text

from linis.core import actions, db, screens

from .ui import console, human_size

screens_app = typer.Typer(help="Read your screenshots (on this laptop) and suggest only the safe ones to clean.",
                          no_args_is_help=False, invoke_without_command=True, rich_markup_mode="rich")

PULL_HINT = "ollama pull qwen2.5vl:3b"


def _date(ts: float | None) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts)) if ts else "—"


def _folder(path: str, ctx) -> str:
    p = Path(path).parent
    try:
        return "~\\" + str(p.relative_to(ctx.home))
    except ValueError:
        return str(p)


def _need_scan(conn: sqlite3.Connection) -> bool:
    if conn.execute("SELECT 1 FROM scans WHERE status = 'done' LIMIT 1").fetchone():
        return False
    console.print("[warn]No scan yet.[/] Run [title]linis scan[/] first, then [title]linis screens[/].")
    return True


class _CtrlC:
    """Ctrl+C asks the analyzer to stop after the current screenshot (what's done is kept)."""

    def __init__(self) -> None:
        self.hit = False
        self._old = None

    def __enter__(self) -> "_CtrlC":
        if threading.current_thread() is threading.main_thread():
            try:
                self._old = signal.signal(signal.SIGINT, self._handler)
            except (ValueError, OSError):
                self._old = None
        return self

    def _handler(self, *_a) -> None:
        self.hit = True

    def __exit__(self, *exc) -> None:
        if self._old is not None:
            signal.signal(signal.SIGINT, self._old)


def analyze_flow(ctx, conn: sqlite3.Connection, *, vision: bool = True, limit: int | None = None,
                 redo: bool = False) -> screens.AnalyzeResult | None:
    """Analyze (with a progress bar; Ctrl+C stops cleanly), then print the summary. Shared with the chat."""
    if _need_scan(conn):
        return None
    with _CtrlC() as stop, Progress(
        SpinnerColumn(style="silver"),
        TextColumn("[silver]{task.description}"),
        BarColumn(bar_width=None, style="grey30", complete_style="silver", pulse_style="silver"),
        MofNCompleteColumn(),
        TextColumn("[muted]{task.fields[detail]}"),
        TimeElapsedColumn(),
        console=console,
        transient=True,
    ) as bar:
        task = bar.add_task("Reading screenshots", total=None, detail="")

        def progress(i: int, n: int, path: str) -> None:
            name = Path(path).name
            name = name if len(name) <= 48 else name[:47] + "…"
            bar.update(task, total=n, completed=i - 1, description=f"Reading screenshots · {i}/{n}", detail=name)

        try:
            res = screens.analyze(ctx, conn, vision=vision, limit=limit, redo=redo, progress=progress,
                                  cancel=lambda: stop.hit)
        except KeyboardInterrupt:      # Ctrl+C landed outside the handler: keep what's done
            from linis.core import evidence

            evidence.refresh(ctx, conn)
            res = screens.AnalyzeResult(cancelled=True, message="Stopped early; what was done is kept. "
                                                                 "Run it again to continue.")
    if res.cancelled:
        console.print("[warn]Stopped.[/] [muted]Everything analyzed so far is kept.[/]")
    summary(ctx, conn, res, vision=vision)
    return res


def _short_why(why: str) -> str:
    """Why a picture couldn't be read, without the full path in it (cutting that mid-way read badly)."""
    return re.sub(r" *'[^']*[\\/][^']*'", "", why)[:80]


def summary(ctx, conn: sqlite3.Connection, res: screens.AnalyzeResult | None = None, *, vision: bool = True) -> None:
    rows = screens.listing(conn)
    sugs = actions.screen_suggestions(conn)
    sug_ids = {s["file_id"] for s in sugs}
    by_tag: dict[str, list[int]] = {}
    for s in rows:
        for t in s.tags:
            c = by_tag.setdefault(t, [0, 0])
            c[0] += 1
            c[1] += s.file_id in sug_ids
    total = len(screens.candidates(ctx, conn))
    kept = sum(1 for s in rows if s.kept_reason)

    t = Table(title="[title]Screenshots by tag[/]", title_justify="left", header_style="muted",
              border_style="grey30", box=None, pad_edge=False)
    t.add_column("Tag", style="path")
    t.add_column("Screenshots", justify="right")
    t.add_column("Suggested", justify="right")
    for tag, (n, s) in sorted(by_tag.items(), key=lambda x: (-x[1][0], x[0])):
        t.add_row(tag, str(n), str(s) if s else "[muted]0[/]")
    if not by_tag:
        t.add_row("—", "0", "0")
    console.print(t)

    console.print(f"[title]{total}[/] screenshot(s) · {len(rows)} analyzed · "
                  f"{max(0, total - len(rows))} not yet · {kept} kept (important or personal)")
    size = human_size(sum(s["size"] for s in sugs))
    if sugs:
        console.print(f"[title]{len(sugs)} suggested[/] ({size}) — review them with [title]linis review[/] / "
                      "[title]linis browse[/] / the desktop app. [muted]Nothing is ticked for you.[/]")
    else:
        console.print(f"[title]0 suggested[/] ({size}). [muted]Linis only suggests blank, near-duplicate and old "
                      "meme/game/social screenshots.[/]")
    model = res.vision_model if res is not None else None
    if res is not None:
        console.print(f"[muted]Vision model:[/] {escape(model) if model else 'none (text only)'}")
        if res.message:
            console.print(f"[muted]{escape(res.message)}[/]")
        if vision and not model:
            console.print(f"[warn]No local vision model, so there are no captions.[/] Install the free one with "
                          f"[title]{PULL_HINT}[/] (about 3 GB, runs on this laptop), then run [title]linis screens "
                          "--redo[/].")
        for path, why in res.failed[:5]:
            console.print(f"  [muted]couldn't read[/] {escape(Path(path).name)} [muted]({escape(_short_why(why))})[/]")
    console.print("[muted]Nothing was changed. Details:[/] linis screens show <name>  [muted]Find:[/] "
                  "linis screens find <words>")


@screens_app.callback()
def screens_main(
    ctx_: typer.Context,
    text_only: bool = typer.Option(False, "--text-only", help="Only read the text; skip the AI picture caption."),
    limit: int = typer.Option(None, "--limit", min=1, help="Analyze at most N screenshots this time."),
    redo: bool = typer.Option(False, "--redo", help="Analyze every screenshot again, even unchanged ones."),
) -> None:
    """Read new screenshots and suggest only the safe ones (blank, near-duplicates, old memes). Read-only."""
    if ctx_.invoked_subcommand is not None:
        return
    from .main import get_ctx

    ctx = get_ctx()
    analyze_flow(ctx, db.open_db(ctx), vision=not text_only, limit=limit, redo=redo)


@screens_app.command("show")
def show(name: str = typer.Argument(..., help="Screenshot file name (part of it is enough)."),
         text: bool = typer.Option(False, "--text", help="Also show the text read from it (may be private).")
         ) -> None:
    """One screenshot: caption, tags, and why it's kept or suggested."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    info = screens.get(conn, name)
    if info is None:
        q = name.strip().lower()
        many = [s.name for s in screens.listing(conn) if q and q in s.name.lower()]
        if len(many) > 1:
            console.print(f"[warn]{len(many)} screenshots match {escape(name)!r}:[/] "
                          + ", ".join(escape(n) for n in many[:8]) + "  — be more specific.")
        else:
            console.print(f"[warn]No analyzed screenshot matches {escape(name)!r}.[/] "
                          "Run [title]linis screens[/] first, or try [title]linis screens find <words>[/].")
        raise typer.Exit(1)
    console.print(Text(info.name, style="title"))
    console.print("  Folder   ", Text(_folder(info.path, ctx), style="path"))
    console.print(f"  Size     {human_size(info.size)}  ·  {info.width}×{info.height}")
    console.print(f"  Date     {_date(info.mtime)}")
    console.print("  Caption  ", Text(info.caption or "—"))
    console.print("  Tags     ", Text(", ".join(info.tags) or "—"))
    sug = next((s for s in actions.screen_suggestions(conn) if s["file_id"] == info.file_id), None)
    if info.kept_reason:
        console.print("  [ok]Kept:[/] ", Text(info.kept_reason + " — Linis never suggests it."))
    elif sug:
        console.print(f"  [warn]Suggested ({sug['confidence']}):[/] ", Text(sug["why"]))
        console.print("  [muted]Tick it yourself in[/] linis browse [muted]or the app if you agree; it goes to "
                      "the Recycle Bin and undo works.[/]")
    else:
        console.print("  [muted]Not suggested.[/]")
    if text:
        body = screens.ocr_text(conn, info.file_id)
        console.print(Panel(Text(body or "(no text found)"), title="Text read from it (stays on this laptop)",
                            title_align="left", border_style="grey30"))
    else:
        console.print("  [muted]Its text: add --text[/]")


@screens_app.command("find")
def find(words: List[str] = typer.Argument(..., help="Words to look for, e.g. gcash or error 404.")) -> None:
    """Find screenshots by their text, caption or tags."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    query = " ".join(words)
    hits = screens.search(conn, query)
    if not hits:
        n = len(screens.listing(conn))
        console.print(f"[warn]No screenshot matches {escape(query)!r}.[/] "
                      + ("[muted]Nothing is analyzed yet: run[/] linis screens" if not n
                         else f"[muted]({n} analyzed; new ones need[/] linis screens[muted])[/]"))
        raise typer.Exit(1)
    t = Table(title=f"[title]Screenshots matching {escape(query)!r}[/] [muted]· {len(hits)}[/]", title_justify="left",
              header_style="muted", border_style="grey30", box=None, expand=True, pad_edge=False)
    t.add_column("Name", style="path", overflow="fold")
    t.add_column("Date", no_wrap=True)
    t.add_column("Tags", overflow="fold")
    t.add_column("Caption", style="silver", overflow="fold")
    for s in hits:
        t.add_row(Text(s.name), _date(s.mtime), Text(", ".join(s.tags)), Text(s.caption or "—"))
    console.print(t)
    console.print("[muted]Details:[/] linis screens show <name>  [muted](add --text to see what it says)[/]")


@screens_app.command("forget")
def forget() -> None:
    """Erase everything the analyzer stored (text, captions, tags, thumbnails). Your files stay."""
    from linis.core import evidence

    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    n = len(screens.listing(conn))
    console.print(f"This erases what Linis read from {n} screenshot(s): their text, captions, tags and thumbnails. "
                  "[muted]Your screenshots themselves are not touched.[/]")
    try:
        typed = console.input("[danger]Type forget to erase it:[/] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        typed = ""
    if typed != "forget":
        console.print("[muted]Cancelled. Nothing was erased.[/]")
        raise typer.Exit(1)
    rows = screens.forget(ctx, conn)
    evidence.refresh(ctx, conn)          # its screenshot suggestions go too
    console.print(f"[ok]Erased[/] the analysis of {rows} screenshot(s). Your files were not touched.")
