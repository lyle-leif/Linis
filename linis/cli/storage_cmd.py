"""``linis storage``: where is the disk space going? (read-only)"""

from __future__ import annotations

import os
import time
from pathlib import Path

import typer
from rich.markup import escape
from rich.panel import Panel
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
from rich.table import Table

from linis.core import storage

from .files_cmd import _need_scan  # noqa: F401  (kept for symmetry with other Look commands)
from .ui import console, human_size

HOURS = 24


def _ago(seconds: float) -> str:
    if seconds < 90:
        return "just now"
    if seconds < 5400:
        return f"{seconds / 60:.0f} min ago"
    if seconds < 86400 * 2:
        return f"{seconds / 3600:.0f} h ago"
    return f"{seconds / 86400:.0f} days ago"


def _measure(ctx) -> storage.StorageReport:
    with Progress(
        SpinnerColumn(style="silver"), TextColumn("[silver]{task.description}"),
        BarColumn(bar_width=None, style="grey30", complete_style="silver"),
        TextColumn("[muted]{task.fields[detail]}"), TimeElapsedColumn(), console=console, transient=True,
    ) as bar:
        task = bar.add_task("Measuring folders", total=1, detail="")

        def progress(done: int, total: int, path: str) -> None:
            short = path if len(path) < 50 else "…" + path[-49:]
            bar.update(task, total=total, completed=done, detail=short)

        report = storage.build_report(ctx, progress=progress)
    storage.save(ctx, report)
    return report


def storage_cmd(
    refresh: bool = typer.Option(False, "--refresh", help="Measure again instead of showing the saved report."),
    top: int = typer.Option(None, "--top", min=1, max=40,
                            help="How many folders to show per section (with --in: items, default 40)."),
    in_: Path = typer.Option(None, "--in", help="Look inside one folder: every folder and file, its size and what is in it."),
    all_: bool = typer.Option(False, "--all", help="With --in: show every item, not just the biggest."),
) -> None:
    """Where is your disk space going? Read-only report with plain-English tips. Nothing is changed."""
    from .main import get_ctx

    ctx = get_ctx()
    top = top if isinstance(top, int) else None
    if in_ is not None:
        if not in_.is_dir():
            console.print(f"[warn]{escape(str(in_))} is not a folder.[/]")
            raise typer.Exit(1)
        _print_contents(ctx, in_, None if all_ is True else (top or 40))
        return
    top = top or 8
    report = None if refresh else storage.load(ctx)
    if report is not None and time.time() - report.created_at > HOURS * 3600:
        report = None
    if report is None:
        console.print("[muted]Measuring every folder (read-only). The first run can take a few minutes…[/]")
        report = _measure(ctx)

    if report.drive_total:
        frac = report.drive_used / report.drive_total
        filled = int(frac * 40)
        console.print(f"Drive  [silver]{'█' * filled}[/][grey30]{'░' * (40 - filled)}[/]  "
                      f"[title]{human_size(report.drive_used)}[/] of {human_size(report.drive_total)} used · "
                      f"{human_size(report.drive_total - report.drive_used)} free")
    console.print(f"[muted]Measured {_ago(time.time() - report.created_at)}"
                  f" in {report.seconds:.0f}s · read-only (sizes only, no file contents were read)[/]\n")

    if report.temp is not None:
        t = report.temp
        old = t.old_bytes
        body = (f"[title]{human_size(t.total)}[/] in {t.files:,} files, and "
                f"[warn]{human_size(old)}[/] of it hasn't changed in over 30 days.\n")
        body += "  ".join(f"[muted]{b}[/] {human_size(t.by_age.get(b, 0))}" for b in storage.AGE_BUCKETS)
        body += ("\n[silver]Clean with Windows' own tool: Settings > System > Storage > Temporary files. "
                 "It skips files in use. Linis never touches AppData.[/]")
        console.print(Panel(body, title="[muted]Temp folder[/]", title_align="left", border_style="grey30"))

    for sec in report.sections:
        _print_section(sec, top)

    console.print("[muted]Sizes are space really used on disk. Look inside any folder with:[/] linis storage --in <folder>")
    console.print("[muted]Linis can safely clean your own files (Downloads, Desktop, Documents…):[/] "
                  "linis scan  →  linis quick")
    if report.errors:
        console.print(f"[muted]{report.errors} item(s) could not be read (permissions or in use) and are not counted.[/]")


def _print_contents(ctx, folder: Path, limit: int | None) -> None:
    """``linis storage --in``: every folder and file inside, with size and a summary."""
    from linis.core import contents, db

    conn = None
    try:
        if ctx.db_path.exists():
            conn = db.open_db(ctx)
    except Exception:
        conn = None
    started = time.time()
    try:
        with console.status("[silver]Looking inside (read-only)…"):
            items = contents.list_with_summaries(folder, ctx=ctx, conn=conn, limit=limit)
    finally:
        if conn is not None:
            conn.close()
    seconds = time.time() - started
    try:
        count = sum(1 for _ in os.scandir(folder))
    except OSError:
        count = len(items)
    shown = f"{len(items)} of {count} items" if len(items) < count else f"{count} items"
    t = Table(title=f"[title]{escape(folder.name or str(folder))}[/] [muted]· {shown} · {escape(str(folder))}[/]",
              title_justify="left", header_style="muted", border_style="grey30", expand=True, box=None,
              pad_edge=False)
    t.add_column("Size", justify="right", no_wrap=True, width=10)
    t.add_column("Name", style="path", overflow="fold", ratio=2)
    t.add_column("What's inside", overflow="fold", ratio=5)
    t.add_column("Can Linis clean it", style="muted", overflow="fold", ratio=3)
    for it in items:
        size = human_size(it.size) + ("+" if it.estimated else "")
        name = escape(it.name) + ("\\" if it.is_dir else "")  # escape() would double a trailing backslash
        what = escape(it.summary) + (f"\n[muted]{escape(it.hint)}[/]" if it.hint else "")
        t.add_row(size, name, what, escape(it.can_clean))
    console.print(t)
    console.print()
    notes = [f"Read-only, took {seconds:.1f}s. Folders: names, sizes and dates only. "
             "Previews only for documents, photos and archives that pass Linis's safety rules."]
    if any(it.estimated for it in items):
        notes.append("Sizes with + are estimates (the folder was too big to measure in time).")
    if limit is not None and len(items) < count:
        notes.append("Show every item with --all.")
    console.print(f"[muted]{' '.join(notes)}[/]")


def _print_section(sec, top: int) -> None:
    t = Table(title=f"[title]{escape(sec.title)}[/] [muted]· {human_size(sec.total)} · {escape(sec.path)}[/]",
              title_justify="left", header_style="muted", border_style="grey30", expand=True, box=None,
              pad_edge=False)
    t.add_column("Size", justify="right", no_wrap=True, width=10)
    t.add_column("Folder", style="path", overflow="fold")
    t.add_column("What to know", style="muted", overflow="fold")
    for e in sec.entries[:top]:
        name = e.path[len(sec.path):].lstrip("\\/") or e.path
        t.add_row(human_size(e.size), escape(name), escape(e.hint or ""))
    console.print(t)
    console.print()
