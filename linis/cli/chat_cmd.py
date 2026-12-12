"""``linis chat`` and ``linis do "<task>"`` — talk to a free, local assistant.

The assistant (``core/agent.py``) runs on Ollama on this laptop. It can look
things up, scan, and tick files, and it argues back with evidence. The model itself
can never delete. Requests like "delete CapCut" or "clean" become actions that THIS
terminal carries out only after your answer (y, a choice, or the typed word
``delete`` for anything permanent) — PRD S14, S17, S19. Anything it can't do gets a
reason and an alternative. Slash commands skip the model entirely.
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
  [silver]what is taking space?[/]   [silver]which apps take the most space?[/]   [silver]why can't I delete hello-repo?[/]
Ask it to do things (it asks you first):
  [silver]delete CapCut[/]   [silver]clear Discord cache[/]   [silver]clear temp files[/]   [silver]scan[/]   [silver]undo[/]   [silver]empty CapCut leftovers[/]
  [silver]delete temp files older than 3 days[/]   [silver]clear npm and pip cache[/]   [silver]remove ollama model llama3.1:8b[/]   [silver]prune docker[/]
  [silver]force remove CapCut[/] (only when its own uninstaller failed)
Big hidden files (Windows' own commands; admin prompt):
  [silver]turn off hibernation[/]   [silver]compact wsl[/]   [silver]shrink docker disk[/]   [silver]clean windows update files[/]
Screenshots:
  [silver]analyze my screenshots[/]   [silver]which screenshots can I delete?[/]   [silver]find my gcash screenshot[/]"""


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
    pa = getattr(reply, "pending_action", None)
    if pa is not None:
        _do_action(agent, pa)
    if hasattr(agent, "clear_pending"):
        agent.clear_pending()


def _do_action(agent, pa) -> None:
    """Carry out what the assistant proposed. Every step that changes something asks YOU first."""
    from linis.core import db

    from . import app_removal
    from .main import get_ctx

    ctx = get_ctx()
    conn = getattr(agent, "conn", None) or db.open_db(ctx)
    kind = pa.kind
    try:
        if kind == "remove_app":
            app_removal.remove_app_flow(ctx, conn, pa.app)            # shows the choices; you pick 1/2/3/N
            from linis.core import apps as _apps

            if pa.app and _apps.still_installed(ctx, pa.app):
                console.print(f"[muted]If its uninstaller didn't work, say \"force remove {escape(pa.app)}\".[/]")
        elif kind == "force_remove":
            app_removal.force_flow(ctx, conn, pa.app or "")         # shows the plan; asks y (and typed words)
        elif kind == "clear_cache":
            if _yes(f"Clear {pa.app}'s cache? (it goes to the Recycle Bin)"):
                app_removal.remove_app_flow(ctx, conn, pa.app, mode="cache")
            else:
                console.print("[muted]Cancelled. Nothing changed.[/]")
        elif kind == "empty_leftovers":
            app_removal.empty_leftovers_flow(ctx, conn, pa.app or "")
        elif kind == "open":
            if _yes(pa.summary.rstrip("….") + "?"):
                console.print(f"[silver]{escape(pa.summary)}[/]")
                _open(pa.target)
                console.print("[muted]Opened it for you. Linis itself changed nothing.[/]")
            else:
                console.print("[muted]Cancelled.[/]")
        elif kind == "scan":
            from .scan_cmd import scan

            console.print(f"[silver]{escape(pa.summary or 'Scanning…')}[/]")
            scan(paths=None)
        elif kind == "quick":
            if _yes("Tick the files Linis has proof for (high confidence)? Nothing is deleted yet."):
                from .review_cmd import quick

                quick(no_review=False)
            else:
                console.print("[muted]Cancelled.[/]")
        elif kind == "clean":
            from .clean_cmd import clean

            clean(dry_run=False)            # shows the list and asks y/N itself
        elif kind == "screens_analyze":
            if _yes("Analyze your screenshots now? (read-only, on this laptop; Ctrl+C stops)"):
                from .screens_cmd import analyze_flow

                analyze_flow(ctx, conn)
            else:
                console.print("[muted]Cancelled. Nothing changed.[/]")
        elif kind == "screens_browse":
            from pathlib import Path

            from .browse_cmd import browse

            console.print(f"[silver]{escape(pa.summary or 'Opening linis browse…')}[/]")
            browse(path=Path(pa.target) if pa.target else None)   # you tick; nothing is deleted here
        elif kind == "temp_clean":
            from .temp_cmd import clean_flow

            o = getattr(pa, "options", None) or {}
            console.print(f"[silver]{escape(pa.summary or 'Cleaning old temporary files…')}[/]")
            clean_flow(ctx, conn, days=o.get("days"), destination=o.get("destination"))   # asks y/N itself
        elif kind == "cache_clear":
            from linis.core import dev_caches

            from .temp_cmd import clear_flow

            o = getattr(pa, "options", None) or {}
            tools = [t for t in o.get("tools") or [] if t in dev_caches.TOOLS]
            models = list(o.get("models") or [])
            if not tools:
                console.print("[muted]No cache to clear. Nothing changed.[/]")
            else:
                with console.status("[silver]Looking for developer caches…"):
                    found = dev_caches.find(ctx)
                for tool in tools:
                    mine = None
                    if tool in dev_caches.ITEM_TOOLS:
                        mine = [m for m in models if m.startswith("models--") == (tool == "huggingface")]
                    clear_flow(ctx, conn, tool, docker_all=bool(o.get("docker_all")) and tool == "docker",
                               models=mine, caches_found=found)          # shows the command; asks y/N each
        elif kind == "system_action":
            from .system_cmd import action_flow

            o = getattr(pa, "options", None) or {}
            console.print(f"[silver]{escape(pa.summary or 'Big hidden files…')}[/]")
            action_flow(ctx, conn, str(o.get("key") or ""), str(o.get("action") or ""),
                        dict(o.get("options") or {}))     # shows the command, trade-off and undo; asks y/N itself
        elif kind == "undo":
            from linis.core import cleanup

            bid = cleanup.last_undoable_batch(conn)
            row = conn.execute("SELECT label FROM batches WHERE id = ?", (bid,)).fetchone() if bid else None
            what = f"#{bid}" + (f" ({row['label']})" if row and row["label"] else " (the last clean)") if bid else ""
            if not bid:
                console.print("[muted]Nothing to undo.[/]")
            elif _yes(f"Undo {what} — restore from the Recycle Bin?"):
                from .clean_cmd import undo

                undo(batch=bid)
            else:
                console.print("[muted]Cancelled.[/]")
        else:
            console.print(f"[warn]I don't know how to do {escape(str(kind))} yet. Nothing changed.[/]")
    except typer.Exit:
        pass


