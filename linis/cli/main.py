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
    help=(
        "[bold]Linis[/] — clean your laptop safely.\n\n"
        "Typical flow: [bold]linis scan[/] → [bold]linis status[/] → [bold]linis quick[/] → "
        "[bold]linis clean[/]  (and [bold]linis undo[/] if you change your mind).\n\n"
        "Projects are never deletable · everything goes to the Recycle Bin · nothing leaves this laptop."
    ),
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


def _print_version(v: bool) -> None:
    if v:
        console.print(f"Linis {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    sandbox: Optional[str] = typer.Option(
        None, "--sandbox", envvar="LINIS_SANDBOX", help="Run against a fake home folder."
    ),
    version: bool = typer.Option(False, "--version", help="Print the version and exit.", is_eager=True,
                                 callback=lambda v: _print_version(v)),
) -> None:
    try:
        state.ctx = make_context(sandbox)
    except FileNotFoundError as e:
        console.print(f"[danger]{e}[/]")
        raise typer.Exit(2)


@app.command()
def info() -> None:
    """Show where Linis looks and where it keeps its data."""
    from linis.core import safety

    ctx = get_ctx()
    conn = db.open_db(ctx)
    roots = [str(r) for r in safety.scan_roots(ctx, conn)]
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

from . import ai_cmd, browse_cmd, chat_cmd, clean_cmd, files_cmd, projects_cmd, review_cmd, scan_cmd, storage_cmd  # noqa: E402


def _guard_hook(ctx, conn, result) -> None:
    """Checking projects"""
    project_guard.run(ctx, conn, result.scan_id)


def _evidence_hook(ctx, conn, result) -> None:
    """Analysing files"""
    evidence.refresh(ctx, conn)


after_scan_hooks.extend([_guard_hook, _evidence_hook])

LOOK, DECIDE, ACT, CHAT, SETTINGS = ("1 · Look (read-only)", "2 · Decide", "3 · Act (Recycle Bin)",
                                     "Assistant (free, local AI)", "Settings")

for fn in (scan_cmd.scan, files_cmd.status, projects_cmd.projects, files_cmd.files, files_cmd.dupes, files_cmd.show,
           ai_cmd.explain):
    app.command(rich_help_panel=LOOK)(fn)
app.command(name="storage", rich_help_panel=LOOK)(storage_cmd.storage_cmd)
for fn in (browse_cmd.browse, review_cmd.quick, review_cmd.review, review_cmd.mark, review_cmd.unmark, review_cmd.keep):
    app.command(rich_help_panel=DECIDE)(fn)
for fn in (clean_cmd.clean, clean_cmd.undo, clean_cmd.history, clean_cmd.move):
    app.command(rich_help_panel=ACT)(fn)
for fn in (chat_cmd.chat, chat_cmd.do):
    app.command(rich_help_panel=CHAT)(fn)

from .config_cmd import config_app  # noqa: E402

app.add_typer(config_app, name="config", rich_help_panel=SETTINGS)

from .apps_cmd import apps_app  # noqa: E402

app.add_typer(apps_app, name="apps", rich_help_panel=LOOK)

from .screens_cmd import screens_app  # noqa: E402

app.add_typer(screens_app, name="screens", rich_help_panel=LOOK)

from .watch_cmd import watch  # noqa: E402

app.command(rich_help_panel=LOOK)(watch)

@app.command("gui", rich_help_panel=LOOK)
def gui_cmd(debug: bool = typer.Option(False, "--debug", help="Open the developer tools too.")) -> None:
    """Open the desktop app (black theme). Same safe core: everything asks you first."""
    from linis.gui.app import run as run_gui

    run_gui(get_ctx(), debug=debug)


from .bin_cmd import bin_app  # noqa: E402
from .startup_cmd import doctor, startup_app  # noqa: E402

app.add_typer(startup_app, name="startup", rich_help_panel=SETTINGS)
app.command(rich_help_panel=SETTINGS)(doctor)

app.add_typer(bin_app, name="bin", rich_help_panel=ACT)

from .temp_cmd import caches_app, temp_app  # noqa: E402

app.add_typer(temp_app, name="temp", rich_help_panel=ACT)
app.add_typer(caches_app, name="caches", rich_help_panel=ACT)

from .system_cmd import system_app  # noqa: E402

app.add_typer(system_app, name="system", rich_help_panel=ACT)
app.registered_commands[0].rich_help_panel = SETTINGS  # info


def run() -> None:
    app()


if __name__ == "__main__":
    run()
