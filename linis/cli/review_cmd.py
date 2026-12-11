"""``linis mark / unmark / keep / quick / review``"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Optional

import typer
from rich.markup import escape
from rich.table import Table

from linis.core import cleanup, db

from .checklist import Item, run_checklist
from .files_cmd import CONF_DOT, CONF_STYLE, _need_scan, _rel
from .ui import console, human_size


def _print_mark_result(res: cleanup.MarkResult, conn) -> None:
    for fid in res.marked:
        name = conn.execute("SELECT name FROM files WHERE id = ?", (fid,)).fetchone()["name"]
        console.print(f"[ok]✓ marked[/] [id]{fid}[/] {escape(name)}")
        for w in res.warnings.get(fid, []):
            console.print(f"    [warn]⚠ {escape(w)}[/]")
    for fid, reasons in res.refused.items():
        console.print(f"[warn]✗ refused[/] [id]{fid}[/] — " + "; ".join(escape(r) for r in reasons))


def mark(ids: List[int] = typer.Argument(..., help="File IDs from linis files")) -> None:
    """Mark files for cleanup (nothing is deleted until linis clean)."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    res = cleanup.mark(ctx, conn, list(ids))
    _print_mark_result(res, conn)
    if res.marked:
        console.print("[muted]Review with[/] linis review")
    if res.refused and not res.marked:
        raise typer.Exit(1)


def unmark(
    ids: Optional[List[int]] = typer.Argument(None),
    all_: bool = typer.Option(False, "--all", help="Unmark everything."),
) -> None:
    """Remove files from the cleanup list."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    n = cleanup.unmark_all(ctx, conn) if all_ else cleanup.unmark(ctx, conn, list(ids or []))
    console.print(f"Unmarked {n} file(s).")


def keep(
    ids: Optional[List[int]] = typer.Argument(None, help="File IDs to keep forever"),
    pattern: Optional[str] = typer.Option(None, "--pattern", help='Glob like "*.psd" or "*\\\\Thesis\\\\*"'),
    list_: bool = typer.Option(False, "--list", help="Show keep rules."),
    remove: Optional[int] = typer.Option(None, "--remove", help="Delete a keep rule by its number."),
) -> None:
    """Never suggest these files again (even if they move)."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    if list_:
        rows = cleanup.list_keeps(conn)
        if not rows:
            console.print("[muted]No keep rules yet.[/]")
        for r in rows:
            console.print(f"[id]{r['id']:>4}[/]  " + escape(r["pattern"] and f"pattern {r['pattern']}" or r["path"]))
        return
    if remove is not None:
        ok = cleanup.remove_keep(ctx, conn, remove)
        console.print("Removed." if ok else f"[warn]No keep rule #{remove}.[/]")
        return
    if pattern:
        n = cleanup.keep_pattern(ctx, conn, pattern)
        console.print(f"[ok]✓[/] Keeping everything matching [title]{escape(pattern)}[/] · {n} suggestion(s) dropped")
    if ids:
        kept = cleanup.keep(ctx, conn, list(ids))
        console.print(f"[ok]✓[/] Keeping {len(kept)} file(s). Linis won't suggest them again.")
    if not ids and not pattern:
        console.print("Give file IDs or --pattern. See linis keep --help")


def _print_list(marks: list[dict], ctx, ai: dict[int, str] | None = None) -> None:
    t = Table(header_style="muted", border_style="grey30", expand=True)
    t.add_column("", no_wrap=True)
    t.add_column("ID", style="id", justify="right")
    t.add_column("Conf", no_wrap=True)
    t.add_column("File", style="path", overflow="fold", ratio=3)
    t.add_column("Size", justify="right")
    t.add_column("Why", style="muted", overflow="fold", ratio=4)
    for m in marks:
        conf = m["confidence"]
        t.add_row("[danger]\\[x][/]" if m["checked"] else "[ ]", str(m["file_id"]),
                  f"[{CONF_STYLE[conf]}]{CONF_DOT[conf]}[/]" if conf else "[muted]manual[/]",
                  escape(_rel(m["path"], ctx)), human_size(m["size"]),
                  escape(m["summary"] or (m["reasons"][0] if m["reasons"] else "marked by you"))
                  + ("\n[silver]" + escape(ai[m["file_id"]]) + "[/]" if ai and m["file_id"] in ai else ""))
    console.print(t)


