"""``linis projects`` — protected projects. There is deliberately no delete option."""

from __future__ import annotations

import shutil
import subprocess
import webbrowser
from datetime import datetime
from typing import Optional

import typer
from rich.markup import escape
from rich.table import Table

from linis.core import db, project_guard
from linis.core.project_guard import Project

from .ui import console, human_size


def _status(p: Project) -> str:
    if p.kind == "code":
        return "[warn]⚠ no git — not backed up[/]"
    if p.error:
        return f"[warn]⚠ {escape(p.error)}[/]"
    bits = []
    if p.dirty:
        bits.append(f"[warn]⚠ {p.dirty} uncommitted[/]")
    if p.unpushed:
        bits.append(f"[warn]⚠ {p.unpushed} unpushed[/]" if p.remote_url else f"[warn]⚠ no remote ({p.unpushed} commits)[/]")
    elif not p.remote_url:
        bits.append("[warn]⚠ no remote[/]")
    return "  ".join(bits) or "[ok]✓ clean[/]"


def _when(iso: str | None) -> str:
    if not iso:
        return "—"
    try:
        d = datetime.fromisoformat(iso)
        days = (datetime.now(d.tzinfo) - d).days
        return "today" if days == 0 else f"{days}d ago"
    except ValueError:
        return iso[:10]


def _find(projects: list[Project], name: str) -> Project:
    matches = [p for p in projects if p.name.lower() == name.lower()] or [
        p for p in projects if name.lower() in p.name.lower()
    ]
    if not matches:
        console.print(f"[warn]No project named {name!r}.[/]")
        raise typer.Exit(1)
    if len(matches) > 1:
        console.print(f"[warn]{name!r} matches several projects:[/] " + ", ".join(p.name for p in matches))
        raise typer.Exit(1)
    return matches[0]


def projects(
    open_: Optional[str] = typer.Option(None, "--open", help="Open a project in VS Code."),
    web: Optional[str] = typer.Option(None, "--web", help="Open a project on GitHub."),
    refresh: bool = typer.Option(False, "--refresh", help="Re-check git status now."),
) -> None:
    """Your coding projects. All of them are protected — Linis can never delete them."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    items = project_guard.load(conn)
    if refresh or not items:
        with console.status("[silver]Checking projects…"):
            items = project_guard.run(ctx, conn)
        items = project_guard.load(conn)

    if open_:
        p = _find(items, open_)
        code = shutil.which("code")
        if not code:
            console.print("[warn]VS Code's 'code' command was not found on PATH.[/]")
            raise typer.Exit(1)
        subprocess.Popen([code, str(p.path)])
        console.print(f"Opening [title]{p.name}[/] in VS Code")
        return
    if web:
        p = _find(items, web)
        if not p.github_url:
            console.print(f"[warn]{p.name} has no GitHub remote.[/]")
            raise typer.Exit(1)
        webbrowser.open(p.github_url)
        console.print(f"Opening {p.github_url}")
        return

    git = [p for p in items if p.kind == "git"]
    code_only = [p for p in items if p.kind == "code"]

    t = Table(title=f"[title]Protected projects[/] [muted]· {len(git)} git · {len(code_only)} without git[/]",
              title_justify="left", header_style="muted", border_style="grey30", expand=True)
    t.add_column("Project", style="title", no_wrap=True)
    t.add_column("Status")
    t.add_column("Branch", style="silver")
    t.add_column("Last commit", style="muted")
    t.add_column("Remote", style="silver", overflow="fold")
    t.add_column("Regenerable", style="muted", justify="right")
    for p in sorted(items, key=lambda p: (not p.needs_attention, p.kind != "git", p.name.lower())):
        commit = p.last_commit or {}
        remote = p.github_url or p.remote_url or "—"
        bloat = ", ".join(f"{k} {human_size(v)}" for k, v in sorted(p.bloat.items(), key=lambda kv: -kv[1]))
        t.add_row(
            escape(p.name), _status(p), escape(p.branch or "—"),
            escape(f"{_when(commit.get('date'))} {commit.get('subject', '')[:40]}".strip()) if commit else "—",
            escape(remote), bloat or "—",
        )
    console.print(t)
    console.print("[muted]🔒 Everything inside these folders is protected. Regenerable folders are shown for "
                  "information only — Linis never deletes them.[/]")
