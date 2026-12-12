"""``linis system`` — big hidden files, changed only through Windows' own commands (PRD S26).

    linis system                         what they are and how big (read-only; nothing changes)
    linis system hibernate off|reduced|on
    linis system compact <id> [--trim] [--sparse]     e.g. ubuntu, docker-data
    linis system update-cleanup          DISM /StartComponentCleanup
    linis system update-downloads        opens Windows' Temporary files page
    linis system wsl-shutdown            wsl --shutdown
    linis system reserved off|on         reserved storage
    linis system restore-points [--open] measure them (admin, read-only) / open System Protection
    linis system delivery-cache          clear the Delivery Optimization cache

Every change shows the row, the exact command(s), what you give up and the undo, then asks
y/N. Linis never deletes a hibernation file, page file, disk image or update folder itself,
and never touches the page file.
"""

from __future__ import annotations

import subprocess

import typer
from rich.markup import escape
from rich.table import Table

from linis.core import db, hidden_files as hf
from linis.core.actions import system_cli_command

from .ui import console, human_size

system_app = typer.Typer(help="Big hidden files (hibernation, WSL/Docker disks, Windows Update…): see them, and "
                              "shrink them with Windows' own commands (you confirm first).",
                         no_args_is_help=False, invoke_without_command=True, rich_markup_mode="rich")

_UNKNOWN_WITHOUT_ADMIN = {"restore_points", "delivery_opt", "reserved_storage"}


def _ctx():
    from .main import get_ctx

    return get_ctx()


def _ask_yes(question: str) -> bool:
    try:
        return console.input(f"[warn]{question}[/] [y/N] ").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


def _size(row: hf.Hidden) -> str:
    if row.size is not None:
        return human_size(row.size)
    if row.key in _UNKNOWN_WITHOUT_ADMIN:
        return "[muted]unknown without admin[/]"
    return "[muted]?[/]"


def _commands(env: hf.Env, row: hf.Hidden, act: hf.Action, options: dict) -> list[str]:
    """The exact command(s) that will run, for display."""
    if act.id == "compact_vhdx":
        v = hf.vhdx_for(env, row.key)
        if v is not None:
            return [subprocess.list2cmdline(c) for c in hf.compact_commands(v, options)]
    if act.id in hf.OPENERS:
        return [f"open {hf.OPENERS[act.id]}"]
    return [c.strip() for c in act.command.split(" ; ") if c.strip()]


def possible_lines(row: hf.Hidden) -> list[str]:
    """What CAN be done with this row right now (plain text)."""
    out = []
    for a in row.actions:
        if a.blocked:
            out.append(f"{a.label}: not now ({a.blocked})")
        elif a.id == "compact_vhdx" and row.in_use:
            out.append(f"{a.label}: not now ({row.in_use})")
        else:
            out.append(f"{a.label}: {system_cli_command(row.key, a.id)}")
    return out


# ------------------------------------------------------------------ the list
def print_rows(rows: list[hf.Hidden], env: hf.Env) -> None:
    t = Table(title="[title]Big hidden files[/]", title_justify="left", header_style="muted", border_style="grey30",
              box=None, pad_edge=False, show_lines=True)
    t.add_column("Name")
    t.add_column("Size", justify="right")
    t.add_column("What it is", overflow="fold")
    t.add_column("State", overflow="fold")
    t.add_column("You can run (asks first)", overflow="fold")
    for r in rows:
        what = escape(r.what)
        if r.key == "pagefile":
            what += f"\n[muted]{escape(r.tradeoff)}[/]"
        state = []
        if r.in_use:
            state.append(f"[warn]in use:[/] {escape(r.in_use)}")
        if r.note:
            state.append(f"[muted]{escape(r.note)}[/]")
        acts = []
        for a in r.actions:
            cmd = system_cli_command(r.key, a.id) + "".join(f" [--{k}]" for k in a.options)
            runs = "diskpart (compact vdisk)" if a.id == "compact_vhdx" else \
                f"opens {hf.OPENERS[a.id]}" if a.id in hf.OPENERS else a.command
            line = f"{escape(a.label)}\n  [silver]{escape(cmd)}[/]\n  [muted]runs: {escape(runs)}[/]"
            if a.blocked:
                line += f"\n  [muted]not now: {escape(a.blocked)}[/]"
            elif a.id == "compact_vhdx" and r.in_use:
                line += "\n  [muted]not now: in use[/]"
            acts.append(line)
        if not r.actions:
            acts.append("[muted]— never changed by Linis[/]")
        t.add_row(escape(r.name), _size(r), what, "\n".join(state) or "—", "\n".join(acts))
    if not rows:
        t.add_row("—", "", "", "", "")
    console.print(t)


