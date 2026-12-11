"""``linis config folders ...`` and ``linis config rules / set``"""

from __future__ import annotations

from pathlib import Path

import typer
from rich.markup import escape
from rich.table import Table

from linis.core import audit, db, safety
from linis.core.config import DEFAULT_SETTINGS, canonical, dedupe_roots, is_within

from .ui import console, human_size

config_app = typer.Typer(help="Scan folders and cleanup rules.", no_args_is_help=True)
folders_app = typer.Typer(help="Which folders Linis scans and may clean.", no_args_is_help=True)
config_app.add_typer(folders_app, name="folders")

RULES = {
    "installer_age_days": "Installers with no matching app are suggested (medium) after this many days",
    "recent_days": "Files created/modified within this many days are never suggested",
    "large_file_mb": "'Big old file' size threshold (MB, low confidence)",
    "large_file_age_days": "'Big old file' age threshold (days)",
    "big_batch_files": "Batches with at least this many files need the count typed to confirm",
    "big_batch_bytes": "Batches at least this big (bytes) need the count typed to confirm",
    "ollama_model": "Local Ollama model for linis explain / review --ai",
    "vision_model": "Local vision model for linis screens (auto, a model name, or off = text only)",
    "ollama_url": "Ollama address — must be on this laptop (localhost)",
    "agent_max_steps": "Most tool steps the chat assistant may take for one question",
}


def _roots(conn, ctx) -> list[Path]:
    return safety.scan_roots(ctx, conn)


@folders_app.command("list")
def folders_list() -> None:
    """Show the scan folders."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    custom = db.get_setting(conn, "roots")
    for r in _roots(conn, ctx):
        console.print(f"  [path]{escape(str(r))}[/]")
    console.print("[muted](defaults)[/]" if not custom else "[muted](customised — 'linis config folders reset' "
                                                              "restores the defaults)[/]")


@folders_app.command("add")
def folders_add(folder: Path = typer.Argument(..., help="Folder to scan and allow cleaning in")) -> None:
    """Add a scan folder."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    target = canonical(folder)
    problems = []
    if not target.is_dir():
        problems.append("folder does not exist")
    if target.drive.upper() != ctx.system_drive.upper():
        problems.append(f"only {ctx.system_drive} is supported in this version")
    for d in safety.system_dirs(ctx):
        if is_within(target, canonical(d)) or is_within(canonical(d), target):
            problems.append(f"overlaps a system folder ({d})")
            break
    if any(p.startswith(".") for p in target.parts[1:]):
        problems.append("is or is inside a hidden dotfolder")
    if target == canonical(target.anchor) or target == ctx.home:
        problems.append("too broad — pick a specific folder")
    if problems:
        console.print(f"[warn]✗ refused[/] {escape(str(target))} — " + "; ".join(problems))
        raise typer.Exit(1)
    if safety.find_repo(target):
        console.print("[warn]⚠ This folder is inside a protected project; nothing in it can be cleaned.[/]")
    roots = dedupe_roots([*_roots(conn, ctx), target])
    db.set_setting(conn, "roots", [str(r) for r in roots])
    audit.log(ctx, "config_folder_add", folder=str(target))
    console.print(f"[ok]✓ added[/] {escape(str(target))}. Run [title]linis scan[/] to include it.")


@folders_app.command("remove")
def folders_remove(folder: Path = typer.Argument(...)) -> None:
    """Stop scanning a folder (its files are forgotten on the next scan)."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    target = canonical(folder)
    roots = _roots(conn, ctx)
    keep = [r for r in roots if r != target]
    if len(keep) == len(roots):
        console.print(f"[warn]{escape(str(target))} is not a scan folder.[/]")
        raise typer.Exit(1)
    db.set_setting(conn, "roots", [str(r) for r in keep])
    conn.execute("DELETE FROM files WHERE root = ? COLLATE NOCASE", (str(target),))
    conn.commit()
    audit.log(ctx, "config_folder_remove", folder=str(target))
    console.print(f"[ok]✓ removed[/] {escape(str(target))}")


@folders_app.command("reset")
def folders_reset() -> None:
    """Go back to the default folders (Downloads, Desktop, Documents, Pictures, Videos)."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    conn.execute("DELETE FROM settings WHERE key = 'roots'")
    conn.commit()
    audit.log(ctx, "config_folder_reset")
    folders_list()


@config_app.command("rules")
def rules() -> None:
    """Show the cleanup rules and their values."""
    from .main import get_ctx

    conn = db.open_db(get_ctx())
    t = Table(header_style="muted", border_style="grey30")
    t.add_column("Rule", style="title")
    t.add_column("Value", justify="right")
    t.add_column("Meaning", style="muted")
    for key, meaning in RULES.items():
        v = db.get_setting(conn, key)
        shown = human_size(v) if key == "big_batch_bytes" else str(v)
        if v != DEFAULT_SETTINGS[key]:
            shown = f"[warn]{shown}[/]"
        t.add_row(key, shown, meaning)
    console.print(t)
    console.print("[muted]Change one with[/] linis config set <rule> <value>")


@config_app.command("set")
def set_rule(key: str, value: str) -> None:
    """Change a rule, e.g. linis config set installer_age_days 60"""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    if key not in RULES:
        console.print(f"[warn]Unknown rule {escape(key)!s}.[/] See linis config rules")
        raise typer.Exit(1)
    default = DEFAULT_SETTINGS[key]
    if isinstance(default, int):
        try:
            parsed: object = int(value)
        except ValueError:
            console.print("[warn]Must be a whole number.[/]")
            raise typer.Exit(1)
        if parsed < 0 or (key == "recent_days" and parsed < 1):
            console.print("[warn]Value too small.[/]")
            raise typer.Exit(1)
    else:
        parsed = value
    if key == "ollama_url":
        from linis.core.ai_summary import AIError, ensure_local

        try:
            ensure_local(value)
        except AIError as e:
            console.print(f"[warn]{escape(str(e))}[/]")
            raise typer.Exit(1)
    db.set_setting(conn, key, parsed)
    audit.log(ctx, "config_set", key=key, value=parsed)
    console.print(f"[ok]✓[/] {key} = {parsed}. Run [title]linis scan[/] to re-evaluate suggestions.")
