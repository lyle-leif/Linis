"""``linis status``, ``linis files``, ``linis dupes``, ``linis show``"""

from __future__ import annotations

import os
import shutil
import time
from collections import defaultdict
from pathlib import Path
from typing import Optional

import typer
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from linis.core import classifier, db, evidence, project_guard, recyclebin, safety, summarize
from linis.core.config import is_within

from .ui import console, human_size

CONF_STYLE = {"high": "bold bright_white", "medium": "silver", "low": "grey50"}
CONF_DOT = {"high": "●●●", "medium": "●●○", "low": "●○○"}


def _need_scan(conn) -> bool:
    if conn.execute("SELECT 1 FROM scans WHERE status = 'done' LIMIT 1").fetchone():
        return False
    console.print("[warn]No scan yet.[/] Run [title]linis scan[/] first.")
    return True


def _rel(path: str, ctx) -> str:
    p = Path(path)
    for name in ("Downloads", "Desktop", "Documents", "Pictures", "Videos"):
        f = ctx.folders.get(name)
        if f is not None and is_within(p, f):
            return str(Path(name) / p.relative_to(f))
    try:
        return str(p.relative_to(ctx.home))
    except ValueError:
        return str(p)


def _folder_filter(where: str | None, ctx) -> Path | None:
    if not where:
        return None
    key = where.strip().lower()
    for name, path in ctx.folders.items():
        if name.lower() == key:
            return path
    p = Path(where)
    if p.is_dir():
        return p.resolve()
    console.print(f"[warn]Unknown folder {where!r}.[/] Use downloads, desktop, documents, pictures, videos or a path.")
    raise typer.Exit(2)