@system_app.callback()
def system(tctx: typer.Context) -> None:
    """Big hidden files and their sizes (read-only). Subcommands change them, after your y."""
    if tctx.invoked_subcommand:
        return
    ctx = _ctx()
    env = hf.default_env(ctx)
    with console.status("[silver]Looking at hibernation, disk images and Windows Update…"):
        rows = hf.find(ctx, env)
    print_rows(rows, env)
    pf = hf.preflight(env, "component_cleanup")
    if pf["block"]:
        console.print(f"[warn]{escape(pf['block'])}[/]")
    elif pf["warning"]:
        console.print(f"[warn]{escape(pf['warning'])}[/]")
    console.print("[muted]Linis never deletes these files itself: changes go through Windows' own commands, "
                  "with Windows' admin prompt.[/]")
    console.print("[title]Nothing was changed.[/]")


# ------------------------------------------------------------------ the confirm flow (shared with the chat)
def _refuse(msg: str, row: hf.Hidden | None = None) -> None:
    console.print(f"[warn]{escape(msg)}[/] [muted]Nothing was changed.[/]")
    if row is not None:
        lines = possible_lines(row)
        if lines:
            console.print(f"[muted]What you can do with {escape(row.name)}:[/]")
            for ln in lines:
                console.print(f"   [muted]· {escape(ln)}[/]")
    raise typer.Exit(1)


def action_flow(ctx, conn, key: str, action: str, options: dict | None = None, *, yes: bool = False,
                env: hf.Env | None = None) -> dict | None:
    """Show the row, the exact command(s), the trade-off and the undo; ask y/N; then run it.

    Returns the result dict, or None when you said no. Raises ``typer.Exit(1)`` when the
    request isn't possible now (unknown item, blocked, low battery)."""
    from linis.core import system_helper

    options = {k: True for k, v in (options or {}).items() if v}
    env = env or hf.default_env(ctx)
    rows = hf.find(ctx, env)
    row = hf.by_key(rows, key)
    try:
        row, act = hf.validate(rows, key, action, options)
    except ValueError as e:
        msg = str(e)
        if row is not None and row.key == "hibernation" and row.action(action) is None:
            msg = f"{row.note} So '{system_cli_command(key, action)}' isn't possible now."
        elif row is not None and "needs ~" in msg:
            msg = f"Can't do that now: it {msg}."
        _refuse(msg, row)
    pf = hf.preflight(env, action)
    if pf["block"]:
        _refuse(pf["block"])

    size = f" [muted]({human_size(row.size)})[/]" if row.size is not None else ""
    console.print(f"[title]{escape(row.name)}[/]{size}" + (f" [muted]{escape(row.path)}[/]" if row.path else ""))
    console.print(f"{escape(act.label)} — Linis will run:")
    for c in _commands(env, row, act, options):
        console.print(f"   [silver]{escape(c)}[/]")
    if act.frees_estimate:
        console.print(f"[muted]Frees about {human_size(act.frees_estimate)}.[/]")
    if act.id == "wsl_shutdown":
        console.print("[warn]Running Linux programs (and Docker) will stop.[/]")
    elif act.id not in hf.OPENERS:
        console.print(f"[muted]Trade-off:[/] {escape(row.tradeoff)}")
    if row.note and row.key.startswith("vhdx:"):
        console.print(f"[muted]{escape(row.note)}[/]")
    if act.undo:
        console.print(f"[muted]Undo:[/] {escape(act.undo)}")
    if act.admin:
        console.print(f"[warn]{hf.NO_STOP}[/] [muted]Windows will show its admin prompt.[/]")
    if pf["warning"]:
        console.print(f"[warn]{escape(pf['warning'])}[/]")
    q = "Open it now?" if act.id in hf.OPENERS else "Run this now?"
    if not yes and not _ask_yes(q):
        console.print("[muted]Cancelled. Nothing was changed.[/]")
        return None

    last = {"phase": None, "shown": 0.0}

    def on_progress(p: dict) -> None:
        phase, el = p.get("phase"), float(p.get("elapsed") or 0)
        if phase and phase != last["phase"] and phase != "done":
            last["phase"] = phase
            console.print(f"   [muted]· {escape(str(phase))}[/]")
        if p.get("still_running") and el - last["shown"] >= 30:
            last["shown"] = el
            console.print(f"   [muted]still running ({int(el)}s)…[/]")

    try:
        res = system_helper.run(ctx, key, action, options, env=env, on_progress=on_progress, conn=conn)
    except ValueError as e:
        _refuse(str(e), row)
    ok = res.get("ok")
    mark = "[ok]✓[/] " if ok else ("[muted]–[/] " if res.get("skipped") else "[warn]![/] ")
    console.print(mark + escape(str(res.get("message") or "")))
    tail = (res.get("output_tail") or "").strip()
    if tail:
        console.print(f"[muted]{escape(tail)}[/]")
    return res


