"""``linis clean``, ``linis undo``, ``linis history``, ``linis move``"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

import typer
from rich.markup import escape
from rich.table import Table

from linis.core import cleanup, db, safety

from .files_cmd import _rel
from .ui import console, human_size


def clean(dry_run: bool = typer.Option(False, "--dry-run", help="Show what would happen; change nothing.")) -> None:
    """Move every ticked file to the Recycle Bin (after you confirm). Undo with linis undo."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    with console.status("[silver]Re-checking every file…"):
        plan = cleanup.plan_clean(ctx, conn)

    if not plan.items and not plan.dropped:
        console.print("Nothing is ticked. Try [title]linis quick[/] or [title]linis review[/].")
        return

    if plan.items:
        t = Table(title=f"[title]Will move to the Recycle Bin[/] [muted]· {len(plan.items)} files · "
                        f"{human_size(plan.total)}[/]",
                  title_justify="left", header_style="muted", border_style="grey30", expand=True)
        t.add_column("File", style="path", overflow="fold")
        t.add_column("Size", justify="right", no_wrap=True)
        for it in sorted(plan.items, key=lambda i: -i.size):
            t.add_row(escape(_rel(it.path, ctx)) + (" [muted](OneDrive)[/]" if it.onedrive else ""), human_size(it.size))
        console.print(t)
    if plan.dropped:
        console.print(f"[warn]{len(plan.dropped)} file(s) taken out of the batch after re-checking:[/]")
        for it in plan.dropped:
            console.print(f"   [path]{escape(_rel(it.path, ctx))}[/] [muted]— {escape(it.reason or '')}[/]")

    if plan.onedrive_count:
        console.print(f"[warn]⚠ {plan.onedrive_count} file(s) are synced to OneDrive: deleting them also removes "
                      "the cloud copy (OneDrive keeps its own recycle bin for 30 days).[/]")
    if plan.storage_sense and plan.storage_sense.empties_bin:
        console.print(f"[warn]⚠ Storage Sense empties the Recycle Bin after {plan.storage_sense.recycle_days} "
                      "days — Undo only works until then.[/]")
    if plan.capacity:
        console.print(f"[muted]Recycle Bin: {human_size(plan.capacity.free_bytes)} free of "
                      f"{human_size(plan.capacity.max_bytes)}.[/]")

    if not plan.items:
        console.print("[muted]Nothing left to clean.[/]")
        raise typer.Exit(1)
    if dry_run:
        console.print("[title]Dry run[/] — nothing was changed.")
        return

    n = len(plan.items)
    if plan.big_batch:
        console.print(f"[danger]This is a big batch ({n} files, {human_size(plan.total)}).[/]")
        typed = typer.prompt(f"Type the number of files ({n}) to confirm", default="", show_default=False)
        if typed.strip() != str(n):
            console.print("[muted]Cancelled — nothing changed.[/]")
            raise typer.Exit(1)
    elif not typer.confirm(
        typer.style(f"Move {n} file(s) ({human_size(plan.total)}) to the Recycle Bin?", fg="red", bold=True),
        default=False,
    ):
        console.print("[muted]Cancelled — nothing changed.[/]")
        raise typer.Exit(1)

    with console.status("[silver]Moving to the Recycle Bin…") as st:
        res = cleanup.execute_clean(ctx, conn, plan,
                                    progress=lambda i, it: st.update(f"[silver]Recycled {i}/{n} · {escape(Path(it.path).name)}"))

    console.print(f"[title]✓ Moved {len(res.recycled)} file(s) ({human_size(res.total)}) to the Recycle Bin.[/] "
                  f"[muted]Batch #{res.batch_id}[/]")
    for it in res.skipped:
        console.print(f"   [warn]skipped[/] [path]{escape(_rel(it.path, ctx))}[/] [muted]— {escape(it.reason or '')}[/]")
    if res.error:
        console.print(f"[danger]Stopped: {escape(res.error)}[/]")
        console.print("[muted]Files already moved are still in the Recycle Bin and can be restored.[/]")
    console.print("[muted]Changed your mind?[/] linis undo")
    if res.error:
        raise typer.Exit(1)


