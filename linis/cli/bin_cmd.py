"""``linis bin`` and ``linis bin empty --linis-only``

Linis never empties the whole Recycle Bin. It can only permanently delete the
items *it* put there (labelled batches such as "CapCut leftovers"), and only
after you type the word ``delete``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

import typer
from rich.markup import escape
from rich.table import Table

from linis.core import cleanup, db

from .ui import console, human_size

bin_app = typer.Typer(
    help="What Linis put in the Recycle Bin, and permanently deleting ONLY those items.",
    invoke_without_command=True,
)


def _ctx():
    from .main import get_ctx

    return get_ctx()


def _when(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def _table(batches: list[dict], title: str) -> Table:
    t = Table(title=title, title_justify="left", header_style="muted", border_style="grey30")
    t.add_column("Batch", style="id", justify="right")
    t.add_column("What", style="title")
    t.add_column("Items", justify="right")
    t.add_column("Size", justify="right")
    t.add_column("When", style="silver")
    for b in batches:
        t.add_row(str(b["id"]), escape(b["label"]), str(b["items"]), human_size(b["bytes"]), _when(b["started_at"]))
    return t


@bin_app.callback()
def bin_list(typer_ctx: typer.Context) -> None:
    """List Linis's labelled batches that are still in the Recycle Bin."""
    if typer_ctx.invoked_subcommand is not None:
        return
    conn = db.open_db(_ctx())
    batches = cleanup.kept_in_bin(conn)
    if not batches:
        console.print("[muted]No uninstall leftovers or other named batches from Linis are in the Recycle Bin.[/]")
        console.print("[muted]Files moved by[/] linis clean [muted]are listed by[/] linis history")
        return
    console.print(_table(batches, "[title]Still in the Recycle Bin (put there by Linis)[/]"))
    console.print("[muted]Restore one:[/] linis undo <batch>   "
                  "[muted]Delete them for good:[/] linis bin empty --linis-only [--batch N]")


@bin_app.command("empty")
def bin_empty(
    linis_only: bool = typer.Option(False, "--linis-only",
                                    help="Required: only Linis's own items are ever deleted."),
    batch: Optional[int] = typer.Option(None, "--batch", help="Only this batch number."),
    label: Optional[str] = typer.Option(None, "--label", help="Only batches whose label contains this text."),
) -> None:
    """Permanently delete ONLY the items Linis put in the Recycle Bin (asks you to type 'delete')."""
    if not linis_only:
        console.print("[warn]Linis never empties the whole Recycle Bin[/] — it may hold things you deleted "
                      "yourself, and those stay.")
        console.print("[muted]To permanently delete only what Linis put there:[/] linis bin empty --linis-only")
        raise typer.Exit(1)
    ctx = _ctx()
    conn = db.open_db(ctx)
    batches = cleanup.kept_in_bin(conn, label)
    if batch is not None:
        batches = [b for b in batches if b["id"] == batch]
    if not batches:
        console.print("[muted]Nothing matching from Linis is in the Recycle Bin.[/]")
        return

    total = sum(b["bytes"] for b in batches)
    n = sum(b["items"] for b in batches)
    console.print(_table(batches, f"[danger]Will be permanently deleted[/] [muted]· {n} item(s) · "
                                  f"{human_size(total)}[/]"))
    for b in batches:
        for path, size in b["paths"]:
            console.print(f"   [path]{escape(path)}[/] [muted]{human_size(size)}[/]")
    console.print("[muted]Everything else in your Recycle Bin is left alone.[/]")
    console.print("[danger]This can't be undone.[/]")
    typed = typer.prompt("Type delete to permanently delete these (anything else keeps them)",
                         default="", show_default=False)
    if typed.strip().lower() != "delete":
        console.print("[ok]Kept in the Recycle Bin.[/] [muted]Nothing was deleted.[/]")
        return

    freed = 0
    failed = 0
    for b in batches:
        res = cleanup.purge_batch(ctx, conn, b["id"])
        freed += res.bytes_freed
        failed += len(res.failed)
        for path in res.missing:
            console.print(f"   [muted]{escape(path)} — already gone from the Recycle Bin[/]")
        for path, why in res.failed:
            console.print(f"   [warn]✗ {escape(path)}[/] [muted]— {escape(why)}[/]")
        console.print(f"[ok]✓ {escape(b['label'])}[/] [muted](batch #{b['id']}):[/] "
                      f"{len(res.purged)} item(s) permanently deleted, {human_size(res.bytes_freed)} freed")
    console.print(f"[title]Freed {human_size(freed)}.[/]")
    if failed:
        raise typer.Exit(1)