# --------------------------------------------------------------------------- #
# status
# --------------------------------------------------------------------------- #
def status() -> None:
    """Dashboard: disk usage, what can be cleaned, protected projects."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)

    du = shutil.disk_usage(ctx.system_drive + "\\")
    used_pct = du.used / du.total
    width = 40
    filled = round(used_pct * width)
    bar = Text("█" * filled, style="silver") + Text("░" * (width - filled), style="grey30")

    sugg = evidence.load(conn, min_confidence="low")
    by_conf = defaultdict(lambda: [0, 0])
    for s in sugg:
        by_conf[s["confidence"]][0] += 1
        by_conf[s["confidence"]][1] += s["size"]
    marked = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(f.size),0) FROM marks m JOIN files f ON f.id = m.file_id WHERE m.checked = 1"
    ).fetchone()
    projects = project_guard.load(conn)
    git = [p for p in projects if p.kind == "git"]
    attention = [p for p in projects if p.needs_attention]
    last = conn.execute("SELECT finished_at, files_seen FROM scans WHERE status='done' ORDER BY id DESC LIMIT 1").fetchone()

    lines = Text()
    lines.append(f"Drive {ctx.system_drive}  ", style="muted")
    lines.append_text(bar)
    lines.append(f"  {human_size(du.used)} of {human_size(du.total)} used · {human_size(du.free)} free\n\n", style="silver")
    hi = by_conf["high"][1]
    med = by_conf["medium"][1]
    lines.append(f"{human_size(hi)}", style="title")
    lines.append(" can be cleaned with high confidence", style="silver")
    lines.append(f"  ({by_conf['high'][0]} files)\n", style="muted")
    lines.append(f"{human_size(med)}", style="silver")
    lines.append(f" more to review  ({by_conf['medium'][0]} files, medium confidence)\n", style="muted")
    if by_conf["low"][0]:
        lines.append(f"{human_size(by_conf['low'][1])} in {by_conf['low'][0]} big old files", style="muted")
        lines.append("  (see linis files --all)\n", style="muted")
    lines.append("\n")
    lines.append(f"🔒 {len(projects)} protected projects", style="title")
    lines.append(f"  ({len(git)} git, {len(projects) - len(git)} without git)", style="muted")
    if attention:
        lines.append(f"  ⚠ {len(attention)} need attention", style="warn")
    lines.append("\n")
    if marked[0]:
        lines.append(f"🗑  {marked[0]} files marked ({human_size(marked[1])}) — ", style="silver")
        lines.append("linis review\n", style="title")
    if last:
        ago = int((time.time() - last["finished_at"]) // 60)
        lines.append(f"\nLast scan: {ago} min ago · {last['files_seen']:,} files", style="muted")
    else:
        lines.append("\nNo scan yet — run linis scan", style="warn")
    console.print(Panel(lines, title="[title]Linis[/]", title_align="left", border_style="grey35", padding=(1, 2)))

    ss = recyclebin.storage_sense()
    if ss.empties_bin:
        console.print(f"[warn]⚠ Storage Sense empties the Recycle Bin after {ss.recycle_days} days — "
                      "Undo only works until then.[/]")
    if sugg:
        console.print("[muted]Next:[/] linis quick [muted](pre-ticks high-confidence items for review)[/]")


# --------------------------------------------------------------------------- #
# files
# --------------------------------------------------------------------------- #
def files(
    type_: Optional[str] = typer.Option(None, "--type", "-t", help="installer, archive, document, image, screenshot, video, audio, code, junk, duplicate"),
    where: Optional[str] = typer.Option(None, "--in", help="downloads, desktop, documents, pictures, videos or a path"),
    sort: str = typer.Option("smart", "--sort", help="smart | size | age | name"),
    all_: bool = typer.Option(False, "--all", help="Include low-confidence suggestions."),
    every: bool = typer.Option(False, "--every", help="List every indexed file, not just cleanup suggestions."),
    limit: int = typer.Option(60, "--limit", "-n"),
) -> None:
    """Cleanup suggestions with an ID, confidence and a one-line summary."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    if _need_scan(conn):
        raise typer.Exit(1)
    folder = _folder_filter(where, ctx)
    marked = {r["file_id"] for r in conn.execute("SELECT file_id FROM marks")}

    if every:
        rows = [dict(r) for r in conn.execute("SELECT * FROM files")]
        sugg = {s["file_id"]: s for s in evidence.load(conn, min_confidence="low")}
        items = []
        for r in rows:
            s = sugg.get(r["id"])
            items.append({**r, "file_id": r["id"], "confidence": s["confidence"] if s else None,
                          "kind": s["kind"] if s else None, "reasons": s["reasons"] if s else [],
                          "summary": s["summary"] if s else summarize.facts_line(r)})
    else:
        items = evidence.load(conn, min_confidence="low" if all_ else "medium")

    if type_:
        t = type_.lower()
        items = [i for i in items if (i.get("kind") == "duplicate" if t == "duplicate" else i["label"] == t)]
    if folder is not None:
        items = [i for i in items if is_within(Path(i["path"]), folder)]
    if sort == "size":
        items.sort(key=lambda i: -i["size"])
    elif sort == "age":
        items.sort(key=lambda i: i["mtime_ns"])
    elif sort == "name":
        items.sort(key=lambda i: i["name"].lower())

    total = sum(i["size"] for i in items)
    title = "All files" if every else "Cleanup suggestions"
    t = Table(title=f"[title]{title}[/] [muted]· {len(items)} files · {human_size(total)}[/]",
              title_justify="left", header_style="muted", border_style="grey30", expand=True)
    t.add_column("ID", style="id", justify="right", no_wrap=True)
    t.add_column("Conf", no_wrap=True)
    t.add_column("File", style="path", overflow="fold", ratio=3)
    t.add_column("Size", justify="right", no_wrap=True)
    t.add_column("What it is · why", style="muted", overflow="fold", ratio=4)
    for i in items[:limit]:
        conf = i.get("confidence")
        mark = " [danger]✓[/]" if i["file_id"] in marked else ""
        why = escape(i["summary"]) + (f"\n[silver]{escape(i['reasons'][0])}[/]" if i.get("reasons") else "")
        t.add_row(str(i["file_id"]) + mark,
                  f"[{CONF_STYLE[conf]}]{CONF_DOT[conf]}[/]" if conf else "",
                  escape(_rel(i["path"], ctx)), human_size(i["size"]), why)
    console.print(t)
    if len(items) > limit:
        console.print(f"[muted]… {len(items) - limit} more. Use --limit or filters (--type, --in).[/]")
    console.print("[muted]●●● high  ●●○ medium  ●○○ low · Details:[/] linis show <id>  [muted]· Mark:[/] linis mark <id>")