def _open(target: str | None) -> None:
    """Open a Settings page (ms-settings:...) or a folder in File Explorer. Never runs programs."""
    if not target:
        return
    import os

    if target.startswith("ms-settings:") or target == "shell:RecycleBinFolder" or os.path.isdir(target):
        os.startfile(target)  # noqa: S606 - Settings URI or a folder only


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


def _ask_streaming(agent, text: str):
    """Ask, showing the answer as it's written; the finished reply is printed by the caller."""
    from rich.live import Live
    from rich.markdown import Markdown
    from rich.spinner import Spinner

    said: list[str] = []
    wait = Spinner("dots", "[silver]thinking (local AI on this laptop)…")
    with Live(wait, console=console, transient=True, refresh_per_second=8) as live:
        def on_token(piece: str) -> None:
            said.append(piece)
            so_far = "".join(said).lstrip()
            if so_far and not so_far.startswith(("{", "<", "```")):
                live.update(Markdown(so_far))

        return agent.ask(text, on_token=on_token)


def _ask(agent, text: str) -> None:
    from rich.markdown import Markdown

    reply = _ask_streaming(agent, text)
    _print_tables(getattr(reply, "tables", None))
    pa = getattr(reply, "pending_action", None)
    if reply.text and not (pa is not None and pa.kind in ("remove_app", "force_remove")
                           and not getattr(pa, "needs_typed_name", False)):   # the removal screen shows the plan itself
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
        "[warn]Nothing is removed without your answer[/] (y, a choice, or typing delete for anything permanent). "
        "Undo works for what's in the Recycle Bin.\n"
        "[muted]Type /help for commands, /exit to leave.[/]",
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
        if text.lower() in ("exit", "quit"):     # typed without the slash, it still means leave
            break
        if text.startswith("/"):
            if getattr(agent, "memory", None) is not None:
                agent.memory.offer = None     # a slash command cancels any open offer (S19)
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
