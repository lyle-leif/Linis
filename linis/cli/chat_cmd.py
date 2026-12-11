"""``linis chat`` and ``linis do "<task>"`` — talk to a free, local assistant.

The assistant (``core/agent.py``) runs on Ollama on this laptop. It can look
things up, scan, and tick files, and it argues back with evidence. It can NEVER
delete: when it wants to clean, this terminal shows the normal ``linis clean``
list and *you* press y (PRD S14). Slash commands skip the model entirely.
"""

from __future__ import annotations

import typer
from rich.markup import escape
from rich.panel import Panel

from linis.core import db

from .ui import console

HELP = """[title]Slash commands[/] (work even without the AI):
  /status  /scan  /quick  /browse  /review  /clean  /undo  /storage  /help  /exit
Anything else is sent to the assistant. Examples:
  [silver]what is taking space?[/]   [silver]clean my downloads[/]   [silver]why can't I delete hello-repo?[/]"""


def _yes(question: str) -> bool:
    try:
        return console.input(f"[warn]{question}[/] [y/N] ").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


def _slash(cmd: str) -> bool:
    """Run a slash command. Returns False when the user wants to leave."""
    from . import browse_cmd, clean_cmd, files_cmd, review_cmd, scan_cmd, storage_cmd

    name = cmd.strip().split()[0].lower()
    try:
        if name in ("/exit", "/quit", "/q"):
            return False
        if name == "/help":
            console.print(HELP)
        elif name == "/status":
            files_cmd.status()
        elif name == "/scan":
            scan_cmd.scan(paths=None)
        elif name == "/quick":
            review_cmd.quick(no_review=False)
        elif name == "/browse":
            browse_cmd.browse(path=None)
        elif name == "/review":
            review_cmd.review(list_=False, check=None, uncheck=None, ai=False)
        elif name == "/clean":
            clean_cmd.clean(dry_run=False)
        elif name == "/undo":
            clean_cmd.undo(batch=None)
        elif name == "/storage":
            storage_cmd.storage_cmd(refresh=False, top=8, in_=None)
        else:
            console.print(f"[warn]Unknown command {escape(name)}.[/] Type /help.")
    except typer.Exit:
        pass
    return True


def _handle_reply(agent, reply) -> None:
    """Show what the assistant did, and ask YOU about anything it isn't allowed to decide."""
    if reply.tool_calls:
        names = ", ".join(dict.fromkeys(c["name"] if isinstance(c, dict) else str(c) for c in reply.tool_calls))
        console.print(f"[muted]  (used: {escape(names)})[/]")
    for item in reply.pending_overrides or []:
        fid = item.get("id") if isinstance(item, dict) else item
        name = item.get("name", f"file {fid}") if isinstance(item, dict) else f"file {fid}"
        evidence = item.get("evidence", []) if isinstance(item, dict) else []
        console.print(f"[warn]The assistant thinks you should keep[/] [path]{escape(str(name))}[/]:")
        for ev in evidence:
            console.print(f"   [muted]· {escape(str(ev))}[/]")
        if _yes(f"Tick {name} anyway?"):
            agent.confirm_override([fid])
            console.print(f"[ok]✓ ticked[/] {escape(str(name))} [muted](still only goes to the Recycle Bin after linis clean)[/]")
        else:
            if hasattr(agent, "decline_override"):
                agent.decline_override([fid])
            console.print("[muted]Kept. Nothing changed.[/]")
    if reply.pending_clean:
        from .clean_cmd import clean

        console.print("[muted]The assistant asked to clean. You decide:[/]")
        try:
            clean(dry_run=False)   # shows the list and asks y/N itself; the model never answers it
        except typer.Exit:
            pass
    if reply.pending_undo:
        batch = reply.pending_undo if isinstance(reply.pending_undo, int) and reply.pending_undo is not True else None
        if _yes(f"Undo clean {'#' + str(batch) if batch else 'the last clean'} (restore from the Recycle Bin)?"):
            from .clean_cmd import undo

            try:
                undo(batch=batch)
            except typer.Exit:
                pass
    if hasattr(agent, "clear_pending"):
        agent.clear_pending()


def _print_tables(tables) -> None:
    from rich.table import Table
    from rich.text import Text

    for tb in tables or []:
        t = Table(title=f"[title]{escape(tb.title)}[/]", title_justify="left", header_style="muted",
                  border_style="grey30", show_lines=False, expand=True)
        for k, col in enumerate(tb.columns):
            if k == 0:
                t.add_column(col, justify="right", no_wrap=True, width=10)
            else:
                t.add_column(col, overflow="fold", style="path" if col in ("Folder", "File", "Name") else None)
        for row in tb.rows:
            t.add_row(*[Text(str(c)) for c in row])   # plain text: no markup, no escaping
        if not tb.rows:
            t.add_row(*["—"] + [""] * (len(tb.columns) - 1))
        console.print(t)


def _ask(agent, text: str) -> None:
    from rich.markdown import Markdown

    with console.status("[silver]thinking (local AI on this laptop)…"):
        reply = agent.ask(text)
    _print_tables(getattr(reply, "tables", None))
    if reply.text:
        console.print("[title]Linis[/]")
        console.print(Markdown(reply.text))
    _handle_reply(agent, reply)


def _make_agent(ctx, conn):
    from linis.core import agent

    return agent.Agent(ctx, conn)


def chat() -> None:
    """Chat with a free local assistant about your files. It can scan and tick files; you always press y to clean."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    from linis.core import llm

    setting = db.get_setting(conn, "ollama_model")
    try:
        model = llm.resolve_model(db.get_setting(conn, "ollama_url"), setting)
    except llm.LLMError:
        model = setting
    console.print(Panel(
        f"[title]Linis assistant[/] · model [silver]{escape(str(model))}[/] · runs on this laptop, free, nothing is uploaded\n"
        "It can look, scan and tick files, and it will argue with you if something looks important.\n"
        "[warn]It can never delete.[/] Cleaning always shows you the list and waits for your y. Undo works.\n"
        "[muted]Type /help for commands, /exit to leave.[/]"
        + ("\n[muted]Tip: for smarter answers run[/] ollama pull qwen2.5:7b" if model == "qwen2.5:3b" else ""),
        border_style="grey30"))
    agent = _make_agent(ctx, conn)
    while True:
        try:
            text = console.input("[bold]you ›[/] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print()
            break
        if not text:
            continue
        if text.startswith("/"):
            if not _slash(text):
                break
            continue
        _ask(agent, text)


def do(task: str = typer.Argument(..., help='What to do, e.g. "clean my downloads".')) -> None:
    """Give the assistant one job (scan, pick, explain). You still confirm any cleaning with y."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    agent = _make_agent(ctx, conn)
    _ask(agent, task)
