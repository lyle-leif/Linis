"""``linis browse [PATH]`` — look inside folders, see every file, tick what to clean.

Two panes: folders on the left, files on the right. Ticks are ordinary marks,
so ``linis review`` / ``linis clean`` / ``linis undo`` work on them unchanged
(and ``clean`` re-checks every file again before recycling). Nothing is deleted
on this screen.
"""

from __future__ import annotations

import time
from html import escape
from pathlib import Path

import typer

from linis.core import browser, db

from .files_cmd import _need_scan
from .ui import console, human_size

KEYS = "↑↓ tab →open ←up  space:tick a:all  s:sort /:filter v:peek e:ask AI  r:review c:clean q:quit"


def _age(mtime: float) -> str:
    d = (time.time() - mtime) / 86400
    if d < 1:
        return "today"
    if d < 60:
        return f"{int(d)}d"
    if d < 730:
        return f"{int(d / 30)}mo"
    return f"{int(d / 365)}y"


def _dir_line(e: browser.Entry, width: int) -> str:
    size = human_size(e.size) if e.size is not None else "…"
    mark = "🔒" if not e.selectable else ("●" if e.ticked_inside else " ")
    name = e.name if len(e.name) <= width else e.name[: width - 1] + "…"
    return f"{mark} {escape(size):>9}  {escape(name)}/"


def _file_line(e: browser.Entry, width: int) -> str:
    box = "🔒 " if not e.selectable else ("<b>[x]</b>" if e.ticked else "[ ]")
    name = e.name if len(e.name) <= width else e.name[: width - 1] + "…"
    conf = {"high": " <hi>●</hi>", "medium": " <md>●</md>"}.get(e.confidence or "", "")
    return f"{box} {escape(human_size(e.size)):>9} {_age(e.mtime):>5}  {escape(name)}{conf}"