def undo(batch: Optional[int] = typer.Argument(None, help="Batch number (default: the last one).")) -> None:
    """Restore the last clean (or a given batch) from the Recycle Bin."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    res = cleanup.undo(ctx, conn, batch)
    if res.batch_id is None:
        console.print("Nothing to undo.")
        return
    row = conn.execute("SELECT label FROM batches WHERE id = ?", (res.batch_id,)).fetchone()
    if row is not None and row["label"]:
        console.print(f"[muted]Restoring batch #{res.batch_id}: {escape(row['label'])}[/]")
    for orig, dest in res.restored:
        note = "" if orig == dest else f" [muted]→ {escape(_rel(dest, ctx))} (name was taken)[/]"
        console.print(f"[ok]↺ restored[/] [path]{escape(_rel(orig, ctx))}[/]{note}")
    for orig, why in res.failed:
        console.print(f"[warn]✗ could not restore[/] [path]{escape(_rel(orig, ctx))}[/] [muted]— {escape(why)}[/]")
    console.print(f"[title]Batch #{res.batch_id}: {len(res.restored)} restored[/]"
                  + (f", [warn]{len(res.failed)} failed[/]" if res.failed else ""))
    if res.restored:
        console.print("[muted]Run[/] linis scan [muted]to see them in Linis again.[/]")
    if res.failed and not res.restored:
        raise typer.Exit(1)


def history() -> None:
    """Past cleanups and whether they can still be undone."""
    from .main import get_ctx

    from linis.core import autoclean

    ctx = get_ctx()
    conn = db.open_db(ctx)
    autoclean.close_interrupted(ctx, conn)
    rows = cleanup.history(conn)
    if not rows:
        console.print("[muted]No cleanups yet.[/]")
        return
    t = Table(header_style="muted", border_style="grey30")
    t.add_column("Batch", style="id", justify="right")
    t.add_column("When", style="silver")
    t.add_column("Files", justify="right")
    t.add_column("Size", justify="right")
    t.add_column("Status")
    t.add_column("Undo", style="muted")
    for b in rows:
        when = datetime.fromtimestamp(b["started_at"]).strftime("%Y-%m-%d %H:%M")
        if b["status"] == "undone":
            undo_txt = "restored"
        elif b["status"] in ("purged", "partly_purged") and not b["in_bin"]:
            undo_txt = "not possible (emptied from the bin by Linis)"
        elif b["in_bin"]:
            undo_txt = f"linis undo {b['id']}" + ("" if b["in_bin"] == b["recycled"] else f" ({b['in_bin']}/{b['recycled']} still in bin)")
        else:
            undo_txt = "not possible (bin emptied)" if b["recycled"] else "—"
        status = b["status"]
        if b.get("deleted_permanently"):
            status += f" [warn]({b['deleted_permanently']} deleted permanently)[/]"
        if b.get("label"):
            status += f" [muted]· {escape(b['label'])}[/]"
        t.add_row(str(b["id"]), when, str(b["file_count"]), human_size(b["total_bytes"]), status, undo_txt)
    console.print(t)


def move(
    file_id: int = typer.Argument(..., help="File ID from linis files"),
    dest: Path = typer.Argument(..., help="Destination folder"),
) -> None:
    """Move a file somewhere else (e.g. an installer you want to keep into a folder)."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    try:
        target = cleanup.move(ctx, conn, file_id, dest)
    except safety.ProtectedPathError as e:
        console.print(f"[warn]✗ refused[/] — " + "; ".join(escape(r) for r in e.reasons))
        raise typer.Exit(1)
    except (ValueError, FileExistsError) as e:
        console.print(f"[warn]✗ {escape(str(e))}[/]")
        raise typer.Exit(1)
    console.print(f"[ok]✓ moved to[/] [path]{escape(str(target))}[/]")
