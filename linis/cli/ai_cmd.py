"""``linis explain`` and the AI notes used by ``linis review --ai``."""

from __future__ import annotations

import typer
from rich.markup import escape
from rich.panel import Panel

from linis.core import ai_summary, db, summarize

from .files_cmd import _rel
from .ui import console

VERDICT_STYLE = {"keep": "ok", "probably safe to delete": "silver", "unsure": "warn"}
DISCLAIMER = "AI advice only — it never ticks, unticks or deletes anything."


def verdict_text(r: ai_summary.AIResult) -> str:
    return f"[{VERDICT_STYLE.get(r.verdict, 'silver')}]{escape(r.verdict)}[/]"


def ai_notes(ctx, conn, file_ids: list[int]) -> dict[int, str]:
    """Plain-text AI note per file for the review list. Stops early if Ollama is unavailable."""
    notes: dict[int, str] = {}
    with console.status("[silver]Asking the local AI…") as st:
        for n, fid in enumerate(file_ids, 1):
            name = conn.execute("SELECT name FROM files WHERE id = ?", (fid,)).fetchone()["name"]
            st.update(f"[silver]Asking the local AI {n}/{len(file_ids)} · {escape(name)}")
            try:
                r = ai_summary.explain(ctx, conn, fid)
            except ai_summary.AIRefused:
                notes[fid] = "AI: not read (protected)"
                continue
            except ai_summary.AIError as e:
                console.print(f"[warn]AI summaries unavailable: {escape(str(e))}[/] [muted]Showing facts only.[/]")
                break
            notes[fid] = f"AI: {r.verdict} — {r.summary}"
    return notes


def explain(
    file_id: int = typer.Argument(..., help="File ID from linis files"),
    refresh: bool = typer.Option(False, "--refresh", help="Ask again instead of using the saved answer."),
) -> None:
    """Ask a local AI (Ollama) what a file is for. Advice only; runs on this laptop."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    row = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    if row is None:
        console.print(f"[warn]No file with ID {file_id}.[/] IDs come from linis files.")
        raise typer.Exit(1)
    console.print(f"[path]{escape(_rel(row['path'], ctx))}[/]")
    console.print(f"[muted]{escape(summarize.facts_line(row))}[/]")
    try:
        with console.status(f"[silver]Asking {escape(db.get_setting(conn, 'ollama_model'))} (local)…"):
            r = ai_summary.explain(ctx, conn, file_id, refresh=refresh)
    except ai_summary.AIRefused as e:
        console.print(f"[warn]🔒 Not sent to the AI:[/] {escape(str(e))}")
        raise typer.Exit(1)
    except ai_summary.AIError as e:
        console.print(f"[warn]{escape(str(e))}[/]")
        raise typer.Exit(1)
    body = (f"{escape(r.summary)}\n\n[muted]verdict[/]  {verdict_text(r)}"
            + (f"\n[muted]why[/]      {escape(r.reason)}" if r.reason else ""))
    console.print(Panel(body, title=f"[muted]AI · {escape(r.model)}{' · saved answer' if r.cached else ''}[/]",
                        title_align="left", border_style="grey30"))
    console.print(f"[muted]{DISCLAIMER} Linis decides only by evidence (linis show {file_id}).[/]")
