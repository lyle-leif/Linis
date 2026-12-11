"""Interactive checklist for ``linis review`` (arrow keys + space, live total).

``ChecklistState`` holds the logic (unit-tested); ``run_checklist`` is the
prompt_toolkit screen around it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .ui import human_size


@dataclass
class Item:
    key: int
    label: str
    size: int
    checked: bool
    note: str = ""


@dataclass
class ChecklistState:
    items: list[Item]
    cursor: int = 0
    original: list[bool] = field(init=False)

    def __post_init__(self) -> None:
        self.original = [i.checked for i in self.items]

    def move(self, delta: int) -> None:
        if self.items:
            self.cursor = max(0, min(len(self.items) - 1, self.cursor + delta))

    def toggle(self) -> None:
        if self.items:
            it = self.items[self.cursor]
            it.checked = not it.checked

    def toggle_all(self) -> None:
        target = not all(i.checked for i in self.items)
        for i in self.items:
            i.checked = target

    @property
    def ticked(self) -> list[Item]:
        return [i for i in self.items if i.checked]

    @property
    def total(self) -> int:
        return sum(i.size for i in self.ticked)

    def changes(self) -> dict[int, bool]:
        return {i.key: i.checked for i, o in zip(self.items, self.original) if i.checked != o}


def run_checklist(items: list[Item], title: str) -> ChecklistState | None:
    """Show the checklist. Returns the final state, or None if cancelled."""
    from prompt_toolkit.application import Application
    from prompt_toolkit.application.current import get_app
    from prompt_toolkit.formatted_text import HTML
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import HSplit, Layout, Window
    from prompt_toolkit.layout.controls import FormattedTextControl
    from prompt_toolkit.styles import Style
    from html import escape

    state = ChecklistState(items)
    kb = KeyBindings()
    result: dict[str, bool] = {"ok": False}

    @kb.add("up")
    @kb.add("k")
    def _(e):
        state.move(-1)

    @kb.add("down")
    @kb.add("j")
    def _(e):
        state.move(1)

    @kb.add("pageup")
    def _(e):
        state.move(-10)

    @kb.add("pagedown")
    def _(e):
        state.move(10)

    @kb.add("space")
    def _(e):
        state.toggle()

    @kb.add("a")
    def _(e):
        state.toggle_all()

    @kb.add("enter")
    def _(e):
        result["ok"] = True
        e.app.exit()

    @kb.add("escape", eager=True)
    @kb.add("q")
    @kb.add("c-c")
    def _(e):
        e.app.exit()

    def body():
        rows = get_app().output.get_size().rows
        visible = max(5, rows - 6)
        start = max(0, min(state.cursor - visible // 2, len(state.items) - visible))
        out = []
        for idx in range(start, min(len(state.items), start + visible)):
            it = state.items[idx]
            box = "<b>[x]</b>" if it.checked else "[ ]"
            line = f"{box} {escape(human_size(it.size)):>9}  {escape(it.label)}"
            if it.note:
                line += f"  <note>{escape(it.note)}</note>"
            out.append(f"<cur>{line}</cur>" if idx == state.cursor else line)
        return HTML("\n".join(out))

    def header():
        return HTML(f"<title>{escape(title)}</title>")

    def footer():
        return HTML(
            f"<total>{len(state.ticked)} of {len(state.items)} ticked · {human_size(state.total)}</total>"
            "   <keys>↑↓ move · space tick · a all · enter save · esc cancel</keys>"
        )

    style = Style.from_dict({
        "title": "bold #e4e4e4", "cur": "reverse", "note": "#ffaf00",
        "total": "bold #ffffff", "keys": "#8a8a8a",
    })
    app = Application(
        layout=Layout(HSplit([
            Window(FormattedTextControl(header), height=1),
            Window(height=1, char="─", style="#4e4e4e"),
            Window(FormattedTextControl(body)),
            Window(height=1, char="─", style="#4e4e4e"),
            Window(FormattedTextControl(footer), height=1),
        ])),
        key_bindings=kb, style=style, full_screen=False, mouse_support=False,
    )
    app.run()
    return state if result["ok"] else None
