"""``linis scan``"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

import typer
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn

from linis.core import db, scanner

from .ui import console


def scan(
    paths: Optional[List[Path]] = typer.Argument(None, help="Only scan these folders (must be inside a scan folder)."),
) -> None:
    """Read-only scan of your folders. Nothing is changed, moved or deleted."""
    from .main import get_ctx, after_scan_hooks

    ctx = get_ctx()
    conn = db.open_db(ctx)

    with Progress(
        SpinnerColumn(style="silver"),
        TextColumn("[silver]{task.description}"),
        BarColumn(bar_width=None, style="grey30", complete_style="silver", pulse_style="silver"),
        TextColumn("[muted]{task.fields[detail]}", justify="left"),
        TimeElapsedColumn(),
        console=console,
        transient=True,
    ) as bar:
        task = bar.add_task("Scanning", total=None, detail="")

        def progress(phase: str, count: int, detail: str) -> None:
            label = "Listing files" if phase == "walk" else "Checking duplicates"
            short = detail if len(detail) < 60 else "…" + detail[-59:]
            bar.update(task, description=f"{label} · {count:,}", detail=short)

        try:
            result = scanner.scan(ctx, conn, roots=list(paths) if paths else None, progress=progress)
        except ValueError as e:
            console.print(f"[warn]{e}[/]")
            console.print("[muted]Add it first with:[/] linis config folders add <folder>")
            raise typer.Exit(2)
        for hook in after_scan_hooks:
            bar.update(task, description=hook.__doc__ or "Analysing", detail="")
            hook(ctx, conn, result)

    console.print(
        f"[title]Scan complete[/] [muted]in {result.seconds:.1f}s[/]  "
        f"{result.files_seen:,} files · "
        f"[ok]{result.files_new:,} new[/] · {result.files_changed:,} changed · "
        f"{result.files_removed:,} gone · [muted]{result.files_read:,} read for duplicate checks[/]"
    )
    if result.repos_skipped:
        console.print(f"[muted]{len(result.repos_skipped)} protected project folder(s) skipped — see[/] linis projects")
    if result.errors:
        console.print(f"[warn]{len(result.errors)} item(s) could not be read[/] [muted](permissions or locked files)[/]")
    console.print("[muted]Nothing was changed. Next:[/] linis status")
