"""``linis temp`` and ``linis caches`` — old temporary files and developer caches (PRD S24, S25).

    linis temp                          what in Temp is old enough to go (read-only; nothing changes)
    linis temp --days 3                 ... older than 3 days (1, 3, 7 or 30)
    linis temp --all-not-in-use         ... everything that isn't in use
    linis temp clean [--recycle] [--exclude PATH ...] [--yes]
                                        delete them (asks y/N first; permanent unless --recycle)
    linis temp --set older_days=3       settings: older_days, destination, windows, auto, never, always
    linis temp never add|remove|list    folders Linis never touches in Temp

    linis caches                        npm, pip, NuGet, Docker, Ollama... caches and their sizes
    linis caches clear npm              runs the tool's own command (shown first, asks y/N)
    linis caches clear docker --all     docker system prune -a --volumes -f
    linis caches clear ollama llama3.1:8b
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import List, Optional

import typer
from rich.markup import escape
from rich.progress import BarColumn, MofNCompleteColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
from rich.table import Table

from linis.core import db, dev_caches, temp_clean
from linis.core.config import is_within

from .ui import console, human_size

temp_app = typer.Typer(help="Old temporary files: see what can go, then delete them (you confirm first).",
                       no_args_is_help=False, invoke_without_command=True, rich_markup_mode="rich")
never_app = typer.Typer(help="Folders in Temp that Linis never touches.", no_args_is_help=True)
temp_app.add_typer(never_app, name="never")
caches_app = typer.Typer(help="Developer caches (npm, pip, NuGet, Docker, Ollama...): sizes, and clear them "
                              "with each tool's own command.", no_args_is_help=False, invoke_without_command=True,
                         rich_markup_mode="rich")


def _ctx():
    from .main import get_ctx

    return get_ctx()


def _ask_yes(question: str) -> bool:
    try:
        return console.input(f"[warn]{question}[/] [y/N] ").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


def _days_text(days: int) -> str:
    return "not in use (any age)" if days == 0 else f"older than {days} day{'s' if days != 1 else ''}"


def _pick_days(days: int | None, all_not_in_use: bool) -> int | None:
    if days is not None and all_not_in_use:
        console.print("[danger]Use --days or --all-not-in-use, not both.[/]")
        raise typer.Exit(2)
    if all_not_in_use:
        return 0
    if days is not None and days not in (1, 3, 7, 30):
        console.print("[danger]--days must be 1, 3, 7 or 30[/] [muted](or --all-not-in-use)[/].")
        raise typer.Exit(2)
    return days


# ------------------------------------------------------------------ plan + summary
def plan_with_progress(ctx, conn, *, days: int | None = None, include_windows: bool | None = None
                       ) -> temp_clean.TempPlan:
    """Read-only walk of Temp with a progress bar (i/n name). Ctrl+C stops it; what was read is kept."""
    from .screens_cmd import _CtrlC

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
        task = bar.add_task("Reading Temp", total=None, detail="")

        def progress(i: int, n: int, name: str) -> None:
            name = name if len(name) <= 48 else name[:47] + "…"
            bar.update(task, total=n, completed=i - 1, description=f"Reading Temp · {i}/{n}", detail=name)

        try:
            p = temp_clean.plan(ctx, conn, days=days, include_windows=include_windows, progress=progress,
                                cancel=lambda: stop.hit)
        except KeyboardInterrupt:
            p = temp_clean.plan(ctx, conn, days=days, include_windows=include_windows, cancel=lambda: True)
    if p.cancelled:
        console.print("[warn]Stopped early.[/] [muted]The numbers below cover only what was read.[/]")
    temp_clean.save(ctx, p)
    return p


def _rel(it: temp_clean.TempItem) -> str:
    try:
        return os.path.relpath(it.path, it.root)
    except ValueError:
        return it.path


def print_plan(p: temp_clean.TempPlan, *, top: int = 15) -> None:
    roots = ", ".join(p.roots) or "—"
    console.print(f"[title]Temp[/] [muted]({escape(roots)})[/]: {human_size(p.total_bytes)} in "
                  f"{p.total_files:,} files.")
    console.print(f"[title]Old enough to go[/] ({_days_text(p.days)}): [title]{human_size(p.old_bytes)}[/] in "
                  f"{len(p.items):,} item(s)" + (f" [muted](+{p.truncated:,} small ones not listed)[/]"
                                                  if p.truncated else "") + ".")
    console.print(f"[muted]Left alone: newer {human_size(p.new_bytes)} · in use {human_size(p.in_use_bytes)} · "
                  f"never-touch {human_size(p.never_bytes)}"
                  + (f" · {p.links} link(s) skipped" if p.links else "") + ".[/]")

    t = Table(title="[title]Biggest sources[/]", title_justify="left", header_style="muted", border_style="grey30",
              box=None, pad_edge=False)
    t.add_column("Name", style="path", overflow="fold")
    t.add_column("Owner (guess)")
    t.add_column("Size", justify="right")
    t.add_column("Can go", justify="right")
    for s in p.sources[:10]:
        t.add_row(escape(s.name), escape(s.owner or "—"), human_size(s.size),
                  human_size(s.old_bytes) if s.old_bytes else "[muted]0[/]")
    if not p.sources:
        t.add_row("—", "", "", "")
    console.print(t)

    if p.items:
        now = time.time()
        t = Table(title=f"[title]Biggest {min(top, len(p.items))} item(s) that can go[/]", title_justify="left",
                  header_style="muted", border_style="grey30", box=None, pad_edge=False)
        t.add_column("Item", style="path", overflow="fold")
        t.add_column("Size", justify="right")
        t.add_column("Files", justify="right")
        t.add_column("Untouched for", justify="right")
        for it in p.items[:top]:
            age = max(0, int((now - it.newest) // 86400)) if it.newest else 0
            t.add_row(escape(_rel(it)), human_size(it.size), f"{it.files:,}", f"{age} day(s)")
        console.print(t)
    if p.in_use:
        names = ", ".join(f"{d['name']} ({d['why']})" for d in p.in_use[:5])
        console.print(f"[muted]In use, skipped: {escape(names)}" + (" …" if len(p.in_use) > 5 else "") + "[/]")


# ------------------------------------------------------------------ clean (shared with the chat)
def clean_flow(ctx, conn, *, days: int | None = None, destination: str | None = None,
               excludes: list | tuple = (), yes: bool = False, include_windows: bool | None = None
               ) -> temp_clean.CleanResult | None:
    """Plan, show the summary, ask y/N, then delete (or recycle) the old items. None = nothing done."""
    dest = destination or temp_clean.settings(conn)["destination"]
    if dest not in temp_clean.DESTINATIONS:
        raise ValueError("destination must be 'permanent' or 'recycle'")
    p = plan_with_progress(ctx, conn, days=days, include_windows=include_windows)
    print_plan(p, top=15)
    if p.cancelled:
        console.print("[muted]Nothing was changed (the scan was stopped).[/]")
        return None
    ex = [Path(os.path.abspath(os.path.expanduser(str(e)))) for e in excludes or ()]
    keep = [it for it in p.items
            if not any(is_within(Path(it.path), e) or is_within(e, Path(it.path)) for e in ex)]
    if ex and len(keep) != len(p.items):
        console.print(f"[muted]Excluded {len(p.items) - len(keep)} item(s) "
                      f"({human_size(sum(i.size for i in p.items) - sum(i.size for i in keep))}) by --exclude.[/]")
    if not keep:
        console.print("Nothing old enough to delete. [muted]Nothing was changed.[/]")
        return None
    total = sum(i.size for i in keep)
    if dest == "recycle":
        q = f"Move {human_size(total)} of old temporary files to the Recycle Bin?"
    else:
        q = f"Delete {human_size(total)} of old temporary files permanently? This can't be undone."
        console.print("[muted]Programs threw these away. They don't go to the Recycle Bin. Files in use are "
                      "skipped.[/]")
    if not yes and not _ask_yes(q):
        console.print("[muted]Cancelled. Nothing was changed.[/]")
        return None

    def ask_overflow(n: int) -> bool:
        return _ask_yes(f"{human_size(n)} doesn't fit in the Recycle Bin. Delete that part permanently? "
                        "This can't be undone.")

    from linis.core import autoclean

    from .screens_cmd import _CtrlC

    if not autoclean.acquire(ctx):
        console.print("[warn]Another cleanup is running. Try again when it has finished. Nothing was deleted.[/]")
        raise typer.Exit(1)

    with _CtrlC() as stop, Progress(
        SpinnerColumn(style="silver"), TextColumn("[silver]{task.description}"),
        BarColumn(bar_width=None, style="grey30", complete_style="silver"), MofNCompleteColumn(),
        TextColumn("[muted]{task.fields[detail]}"), console=console, transient=True,
    ) as bar:
        task = bar.add_task("Cleaning", total=len(keep), detail="")

        def progress(i: int, n: int, name: str) -> None:
            bar.update(task, total=n, completed=i - 1, description=f"Cleaning · {i}/{n}", detail=name[:48])

        def checking(i: int, n: int) -> None:
            bar.update(task, total=n, completed=i, description="Checking", detail="")

        try:
            res = temp_clean.execute(ctx, conn, p, [i.id for i in keep], dest,
                                     ask_overflow=ask_overflow if dest == "recycle" else None,
                                     progress=progress, cancel=lambda: stop.hit, on_check=checking)
        finally:
            autoclean.release(ctx)
    console.print(("[ok]✓[/] " if (res.deleted or res.recycled or res.partial) else "") + escape(res.message))
    for path, why in res.skipped[:8]:
        console.print(f"   [muted]skipped {escape(os.path.basename(path))}: {escape(why)}[/]")
    if len(res.skipped) > 8:
        console.print(f"   [muted]… and {len(res.skipped) - 8} more skipped.[/]")
    return res


# ------------------------------------------------------------------ commands
def _apply_set(ctx, conn, pairs: list[str]) -> None:
    from linis.core import autoclean

    for pair in pairs:
        if "=" not in pair:
            console.print(f"[danger]Use key=value[/] (got {escape(pair)}).")
            raise typer.Exit(2)
        key, value = (x.strip() for x in pair.split("=", 1))
        key = key.replace("-", "_")
        try:
            if key in ("older_days", "days"):
                v = 0 if value.lower() in ("0", "all", "all-not-in-use", "not-in-use") else int(value)
                temp_clean.set_setting(conn, "older_days", v)
            elif key == "auto":
                autoclean.set_auto(ctx, conn, value.lower())
            elif key == "never":
                temp_clean.add_never(conn, os.path.abspath(os.path.expanduser(value)))
            elif key == "always":
                lst = temp_clean.settings(conn)["always"]
                path = os.path.abspath(os.path.expanduser(value))
                lst = [p for p in lst if os.path.normcase(p) != os.path.normcase(path)] + [path]
                temp_clean.set_setting(conn, "always", lst)
            elif key in ("destination", "windows"):
                temp_clean.set_setting(conn, key, value.lower() if key == "destination" else value)
            else:
                raise KeyError(key)
        except KeyError:
            console.print(f"[danger]Unknown setting {escape(key)}.[/] Use older_days, destination, windows, auto, "
                          "never or always.")
            raise typer.Exit(2)
        except (ValueError, RuntimeError) as e:
            console.print(f"[danger]{escape(str(e))}[/]")
            raise typer.Exit(2)
        console.print(f"[ok]✓[/] {escape(key)} = {escape(value)}")
    _print_settings(conn)


def _print_settings(conn) -> None:
    s = temp_clean.settings(conn)
    console.print(f"[muted]Temp settings: older than {s['older_days'] or 'any age (not in use)'}"
                  f"{' days' if s['older_days'] else ''} · {s['destination']} · Windows\\Temp "
                  f"{'on' if s['windows'] else 'off'} · weekly auto-clean {s['auto']} · "
                  f"{len(s['never'])} never-touch folder(s) · {len(s['always'])} always folder(s)[/]")


@temp_app.callback()
def temp(
    tctx: typer.Context,
    days: Optional[int] = typer.Option(None, "--days", help="Only files untouched for this many days (1, 3, 7, 30)."),
    all_not_in_use: bool = typer.Option(False, "--all-not-in-use", help="Everything that isn't in use, any age."),
    windows: bool = typer.Option(False, "--windows", help="Also look in C:\\Windows\\Temp (deleting there asks "
                                                         "for admin)."),
    set_: Optional[List[str]] = typer.Option(None, "--set", help="Change a setting: older_days=3, "
                                             "destination=recycle, windows=on, auto=weekly, never=PATH, always=PATH."),
) -> None:
    """Old temporary files: what can go (read-only). [bold]linis temp clean[/] deletes them after your y."""
    if tctx.invoked_subcommand:
        return
    ctx = _ctx()
    conn = db.open_db(ctx)
    if set_:
        _apply_set(ctx, conn, set_)
        return
    d = _pick_days(days, all_not_in_use)
    p = plan_with_progress(ctx, conn, days=d, include_windows=True if windows else None)
    print_plan(p, top=15)
    console.print("[title]Nothing was changed.[/] [muted]Delete them with[/] linis temp clean"
                  + (f" --days {p.days}" if d not in (None, 0) else " --all-not-in-use" if d == 0 else "")
                  + " [muted](asks first).[/]")


@temp_app.command("clean")
def temp_clean_cmd(
    days: Optional[int] = typer.Option(None, "--days", help="Only files untouched for this many days (1, 3, 7, 30)."),
    all_not_in_use: bool = typer.Option(False, "--all-not-in-use", help="Everything that isn't in use, any age."),
    recycle: bool = typer.Option(False, "--recycle", help="Move them to the Recycle Bin instead of deleting."),
    exclude: Optional[List[Path]] = typer.Option(None, "--exclude", help="Leave this folder alone (repeatable)."),
    windows: bool = typer.Option(False, "--windows", help="Also C:\\Windows\\Temp (admin prompt)."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Don't ask the first y/N (still asks about anything that "
                                                       "doesn't fit in the Recycle Bin)."),
) -> None:
    """Delete old temporary files (permanently unless --recycle). Shows the list and asks y/N first."""
    ctx = _ctx()
    conn = db.open_db(ctx)
    d = _pick_days(days, all_not_in_use)
    clean_flow(ctx, conn, days=d, destination="recycle" if recycle else None, excludes=exclude or [],
               yes=yes, include_windows=True if windows else None)


@never_app.command("add")
def never_add(path: Path = typer.Argument(..., help="Folder to never touch.")) -> None:
    """Never touch this folder in Temp."""
    conn = db.open_db(_ctx())
    temp_clean.add_never(conn, os.path.abspath(os.path.expanduser(str(path))))
    console.print(f"[ok]✓[/] Linis will never touch [path]{escape(str(path))}[/].")


@never_app.command("remove")
def never_remove(path: Path = typer.Argument(..., help="Folder to take off the list.")) -> None:
    """Take a folder off the never-touch list."""
    conn = db.open_db(_ctx())
    temp_clean.remove_never(conn, os.path.abspath(os.path.expanduser(str(path))))
    console.print(f"[ok]✓[/] Removed [path]{escape(str(path))}[/] from the never-touch list.")


@never_app.command("list")
def never_list() -> None:
    """Show the never-touch folders."""
    conn = db.open_db(_ctx())
    lst = temp_clean.settings(conn)["never"]
    if not lst:
        console.print("[muted]No never-touch folders.[/]")
    for p in lst:
        console.print(f"  [path]{escape(p)}[/]")


# ------------------------------------------------------------------ caches
def print_caches(caches: list[dev_caches.Cache]) -> None:
    t = Table(title="[title]Developer caches[/]", title_justify="left", header_style="muted", border_style="grey30",
              box=None, pad_edge=False)
    t.add_column("Tool")
    t.add_column("Size", justify="right")
    t.add_column("Folder", style="path", overflow="fold")
    t.add_column("Clear runs / hint", overflow="fold")
    for c in caches:
        if not c.available:
            t.add_row(f"[muted]{escape(c.label)}[/]", "[muted]—[/]", "", "[muted]not found on this laptop[/]")
            continue
        if c.command:
            how = f"{Path(c.command[0]).stem} {' '.join(c.command[1:])}"
        elif c.tool == "ollama":
            how = "ollama rm <model>  (pick models below)"
        elif c.tool == "huggingface":
            how = "Linis moves picked model folders to the Recycle Bin"
        else:
            how = c.hint
        if c.tool == "docker":
            how += "  (--all: -a --volumes)"
        label = c.label + (f" [muted]· {escape(c.note)}[/]" if c.note and c.tool in ("pip", "docker") else "")
        t.add_row(label, human_size(c.size), escape(c.path or "—"), escape(how))
        for it in (c.items or [])[:20]:
            t.add_row(f"  [muted]·[/] {escape(it.name)}", human_size(it.size), "", f"[muted]{escape(it.detail)}[/]")
    console.print(t)
    for c in caches:
        if c.available and c.hint and c.tool in ("docker", "nuget"):
            console.print(f"[muted]{escape(c.label)}: {escape(c.hint)}[/]")


@caches_app.callback()
def caches(tctx: typer.Context) -> None:
    """Developer caches and their sizes (read-only). [bold]linis caches clear <tool>[/] clears one."""
    if tctx.invoked_subcommand:
        return
    ctx = _ctx()
    with console.status("[silver]Looking for developer caches…"):
        found = dev_caches.find(ctx)
    print_caches(found)
    console.print("[muted]Nothing was changed. Clear one with[/] linis caches clear <tool> [muted](asks first).[/]")


def clear_flow(ctx, conn, tool: str, *, docker_all: bool = False, models: list[str] | None = None,
               caches_found: list[dev_caches.Cache] | None = None) -> dev_caches.ClearResult | None:
    """Show the exact command(s), ask y/N, then clear. Shared with the chat. None = nothing done."""
    tool = tool.lower().strip()
    if tool in ("dotnet",):
        tool = "nuget"
    if tool in ("hf", "hugging-face", "hugging_face"):
        tool = "huggingface"
    found = caches_found if caches_found is not None else dev_caches.find(ctx)
    options = {"all": True} if docker_all else None
    items = list(models) if models else None
    try:
        cmds = dev_caches.commands_for(tool, options, items, caches=found)
    except ValueError as e:
        console.print(f"[warn]{escape(str(e).rstrip('.'))}.[/] [muted]Nothing changed.[/]")
        rows = [c for c in found if c.tool == tool and c.items]
        for c in rows:
            names = ", ".join(i.name for i in c.items) or "none"
            console.print(f"[muted]Installed: {escape(names)}[/]")
        return None
    rows = [c for c in found if c.tool == tool and c.available]
    size = sum(c.size for c in rows)
    if tool == "huggingface":
        picked = [i for c in rows for i in (c.items or []) if i.name in items]
        size = sum(i.size for i in picked)
        console.print(f"Linis will move these model folders to the Recycle Bin ({human_size(size)}):")
        for i in picked:
            console.print(f"   [path]{escape(i.name)}[/] [muted]{human_size(i.size)}[/]")
        q = "Move them to the Recycle Bin?"
    else:
        if tool == "ollama":
            size = sum(i.size for c in rows for i in (c.items or []) if i.name in items)
        console.print(f"[title]{escape(rows[0].label)}[/] [muted]({human_size(size)})[/] — Linis will run:")
        for argv in cmds:
            console.print(f"   [silver]{escape(' '.join(argv))}[/]")
        for c in rows[:1]:
            if c.hint:
                console.print(f"[muted]{escape(c.hint)}[/]")
        q = "Run " + ("these commands" if len(cmds) > 1 else "this command") + " now?"
    if not _ask_yes(q):
        console.print("[muted]Cancelled. Nothing changed.[/]")
        return None

    def confirm_permanent(n: int) -> bool:
        return _ask_yes(f"{human_size(n)} doesn't fit in the Recycle Bin. Delete it permanently? This can't be undone.")

    if tool == "huggingface":      # may ask about permanent deletion, so no spinner
        res = dev_caches.clear(ctx, conn, tool, options=options, items=items, confirm_permanent=confirm_permanent)
    else:
        with console.status(f"[silver]Clearing {escape(tool)}…"):
            res = dev_caches.clear(ctx, conn, tool, options=options, items=items)
    console.print(("[ok]✓[/] " if res.ok else "[warn]![/] ") + escape(res.message))
    if res.output and (not res.ok or res.partial):
        console.print(f"[muted]{escape(res.output[-600:])}[/]")
    return res


@caches_app.command("clear")
def caches_clear(
    tool: str = typer.Argument(..., help="npm, pnpm, yarn, pip, nuget, docker, ollama or huggingface."),
    models: Optional[List[str]] = typer.Argument(None, help="Ollama model names / Hugging Face folders "
                                                            "(models--org--name)."),
    all_: bool = typer.Option(False, "--all", help="Docker: also remove unused images and volumes."),
) -> None:
    """Clear one tool's cache with its own command (shown first; asks y/N)."""
    ctx = _ctx()
    conn = db.open_db(ctx)
    if tool.lower() not in dev_caches.TOOLS + ("dotnet", "hf"):
        console.print(f"[danger]Unknown tool {escape(tool)}.[/] Use one of: {', '.join(dev_caches.TOOLS)}.")
        raise typer.Exit(2)
    with console.status("[silver]Looking for developer caches…"):
        found = dev_caches.find(ctx)
    clear_flow(ctx, conn, tool, docker_all=all_, models=models or None, caches_found=found)