def _summary_line(conn) -> None:
    marks = cleanup.list_marks(conn)
    ticked = [m for m in marks if m["checked"]]
    total = sum(m["size"] for m in ticked)
    console.print(f"[title]{len(ticked)} file(s) ticked · {human_size(total)}[/]"
                  + (f" [muted]({len(marks) - len(ticked)} unticked)[/]" if len(marks) > len(ticked) else ""))
    if ticked:
        console.print("[muted]Nothing is deleted yet. Next:[/] linis clean [muted](or[/] linis clean --dry-run[muted])[/]")


def review(
    list_: bool = typer.Option(False, "--list", help="Print the list instead of the interactive checklist."),
    check: Optional[List[int]] = typer.Option(None, "--check", help="Tick these IDs."),
    uncheck: Optional[List[int]] = typer.Option(None, "--uncheck", help="Untick these IDs."),
    ai: bool = typer.Option(False, "--ai", help="Add a local AI summary per file (Ollama; advice only)."),
) -> None:
    """Checklist of everything marked. Untick what you want to keep."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    marks = cleanup.list_marks(conn)
    if not marks:
        console.print("Nothing is marked. Try [title]linis quick[/] or [title]linis mark <id>[/].")
        return
    if check or uncheck:
        for fid in check or []:
            cleanup.set_checked(ctx, conn, fid, True)
        for fid in uncheck or []:
            cleanup.set_checked(ctx, conn, fid, False)
        _summary_line(conn)
        return
    notes: dict[int, str] = {}
    if ai:
        from .ai_cmd import ai_notes

        notes = ai_notes(ctx, conn, [m["file_id"] for m in marks])
    if list_ or not sys.stdin.isatty() or not sys.stdout.isatty():
        _print_list(marks, ctx, notes)
        _summary_line(conn)
        return

    items = []
    for m in marks:
        note = m["summary"] or (m["reasons"][0] if m["reasons"] else "marked by you")
        if m["onedrive"]:
            note += " · OneDrive"
        if m["file_id"] in notes:
            note += " · " + notes[m["file_id"]]
        items.append(Item(m["file_id"], _rel(m["path"], ctx), m["size"], bool(m["checked"]), note))
    state = run_checklist(items, "Review — untick anything you want to keep")
    if state is None:
        console.print("[muted]Cancelled — nothing changed.[/]")
        return
    for fid, checked in state.changes().items():
        cleanup.set_checked(ctx, conn, fid, checked)
    _summary_line(conn)


def quick(no_review: bool = typer.Option(False, "--no-review", help="Only mark; don't open the checklist.")) -> None:
    """Quick Clean: pre-tick high-confidence junk, then review. Never deletes by itself."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    if _need_scan(conn):
        raise typer.Exit(1)
    res = cleanup.quick(ctx, conn)
    console.print(f"[title]Quick Clean[/] pre-ticked [title]{len(res.ticked)}[/] high-confidence file(s) "
                  f"and listed [silver]{len(res.listed)}[/] medium one(s) unticked.")
    if res.skipped_personal:
        console.print(f"[muted]{res.skipped_personal} personal file(s) (photos, documents, videos) are never "
                      "pre-selected — see linis files --type image / document.[/]")
    if not res.ticked and not res.listed and not cleanup.list_marks(conn):
        console.print("[ok]Nothing to clean right now. ✨[/]")
        return
    if no_review:
        _summary_line(conn)
        return
    review(list_=False, check=None, uncheck=None, ai=False)
