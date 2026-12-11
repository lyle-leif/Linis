"""Entry point: ``linis <command>``."""

from __future__ import annotations

from typing import Optional

import typer
from rich.table import Table

from linis import __version__
from linis.core import db
from linis.core.config import Context, make_context

from .ui import console

app = typer.Typer(
    help="Linis — clean your laptop safely. Protected projects are never deletable.",
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode="rich",
)


class State:
    ctx: Context | None = None


state = State()

# Functions run after every scan (Project Guard, classifier...). Each takes
# (ctx, conn, scan_result); its docstring is shown in the progress bar.
after_scan_hooks: list = []


def get_ctx() -> Context:
    assert state.ctx is not None
    return state.ctx


@app.callback()
def main(
    sandbox: Optional[str] = typer.Option(
        None, "--sandbox", envvar="LINIS_SANDBOX", help="Run against a fake home folder."
    ),
) -> None:
    try:
        state.ctx = make_context(sandbox)
    except FileNotFoundError as e:
        console.print(f"[danger]{e}[/]")
        raise typer.Exit(2)


@app.command()
def info() -> None:
    """Show where Linis looks and where it keeps its data."""
    ctx = get_ctx()
    conn = db.open_db(ctx)
    roots = db.get_setting(conn, "roots") or [str(r) for r in ctx.default_roots()]
    t = Table(show_header=False, box=None, pad_edge=False)
    t.add_column(style="muted")
    t.add_column(style="path")
    t.add_row("version", __version__)
    t.add_row("mode", "[warn]SANDBOX[/]" if ctx.sandbox else "real")
    t.add_row("home", str(ctx.home))
    t.add_row("onedrive", str(ctx.onedrive_root or "—"))
    t.add_row("data", str(ctx.data_dir))
    for i, r in enumerate(roots):
        t.add_row("scan roots" if i == 0 else "", r)
    console.print(t)


from linis.core import evidence, project_guard  # noqa: E402

from . import clean_cmd, files_cmd, projects_cmd, review_cmd, scan_cmd  # noqa: E402


def _guard_hook(ctx, conn, result) -> None:
    """Checking projects"""
    project_guard.run(ctx, conn, result.scan_id)


def _evidence_hook(ctx, conn, result) -> None:
    """Analysing files"""
    evidence.refresh(ctx, conn)


after_scan_hooks.extend([_guard_hook, _evidence_hook])

app.command()(scan_cmd.scan)
app.command()(files_cmd.status)
app.command()(projects_cmd.projects)
app.command()(files_cmd.files)
app.command()(files_cmd.dupes)
app.command()(files_cmd.show)
app.command()(review_cmd.quick)
app.command()(review_cmd.mark)
app.command()(review_cmd.unmark)
app.command()(review_cmd.keep)
app.command()(review_cmd.review)
app.command()(clean_cmd.clean)
app.command()(clean_cmd.undo)
app.command()(clean_cmd.history)
app.command()(clean_cmd.move)


def run() -> None:
    app()


if __name__ == "__main__":
    run()