def _flow(key: str, action: str, options: dict | None, yes: bool) -> None:
    ctx = _ctx()
    conn = db.open_db(ctx)
    action_flow(ctx, conn, key, action, options, yes=yes)


_YES = typer.Option(False, "--yes", "-y", help="Don't ask the y/N question (Windows' admin prompt still appears).")


# ------------------------------------------------------------------ commands
@system_app.command("hibernate")
def hibernate_cmd(mode: str = typer.Argument(..., help="off, reduced or on."), yes: bool = _YES) -> None:
    """Hibernation: off (frees it all), reduced (about half; Fast Startup stays) or on (the undo)."""
    mode = mode.lower().strip()
    if mode not in ("off", "reduced", "on"):
        console.print(f"[warn]Use off, reduced or on[/] (got {escape(mode)}). [muted]Nothing was changed.[/]")
        raise typer.Exit(1)
    _flow("hibernation", f"hibernate_{mode}", None, yes)


@system_app.command("compact")
def compact_cmd(
    disk: str = typer.Argument(..., help="The disk id from 'linis system', e.g. ubuntu or docker-data."),
    trim: bool = typer.Option(False, "--trim", help="WSL: run fstrim inside Linux first (usually frees more)."),
    sparse: bool = typer.Option(False, "--sparse", help="WSL: turn on auto-shrink afterwards (if supported)."),
    yes: bool = _YES,
) -> None:
    """Compact a WSL / Docker disk image (diskpart compact vdisk). Quit Docker / stop WSL first."""
    ctx = _ctx()
    did = disk.strip().lower()
    did = did[5:] if did.startswith("vhdx:") else did
    env = hf.default_env(ctx)
    disks = [r for r in hf.find(ctx, env) if r.key.startswith("vhdx:")]
    if not any(r.key == f"vhdx:{did}" for r in disks):
        ids = ", ".join(r.key[5:] for r in disks) or "none found on this laptop"
        console.print(f"[warn]Unknown disk {escape(disk)}.[/] Disks Linis found: {escape(ids)}. "
                      "[muted]Nothing was changed.[/]")
        raise typer.Exit(1)
    conn = db.open_db(ctx)
    action_flow(ctx, conn, f"vhdx:{did}", "compact_vhdx", {"trim": trim, "sparse": sparse}, yes=yes, env=env)


@system_app.command("update-cleanup")
def update_cleanup_cmd(yes: bool = _YES) -> None:
    """Clean up old Windows components (DISM /StartComponentCleanup; never /ResetBase)."""
    _flow("component_store", "component_cleanup", None, yes)


@system_app.command("update-downloads")
def update_downloads_cmd(yes: bool = _YES) -> None:
    """Open Windows' Temporary files page to clear Windows Update downloads (Linis deletes nothing)."""
    _flow("update_downloads", "open_storage_settings", None, yes)


@system_app.command("wsl-shutdown")
def wsl_shutdown_cmd(yes: bool = _YES) -> None:
    """Shut WSL down (wsl --shutdown) so its disk can be compacted. Running Linux programs stop."""
    ctx = _ctx()
    env = hf.default_env(ctx)
    row = next((r for r in hf.find(ctx, env) if r.action("wsl_shutdown")), None)
    if row is None:
        console.print("[muted]No WSL disk Linis found is in use right now, so there's nothing to shut down. "
                      "Nothing was changed.[/]")
        raise typer.Exit(1)
    action_flow(ctx, db.open_db(ctx), row.key, "wsl_shutdown", None, yes=yes, env=env)


@system_app.command("reserved")
def reserved_cmd(state: str = typer.Argument(..., help="off or on."), yes: bool = _YES) -> None:
    """Reserved storage off (frees the space Windows keeps for updates) or on (the undo)."""
    state = state.lower().strip()
    if state not in ("off", "on"):
        console.print(f"[warn]Use off or on[/] (got {escape(state)}). [muted]Nothing was changed.[/]")
        raise typer.Exit(1)
    _flow("reserved_storage", f"reserved_{state}", None, yes)


@system_app.command("restore-points")
def restore_points_cmd(
    open_: bool = typer.Option(False, "--open", help="Open System Protection instead (change them there)."),
    yes: bool = _YES,
) -> None:
    """Measure restore points (vssadmin list shadowstorage; admin, read-only), or open System Protection."""
    _flow("restore_points", "open_system_protection" if open_ else "measure_restore_points", None, yes)


@system_app.command("delivery-cache")
def delivery_cache_cmd(yes: bool = _YES) -> None:
    """Clear the Delivery Optimization cache (Windows downloads pieces again if it needs them)."""
    _flow("delivery_opt", "clear_delivery_opt", None, yes)
