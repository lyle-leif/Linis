"""``linis apps`` — which installed apps use your space, and a safe way to remove one.

    linis apps                 list apps by size (install + data/cache folders)
    linis apps show <name>     details: where it lives, its cache folders, advice
    linis apps uninstall <name>  start the app's OWN uninstaller after your y
    linis apps uninstall <name> --force   when its uninstaller can't start, fails, or leaves it installed:
                               move its files, shortcuts and uninstall entry to the Recycle Bin after your y
"""

from __future__ import annotations

import time

import typer
from rich.markup import escape
from rich.table import Table
from rich.text import Text

from linis.core import apps

from .ui import console, human_size

apps_app = typer.Typer(help="Installed apps by size; uninstall with the app's own uninstaller (after your y).",
                       no_args_is_help=False, invoke_without_command=True, rich_markup_mode="rich")

HOURS = 24


def _ago(ts: float | None) -> str:
    if not ts:
        return "—"
    d = (time.time() - ts) / 86400
    if d < 1:
        return "today"
    if d < 60:
        return f"{int(d)} days ago"
    if d < 730:
        return f"{int(d / 30)} months ago"
    return f"{int(d / 365)} years ago"


def _report(refresh: bool) -> apps.AppsReport:
    from .main import get_ctx

    ctx = get_ctx()
    rep = None if refresh else apps.load(ctx)
    if rep is not None and time.time() - rep.created_at > HOURS * 3600:
        rep = None
    if rep is None:
        with console.status("[silver]Measuring installed apps and their cache folders (read-only)…"):
            rep = apps.build_report(ctx)
        apps.save(ctx, rep)
    return rep


def _pick(rep: apps.AppsReport, name: str) -> apps.App:
    found = apps.find(rep, name)
    if not found:
        console.print(f"[warn]No installed app matches {escape(name)!r}.[/] See the list with  linis apps")
        raise typer.Exit(1)
    if len(found) > 1:
        console.print(f"[warn]{len(found)} apps match {escape(name)!r}:[/] " +
                      ", ".join(escape(a.name) for a in found[:8]) + "  — be more specific.")
        raise typer.Exit(1)
    return found[0]


@apps_app.callback()
def apps_list(
    ctx_: typer.Context,
    refresh: bool = typer.Option(False, "--refresh", help="Measure again instead of using today's saved list."),
    top: int = typer.Option(25, "--top", min=1, max=500, help="How many apps to show."),
    all_: bool = typer.Option(False, "--all", help="Show every app, including protected and system ones."),
) -> None:
    """Installed apps by the space they use (program + cache/data folders). Read-only."""
    if ctx_.invoked_subcommand is not None:
        return
    rep = _report(refresh)
    shown = [a for a in rep.apps if all_ or not (a.protected and "Windows" in a.protected)]
    t = Table(title=f"[title]Installed apps[/] [muted]· {len(rep.apps)} apps · "
                    f"{human_size(sum(a.total for a in rep.apps))} in total · measured {_ago(rep.created_at)}[/]",
              title_justify="left", header_style="muted", border_style="grey30", box=None, expand=True, pad_edge=False)
    t.add_column("Total", justify="right", no_wrap=True, width=10)
    t.add_column("App", style="path", overflow="fold")
    t.add_column("Program", justify="right", no_wrap=True)
    t.add_column("Cache/data", justify="right", no_wrap=True)
    t.add_column("Last active", no_wrap=True)
    t.add_column("Notes", style="muted", overflow="fold")
    for a in shown[:top]:
        note = ("🔒 " + a.protected) if a.protected else (a.hint or "")
        t.add_row(human_size(a.total), Text(a.name), human_size(a.install_size), human_size(a.data_size),
                  _ago(a.last_active), Text(note))
    console.print(t)
    console.print("\n[muted]Details:[/] linis apps show <name>   [muted]Remove one:[/] linis apps uninstall <name>  "
                  "[muted](starts the app's own uninstaller after your y)[/]")


@apps_app.command("show")
def show(name: str = typer.Argument(..., help="App name (part of it is enough)."),
         refresh: bool = typer.Option(False, "--refresh")) -> None:
    """Where an app lives, how big its cache folders are, and what to do about it."""
    a = _pick(_report(refresh), name)
    console.print(f"[title]{escape(a.name)}[/]  [muted]{escape(a.publisher)} {escape(a.version)}[/]")
    console.print(f"  Total {human_size(a.total)}  ·  program {human_size(a.install_size)}  ·  "
                  f"cache/data {human_size(a.data_size)}  ·  last active {_ago(a.last_active)}")
    if a.install_location:
        console.print("  Installed in ", Text(a.install_location, style="path"))
    for f, size in a.data:
        console.print(f"  {human_size(size):>10}  ", Text(f, style="path"))
    if a.hint:
        console.print(f"  [silver]{escape(a.hint)}[/]")
    if apps.hard_block(a):
        console.print(f"  [warn]🔒 Linis won't uninstall it: {escape(apps.hard_block(a))}.[/]")
    elif apps.is_dev_tool(a):
        console.print(f"  [warn]Programming tool: removing it needs you to type its exact name "
                      f"(your code projects may stop working).[/] linis apps uninstall \"{escape(a.name)}\"")
    elif a.protected:
        console.print(f"  [warn]{escape(a.protected)}.[/] [muted]Force remove:[/] "
                      f"linis apps uninstall \"{escape(a.name)}\" --force")
    else:
        console.print(f"  [muted]Remove it with[/] linis apps uninstall \"{escape(a.name)}\"  "
                      "[muted](its own uninstaller; Settings > Apps does the same)[/]")


@apps_app.command("uninstall")
def uninstall(name: str = typer.Argument(..., help="App name (part of it is enough)."),
              cache_only: bool = typer.Option(False, "--cache-only", help="Only clear its cache; the app stays."),
              force: bool = typer.Option(False, "--force", help="Force remove: for when its own uninstaller can't "
                                                                 "start, fails, or leaves it installed.")) -> None:
    """Remove an app: its OWN uninstaller, then its leftovers to the Recycle Bin. Every step asks you first."""
    from linis.core import db

    from .app_removal import force_flow, remove_app_flow
    from .main import get_ctx

    ctx = get_ctx()
    if force and cache_only:
        console.print("[warn]Use either --force or --cache-only, not both.[/]")
        raise typer.Exit(1)
    if force:
        force_flow(ctx, db.open_db(ctx), name)
        return
    remove_app_flow(ctx, db.open_db(ctx), name, mode="cache" if cache_only else None)
