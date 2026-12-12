"""``linis startup on|off|status`` and ``linis doctor``.

Start with Windows opens the tray icon, which watches Downloads and only notifies
(PRD S18). Off by default. ``doctor`` checks the optional AI parts and prints the
exact command for anything missing; it downloads nothing.
"""

from __future__ import annotations

import typer
from rich.markup import escape
from rich.table import Table

from linis.core import db, setup_check, startup

from .ui import console

startup_app = typer.Typer(help="Start Linis with Windows (a tray icon that watches Downloads; it only tells you).",
                          no_args_is_help=False, invoke_without_command=True)


def _show(s: startup.Status) -> None:
    if s.enabled:
        console.print("[ok]Linis starts with Windows[/] — a tray icon watches Downloads and only tells you what can go.")
        if not s.current:
            console.print(f"[warn]The entry points at another copy of Linis:[/] {escape(s.command or '')}\n"
                          "[muted]Run `linis startup on` to point it at this one.[/]")
    else:
        console.print("Linis does [b]not[/] start with Windows. [muted]Turn it on with `linis startup on`.[/]")
    if s.note:
        console.print(f"[muted]{escape(s.note)}[/]")


@startup_app.callback()
def startup_main(ctx: typer.Context) -> None:
    if ctx.invoked_subcommand is None:
        from .main import get_ctx

        _show(startup.status(get_ctx()))


@startup_app.command("status")
def startup_status() -> None:
    """Show whether Linis starts with Windows."""
    from .main import get_ctx

    _show(startup.status(get_ctx()))


@startup_app.command("on")
def startup_on() -> None:
    """Start the tray with Windows. It watches Downloads and never deletes or ticks anything."""
    from .main import get_ctx

    _show(startup.enable(get_ctx()))


@startup_app.command("off")
def startup_off() -> None:
    """Stop starting with Windows (removes only Linis's own startup entry)."""
    from .main import get_ctx

    _show(startup.disable(get_ctx()))


def doctor() -> None:
    """Check the optional parts (local AI, screenshot model, text recognition). Downloads nothing."""
    from .main import get_ctx

    conn = db.open_db(get_ctx())
    try:
        r = setup_check.check(conn)
    finally:
        conn.close()
    t = Table(show_header=True, header_style="muted", box=None, pad_edge=False)
    t.add_column("")
    t.add_column("Part")
    t.add_column("State")
    t.add_column("To fix")
    for i in r["items"]:
        t.add_row("[ok]✓[/]" if i["ok"] else "[warn]•[/]", escape(i["name"]), escape(i["detail"]),
                  "" if i["ok"] else escape(i["fix"]))
    console.print(t)
    console.print("[ok]Everything is ready.[/]" if r["ok"] else
                  "[muted]Cleaning works without these; they power the assistant and the Screenshot Analyzer.[/]")