def run_browser(state: browser.BrowserState) -> str | None:
    """Show the browser. Returns the action chosen on exit ("review", "clean", "explain:<id>") or None."""
    from prompt_toolkit.application import Application
    from prompt_toolkit.application.current import get_app
    from prompt_toolkit.formatted_text import HTML
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.keys import Keys
    from prompt_toolkit.layout import HSplit, Layout, VSplit, Window
    from prompt_toolkit.layout.controls import FormattedTextControl
    from prompt_toolkit.styles import Style

    kb = KeyBindings()
    out: dict[str, str | None] = {"action": None}
    typing = {"on": False}

    def normal(fn):
        def wrapped(e):
            if typing["on"]:
                if len(e.data) == 1 and e.data.isprintable():
                    state.set_filter(state.filt + e.data)  # shortcut letters are just text while filtering
                return
            fn(e)
        return wrapped

    @kb.add("up")
    @kb.add("k")
    @normal
    def _(e):
        state.move(-1)

    @kb.add("down")
    @kb.add("j")
    @normal
    def _(e):
        state.move(1)

    @kb.add("pageup")
    @normal
    def _(e):
        state.move(-10)

    @kb.add("pagedown")
    @normal
    def _(e):
        state.move(10)

    @kb.add("tab")
    @normal
    def _(e):
        state.switch_pane()

    @kb.add("right")
    @kb.add("l")
    @normal
    def _(e):
        if state.focus == "dirs":
            state.open_current()
        else:
            state.load_preview()

    @kb.add("left")
    @kb.add("backspace")
    @kb.add("h")
    def _(e):
        if typing["on"]:
            key = e.key_sequence[0].key
            if key in (Keys.Backspace, Keys.ControlH):
                state.set_filter(state.filt[:-1])
            elif e.data == "h":
                state.set_filter(state.filt + "h")
            return
        state.up()

    @kb.add("enter")
    def _(e):
        if typing["on"]:
            typing["on"] = False
            return
        if state.focus == "dirs":
            state.open_current()
        else:
            state.load_preview()

    @kb.add("space")
    @normal
    def _(e):
        state.toggle()

    @kb.add("a")
    @normal
    def _(e):
        state.tick_all()

    @kb.add("s")
    @normal
    def _(e):
        state.cycle_sort()

    @kb.add("v")
    @normal
    def _(e):
        state.load_preview()

    @kb.add("/")
    @normal
    def _(e):
        typing["on"] = True
        state.message = "type to filter, Enter to keep, Esc to clear"

    @kb.add("e")
    @normal
    def _(e):
        cur = state.current
        if cur is None or cur.is_dir or cur.file_id is None or not cur.selectable:
            state.message = "pick a scanned file you could clean to ask the AI about it"
            return
        out["action"] = f"explain:{cur.file_id}"
        e.app.exit()

    @kb.add("r")
    @normal
    def _(e):
        out["action"] = "review"
        e.app.exit()

    @kb.add("c")
    @normal
    def _(e):
        out["action"] = "clean"
        e.app.exit()

    @kb.add("escape", eager=True)
    def _(e):
        if typing["on"] or state.filt:
            typing["on"] = False
            state.set_filter("")
            state.message = ""
            return
        e.app.exit()

    @kb.add("q")
    @normal
    def _(e):
        e.app.exit()

    @kb.add("c-c")
    def _(e):
        e.app.exit()

    @kb.add(Keys.Any)
    def _(e):
        if typing["on"] and e.data.isprintable():
            state.set_filter(state.filt + e.data)

    def size():
        return get_app().output.get_size()

    def header():
        filt = f"  filter: <hi>{escape(state.filt)}</hi>{'▏' if typing['on'] else ''}" if (state.filt or typing["on"]) else ""
        where = "" if browser.in_scan_roots(state.ctx, state.conn, state.cwd) else "  <md>(view only)</md>"
        return HTML(f"<title>{escape(str(state.cwd))}</title>{where}  <muted>sort: {state.sort}</muted>{filt}")

    def visible_rows():
        return max(4, size().rows - 9)

    def window(lst, cursor):
        n = visible_rows()
        start = max(0, min(cursor - n // 2, len(lst) - n))
        return range(start, min(len(lst), start + n))

    def dirs_pane():
        state.refresh_sizes()
        w = max(10, size().columns * 2 // 5 - 14)
        lines = []
        if not state.dirs:
            lines.append("<muted>(no folders)</muted>")
        for i in window(state.dirs, state.dir_cursor):
            line = _dir_line(state.dirs[i], w)
            if i == state.dir_cursor:
                line = f"<cur>{line}</cur>" if state.focus == "dirs" else f"<dim>{line}</dim>"
            lines.append(line)
        return HTML("\n".join(lines))

    def files_pane():
        w = max(10, size().columns * 3 // 5 - 26)
        lines = []
        if state.preview:
            lines.append("<muted>── peek (read-only) ──</muted>")
            lines += [escape(p) for p in state.preview]
            lines.append("<muted>──────────────────────</muted>")
        if not state.files:
            lines.append("<muted>(no files here)</muted>")
        for i in window(state.files, state.file_cursor):
            line = _file_line(state.files[i], w)
            if i == state.file_cursor:
                line = f"<cur>{line}</cur>" if state.focus == "files" else f"<dim>{line}</dim>"
            lines.append(line)
        return HTML("\n".join(lines))

    def info():
        return HTML(f"<note>{escape(state.info_line())}</note>")

    def footer():
        n, total = browser.picked(state.conn)
        msg = f"  <msg>{escape(state.message)}</msg>" if state.message else ""
        return HTML(f"<total>{n} ticked · {human_size(total)}</total>{msg}\n<keys>{KEYS}</keys>")

    style = Style.from_dict({
        "title": "bold #e4e4e4", "cur": "reverse", "dim": "underline", "note": "#ffaf00",
        "total": "bold #ffffff", "keys": "#8a8a8a", "muted": "#8a8a8a", "msg": "#d0d0d0",
        "hi": "#ffffff bold", "md": "#ffaf00",
    })
    app = Application(
        layout=Layout(HSplit([
            Window(FormattedTextControl(header), height=1),
            Window(height=1, char="─", style="#4e4e4e"),
            VSplit([
                Window(FormattedTextControl(dirs_pane), width=lambda: size().columns * 2 // 5),
                Window(width=1, char="│", style="#4e4e4e"),
                Window(FormattedTextControl(files_pane)),
            ]),
            Window(height=1, char="─", style="#4e4e4e"),
            Window(FormattedTextControl(info), height=2, wrap_lines=True),
            Window(FormattedTextControl(footer), height=2),
        ])),
        key_bindings=kb, style=style, full_screen=True, mouse_support=False,
        refresh_interval=0.5,  # folder sizes arrive in the background
    )
    app.run()
    return out["action"]


def browse(
    path: Path = typer.Argument(None, help="Folder to start in (default: your Downloads)."),
) -> None:
    """Look inside folders, see every file, and tick what to clean (nothing is deleted here)."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    if _need_scan(conn):
        raise typer.Exit(1)
    start = path or ctx.folders.get("Downloads") or ctx.home
    start = Path(start)
    if not start.is_dir():
        console.print(f"[warn]{start} is not a folder.[/]")
        raise typer.Exit(1)

    state = browser.BrowserState(ctx, conn, start)
    try:
        while True:
            action = run_browser(state)
            if action and action.startswith("explain:"):
                from .ai_cmd import explain

                explain(int(action.split(":", 1)[1]), refresh=False)
                console.input("[muted]Press Enter to go back to the browser…[/]")
                state.reload()
                continue
            break
    finally:
        state.close()

    n, total = browser.picked(conn)
    console.print(f"[title]{n} file(s) ticked[/] · {human_size(total)}  [muted](nothing deleted yet)[/]")
    if action == "review":
        from .review_cmd import review

        review(list_=False, check=None, uncheck=None, ai=False)
    elif action == "clean":
        from .clean_cmd import clean

        clean(dry_run=False)
    elif n:
        console.print("[muted]Next:[/] linis review  [muted]then[/]  linis clean")