# --------------------------------------------------------------------------- #
# dupes
# --------------------------------------------------------------------------- #
def dupes() -> None:
    """Groups of identical files. ★ = the copy Linis suggests keeping."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    if _need_scan(conn):
        raise typer.Exit(1)
    rows = conn.execute(
        """SELECT f.*, s.confidence FROM files f LEFT JOIN suggestions s ON s.file_id = f.id
           WHERE f.full_hash IN (SELECT full_hash FROM files WHERE full_hash IS NOT NULL AND cloud_only = 0
                                 GROUP BY full_hash HAVING COUNT(*) > 1)
           ORDER BY f.size DESC"""
    ).fetchall()
    groups: dict[str, list] = defaultdict(list)
    for r in rows:
        groups[r["full_hash"]].append(r)
    if not groups:
        console.print("[ok]No duplicate files found.[/]")
        return
    wasted = 0
    for h, g in sorted(groups.items(), key=lambda kv: -kv[1][0]["size"] * (len(kv[1]) - 1)):
        g = sorted(g, key=lambda f: (classifier.folder_rank(f["path"], ctx), f["ctime_ns"], len(f["name"])))
        wasted += g[0]["size"] * (len(g) - 1)
        console.print(f"[title]{escape(g[0]['name'])}[/] [muted]· {human_size(g[0]['size'])} × {len(g)} copies[/]")
        for i, f in enumerate(g):
            star = "[title]★ keep[/]  " if i == 0 else ("[silver]suggest[/] " if f["confidence"] else "[muted]—[/]       ")
            console.print(f"   {star} [id]{f['id']:>5}[/]  [path]{escape(_rel(f['path'], ctx))}[/]")
    console.print(f"\n[muted]{len(groups)} groups · {human_size(wasted)} taken by extra copies. "
                  "'—' = a copy Linis won't suggest (recent, Documents, important name...).[/]")


# --------------------------------------------------------------------------- #
# show
# --------------------------------------------------------------------------- #
def show(
    file_id: int = typer.Argument(..., help="File ID from linis files"),
    open_: bool = typer.Option(False, "--open", help="Open it in its default app."),
) -> None:
    """Everything Linis knows about one file, plus a safe preview."""
    from .main import get_ctx

    ctx = get_ctx()
    conn = db.open_db(ctx)
    row = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    if row is None:
        console.print(f"[warn]No file with ID {file_id}.[/] IDs come from linis files.")
        raise typer.Exit(1)
    s = conn.execute("SELECT * FROM suggestions WHERE file_id = ?", (file_id,)).fetchone()
    v = safety.check_path(row["path"], ctx, roots=safety.scan_roots(ctx, conn),
                          recent_days=db.get_setting(conn, "recent_days"))

    t = Table(show_header=False, box=None, pad_edge=False)
    t.add_column(style="muted", no_wrap=True)
    t.add_column()
    t.add_row("file", f"[path]{escape(row['path'])}[/]")
    t.add_row("what", escape(summarize.facts_line(row)))
    if s is not None:
        import json

        t.add_row("suggestion", f"[{CONF_STYLE[s['confidence']]}]{CONF_DOT[s['confidence']]} {s['confidence']}[/]  {escape(s['summary'])}")
        for reason in json.loads(s["reasons"]):
            t.add_row("", f"[silver]· {escape(reason)}[/]")
    else:
        t.add_row("suggestion", "[muted]not suggested for cleanup[/]")
    if v.blocked:
        for b in v.blocked:
            t.add_row("protected", f"[warn]🔒 {escape(b)}[/]")
    for w in v.warnings:
        t.add_row("note", f"[warn]⚠ {escape(w)}[/]")
    console.print(t)

    p = summarize.peek(row["path"], row["label"] or "other", cloud_only=bool(row["cloud_only"]))
    console.print(Panel(escape("\n".join(p.lines)), title="[muted]preview[/]", title_align="left", border_style="grey30"))

    if open_:
        if row["cloud_only"]:
            console.print("[warn]Cloud-only file: opening it will download it from OneDrive.[/]")
        os.startfile(row["path"])  # noqa: S606 — user explicitly asked
