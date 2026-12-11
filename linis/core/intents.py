"""Answer the most common chat questions with code, not the model.

A small model picks tools badly and invents numbers in tables. For the questions
people ask most ("what eats my storage?", "what's inside that?", "is it safe to
delete?", "show me all"), Linis already knows the answer exactly. This router
recognises them, computes the answer from Linis's own data, and returns a real
table plus plain text. The model is only used for everything else.

Everything here is read-only.
"""

from __future__ import annotations

import os
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import safety, storage, summarize
from .config import Context, is_within


@dataclass
class Table:
    title: str
    columns: list[str]
    rows: list[list[str]]


@dataclass
class IntentResult:
    name: str
    text: str
    tables: list[Table] = field(default_factory=list)
    topic: str | None = None          # path the conversation is now about
    show_all: bool = False


@dataclass
class Memory:
    """What the conversation is about (kept by the Agent between turns)."""
    topic: str | None = None
    last_intent: str | None = None
    last_target: str | None = None
    last_files: list[int] = field(default_factory=list)
    offer: Any = None                 # actions.Pending offered last turn ("say 'yes' and I'll do it")
    last_reason: str | None = None    # why the last code-side action/feedback answered the way it did
    last_reason_turn: int = -1        # the agent turn that set last_reason


def _size(n: int | None) -> str:
    return summarize.size_text(int(n or 0))


def _words(text: str) -> str:
    return " " + re.sub(r"[^a-z0-9.:\\/ _-]+", " ", text.lower()) + " "


SPACE = re.compile(r"\b(biggest|largest|big|bigger|large|huge|eat\w*|tak\w*|hog\w*|us\w* up|storage|space|disk|full|heav\w*)\b")
FOLDER = re.compile(r"\b(folders?|director\w*|dirs?)\b")
FILE = re.compile(r"\bfiles?\b")
INSIDE = re.compile(r"\b(inside|contents?|contain\w*|what'?s in|what is in|whats in|in it|in there|everything in|"
                    r"look in|open|show me what)\b")
SAFE = re.compile(r"\b(safe|delete|remove|erase|get rid|clean (it|that|this)|should i|can i delete)\b")
CLEANABLE = re.compile(r"\b(what can i (safely )?(clean|delete|remove)|suggest\w*|junk|clean up|free up)\b")
ALL = re.compile(r"\b(all|everything|every|more|rest|full list|not only|not just)\b")
# Words pointing back at the last thing we talked about ("inside of that", "is it safe", "that folder").
THAT = re.compile(r"\b(of|in|inside|about|delete|remove|clean|open|is|into|with) (that|it|this|those|them)\b|"
                  r"\b(that|this) (file|folder|one|thing|place)\b|\bin there\b")
GENERIC = {"storage", "folder", "folders", "file", "files", "table", "laptop", "space", "disk", "data", "all",
           "biggest", "show", "inside", "computer", "pc", "programs", "apps", "cache", "system", "local",
           "roaming", "users", "user", "documents and settings", "default"}


# --------------------------------------------------------------------------- #
# Finding what the user is talking about
# --------------------------------------------------------------------------- #
def _known_folders(ctx: Context, report: storage.StorageReport | None, conn=None) -> dict[str, str]:
    """lower-case name -> path, for folders the user may mention by name."""
    names: dict[str, str] = {}
    if conn is not None:  # protected projects, by folder name ("why can't I delete hello-repo?")
        try:
            for r in conn.execute("SELECT path FROM repos"):
                names.setdefault(Path(r["path"]).name.lower(), r["path"])
        except sqlite3.Error:
            pass
    if report is not None:
        for sec in report.sections:
            for e in sec.entries:
                names.setdefault(Path(e.path).name.lower(), e.path)
    for name, p in ctx.folders.items():
        names[name.lower()] = str(p)
    local = ctx.home / "AppData" / "Local"
    names.setdefault("temp", str(local / "Temp"))
    names.setdefault("appdata", str(ctx.home / "AppData"))
    for p in (ctx.home, local, ctx.home / "AppData" / "Roaming"):
        try:
            for e in os.scandir(p):
                if e.is_dir(follow_symlinks=False):
                    names.setdefault(e.name.lower(), e.path)
        except OSError:
            pass
    return names


def find_target(ctx: Context, text: str, report: storage.StorageReport | None, conn=None) -> str | None:
    """A path written in the text, or a folder named in it."""
    m = re.search(r'([a-zA-Z]:\\[^"\n?*<>|]+)', text)
    if m:
        p = m.group(1).strip().rstrip(".")
        if Path(p).exists():
            return p
    w = _words(text)
    best = None
    for name, path in _known_folders(ctx, report, conn).items():
        if name in GENERIC:
            continue
        if len(name) >= 3 and re.search(r"(?<![a-z0-9])" + re.escape(name) + r"(?![a-z0-9])", w):
            if best is None or len(name) > len(best[0]):
                best = (name, path)
    return best[1] if best else None


def _biggest_leaf(report: storage.StorageReport) -> str | None:
    """The biggest folder that isn't just a container of other listed folders (e.g. Temp, not Users)."""
    entries = [e for s in report.sections for e in s.entries]
    paths = {os.path.normcase(e.path) for e in entries}
    leaves = [e for e in entries
              if not any(p != os.path.normcase(e.path) and p.startswith(os.path.normcase(e.path) + os.sep)
                         for p in paths)]
    leaves.sort(key=lambda e: -e.size)
    return leaves[0].path if leaves else None


# --------------------------------------------------------------------------- #
# The answers
# --------------------------------------------------------------------------- #
def biggest_folders(ctx: Context, report: storage.StorageReport | None, show_all: bool = False) -> IntentResult:
    if report is None:
        return IntentResult("biggest_folders", "I haven't measured the drive yet. Run  linis storage  (about 2 "
                                               "minutes, read-only) and ask me again.")
    tables = []
    sections = report.sections if show_all else report.sections[:3]
    n = 40 if show_all else 8
    for sec in sections:
        rows = [[_size(e.size), e.path, e.hint or ""] for e in sec.entries[:n]]
        tables.append(Table(f"{sec.title} · {_size(sec.total)}", ["Size", "Folder", "What to know"], rows))
    leaf = _biggest_leaf(report)
    text = []
    if report.drive_total:
        text.append(f"Your drive: {_size(report.drive_used)} used of {_size(report.drive_total)} "
                    f"({_size(report.drive_total - report.drive_used)} free).")
    if leaf:
        size = next(e.size for s in report.sections for e in s.entries if e.path == leaf)
        text.append(f"The single biggest folder is {leaf} ({_size(size)}).")
        if report.temp and os.path.normcase(leaf).endswith(os.path.normcase(os.sep + "Temp")):
            text.append(f"{_size(report.temp.old_bytes)} of it hasn't changed in over 30 days.")
    if not show_all:
        text.append("Say \"show all\" to see every section, or \"what's inside Temp\" (any folder name) to look in one.")
    return IntentResult("biggest_folders", " ".join(text), tables, topic=leaf, show_all=show_all)


def biggest_files(ctx: Context, conn: sqlite3.Connection, report: storage.StorageReport | None,
                  show_all: bool = False) -> IntentResult:
    n = 40 if show_all else 10
    rows = conn.execute("SELECT f.id, f.path, f.size, f.label, s.confidence FROM files f "
                        "LEFT JOIN suggestions s ON s.file_id = f.id ORDER BY f.size DESC LIMIT ?", (n,)).fetchall()
    table = Table("Biggest files in your folders (Downloads, Desktop, Documents, Pictures, Videos)",
                  ["Size", "ID", "File", "Type", "Linis suggests"],
                  [[_size(r["size"]), str(r["id"]), r["path"], r["label"] or "",
                    r["confidence"] or "no"] for r in rows])
    text = ["These are single files in the folders Linis cleans."]
    leaf = _biggest_leaf(report) if report else None
    if leaf:
        size = next(e.size for s in report.sections for e in s.entries if e.path == leaf)
        text.append(f"But most of your space is in folders, not single files: the biggest is {leaf} "
                    f"({_size(size)}). Say \"biggest folders\" to see them.")
    return IntentResult("biggest_files", " ".join(text), [table], topic=leaf or (rows[0]["path"] if rows else None),
                        show_all=show_all)


def _contents_rows(path: str, ctx: Context, conn, show_all: bool) -> tuple[list[list[str]], int]:
    from . import contents

    items = contents.list_with_summaries(path, ctx=ctx, conn=conn, limit=None if show_all else 25)
    rows = [[_size(i.size), i.name + ("\\" if i.is_dir else ""), i.summary or "", i.can_clean or ""] for i in items]
    return rows, len(items)


def _owning_app(ctx: Context, p: Path):
    """(app, 'data' | 'program folder', size) if ``p`` is (inside) an installed app's folder.
    Uses the cached apps report only (never rebuilds it here)."""
    from . import apps

    try:
        rep = apps.load(ctx)
    except Exception:
        return None
    if rep is None:
        return None
    np_ = os.path.normcase(os.path.normpath(str(p)))

    def inside(folder: str) -> bool:
        nf = os.path.normcase(os.path.normpath(folder))
        return np_ == nf or np_.startswith(nf.rstrip("\\/") + os.sep)

    for a in rep.apps:
        if a.protected and "Windows" in a.protected:
            continue
        for folder, size in a.data:
            if inside(folder):
                return a, "data", size if os.path.normcase(os.path.normpath(folder)) == np_ else storage.measure(str(p))[0]
        loc = a.install_location
        if loc and len(Path(loc).parts) > 2 and inside(loc):
            same = os.path.normcase(os.path.normpath(loc)) == np_
            return a, "program folder", a.install_size if same else storage.measure(str(p))[0]
    return None


def _verdict(ctx: Context, conn, path: str) -> list[str]:
    """Plain-words answer to 'is it safe to delete this?'."""
    p = Path(path)
    lines: list[str] = []
    in_roots = any(is_within(p, r) for r in safety.scan_roots(ctx, conn))
    repo = safety.find_repo(p) if p.exists() else None
    hint = storage.hint_for(str(p))
    is_temp = p.name.lower() == "temp" and p.parent.name.lower() == "local"
    if repo is not None:
        lines.append(f"No. {repo.name} is a code project (it has a .git folder), and Linis always protects "
                     "projects: nothing inside can be ticked or deleted, so your code and git history are safe. "
                     "See them with  linis projects .")
    elif is_temp:
        lines += [
            "Don't delete the Temp folder itself: Windows and your apps write there all the time.",
            "Deleting the OLD files inside it is safe. Use Windows' own cleaner: Settings > System > Storage > "
            "Temporary files. It skips files that are still in use, so nothing breaks.",
            "Linis doesn't clean AppData itself, so it can never break an app's settings.",
        ]
    elif p.is_dir() and not in_roots and (owner := _owning_app(ctx, p)) is not None:
        app, kind, size = owner
        lines.append(f"This is {app.name}'s {kind} ({_size(size)}). Say 'delete {app.name}' to remove the app "
                     f"and its data, or 'clear {app.name} cache' to keep the app.")
    elif p.is_dir() and not in_roots:
        lines.append("Linis doesn't clean this folder (it's outside your personal folders), so apps keep working.")
        if hint:
            lines.append(hint)
        else:
            lines.append("It belongs to a program or to Windows. Remove it by uninstalling the app in "
                         "Settings > Apps, or with the app's own 'clear cache' option.")
    elif p.is_file():
        v = safety.check_path(str(p), ctx, roots=safety.scan_roots(ctx, conn))
        row = conn.execute("SELECT id FROM files WHERE path = ?", (str(p),)).fetchone()
        sug = conn.execute("SELECT confidence, summary FROM suggestions WHERE file_id = ?",
                           (row["id"],)).fetchone() if row else None
        if v.blocked:
            lines.append("No: Linis protects it — " + "; ".join(v.blocked))
        elif sug and sug["confidence"] in ("high", "medium"):
            lines.append(f"Probably yes — Linis suggests it ({sug['confidence']} confidence): {sug['summary']}. "
                         "It goes to the Recycle Bin, so you can undo.")
        else:
            lines.append("Linis has no proof it's unneeded, so it won't pick it for you. You can still tick it "
                         "yourself; it goes to the Recycle Bin and can be undone.")
        if v.warnings:
            lines.append("Careful: " + "; ".join(v.warnings))
    else:
        lines.append("Linis can clean files in here: tick them in  linis browse  or let me pick the proven junk "
                     "(\"what can I clean?\"). Everything goes to the Recycle Bin and can be undone.")
    return lines


def folder_contents(ctx: Context, conn, path: str, show_all: bool = False, ask_safe: bool = False) -> IntentResult:
    p = Path(path)
    if not p.exists():
        return IntentResult("folder_contents", f"I can't find {path}.")
    if p.is_file():
        from . import contents

        s = contents.summarize_file(str(p), ctx=ctx, conn=conn)
        text = [f"{p} is a file ({_size(s.size)}): {s.summary}"]
        if ask_safe:
            text += _verdict(ctx, conn, str(p))
        return IntentResult("folder_contents", " ".join(text), topic=str(p))
    rows, n = _contents_rows(str(p), ctx, conn, show_all)
    from . import contents

    head = contents.summarize_folder(str(p), ctx=ctx)
    text = [f"{p} is a folder ({_size(head.size)}, {head.files:,} files): {head.summary}"]
    if ask_safe:
        text += _verdict(ctx, conn, str(p))
    if not show_all and n >= 25:
        text.append("Say \"show all\" to list everything.")
    return IntentResult("folder_contents", " ".join(text),
                        [Table(f"Inside {p}", ["Size", "Name", "What's inside", "Can Linis clean it?"], rows)],
                        topic=str(p), show_all=show_all)


def is_it_safe(ctx: Context, conn, path: str) -> IntentResult:
    return IntentResult("is_it_safe", " ".join(_verdict(ctx, conn, path)), topic=path)


APPS = re.compile(r"\b(apps?|programs?|software|applications?|games?)\b")


def _apps_report(ctx: Context):
    from . import apps

    rep = apps.load(ctx)
    if rep is None:
        rep = apps.build_report(ctx)
        apps.save(ctx, rep)
    return rep


def biggest_apps(ctx: Context, show_all: bool = False) -> IntentResult:
    rep = _apps_report(ctx)
    shown = [a for a in rep.apps if show_all or not (a.protected and "Windows" in a.protected)]
    n = 60 if show_all else 12
    rows = [[_size(a.total), a.name, _size(a.install_size), _size(a.data_size),
             ("protected: " + a.protected) if a.protected else (a.hint or "")] for a in shown[:n]]
    top = next((a for a in shown if a.can_uninstall), None)
    text = (f"{len(rep.apps)} apps use {_size(sum(a.total for a in rep.apps))} (program + cache folders). "
            + (f"The biggest one you could remove is {top.name} ({_size(top.total)}). " if top else "")
            + (f"Say \"delete {top.name}\" to remove it, or run  linis apps show \"{top.name}\" ."
               if top else "See details with  linis apps show NAME ."))
    return IntentResult("biggest_apps", text,
                        [Table("Installed apps by size", ["Total", "App", "Program", "Cache/data", "Notes"], rows)],
                        show_all=show_all)


def what_can_i_clean(ctx: Context, conn, show_all: bool = False) -> IntentResult:
    from . import evidence

    sug = evidence.load(conn, min_confidence="medium")
    sug.sort(key=lambda s: (s["confidence"] != "high", -s["size"]))
    n = len(sug) if show_all else 15
    rows = [[_size(s["size"]), str(s["file_id"]), s["path"], s["confidence"], s.get("summary") or ""]
            for s in sug[:n]]
    total = sum(s["size"] for s in sug if s["confidence"] == "high")
    text = (f"Linis has proof for {sum(1 for s in sug if s['confidence'] == 'high')} file(s) "
            f"({_size(total)}, high confidence) and {sum(1 for s in sug if s['confidence'] == 'medium')} "
            "you should look at (medium). Say \"tick the high ones\" or run  linis quick . "
            "Nothing is deleted until you press y.")
    if not sug:
        text = "Linis has nothing to suggest right now. Run a scan if you added files (\"scan\")."
    return IntentResult("what_can_i_clean", text,
                        [Table("Files Linis suggests cleaning", ["Size", "ID", "File", "Confidence", "Why"], rows)]
                        if rows else [], show_all=show_all)


# --------------------------------------------------------------------------- #
# The router
# --------------------------------------------------------------------------- #
def route(ctx: Context, conn: sqlite3.Connection, text: str, mem: Memory) -> IntentResult | None:
    """Answer ``text`` with code if it's a common question; None = let the model handle it."""
    w = _words(text)
    if len(w) > 400:
        return None
    report = storage.load(ctx)
    target = find_target(ctx, text, report, conn)
    # A specific file name ("the .env file", "resume.pdf") is the model's job: it looks the file up.
    names_a_file = bool(re.search(r"(?<![a-z0-9])[\w-]*\.[a-z0-9]{2,5}(?![a-z0-9])", w)) and not (
        target and Path(target).is_file())
    refers_back = bool(THAT.search(w)) and target is None and mem.topic is not None
    if refers_back:
        target = mem.topic
    show_all = bool(ALL.search(w))
    inside, safe, space = bool(INSIDE.search(w)), bool(SAFE.search(w)), bool(SPACE.search(w))

    def done(r: IntentResult) -> IntentResult:
        mem.last_intent, mem.last_target = r.name, target
        if r.topic:
            mem.topic = r.topic
        return r

    # "uninstall / delete <app>" is handled before this router, by actions.route (the Agent calls it first).
    if APPS.search(w) and (space or show_all or re.search(r"\b(which|what|list|show)\b", w)) and not inside:
        return done(biggest_apps(ctx, show_all))
    # Ticking/deleting specific files is the model's job (it must call mark and argue).
    if re.search(r"\b(tick|mark|untick|unmark|keep)\b", w):
        return None
    if names_a_file:
        return None
    if inside and target:
        return done(folder_contents(ctx, conn, target, show_all, ask_safe=safe))
    if safe and target and not re.search(r"\b(tick|mark)\b", w) and (refers_back or Path(target).is_dir()):
        return done(is_it_safe(ctx, conn, target))
    if CLEANABLE.search(w) and not target:
        return done(what_can_i_clean(ctx, conn, show_all))
    if space and not target:
        if FILE.search(w) and not FOLDER.search(w):
            return done(biggest_files(ctx, conn, report, show_all))
        return done(biggest_folders(ctx, report, show_all))
    # "show me all" / "more" right after a table: repeat it in full.
    if show_all and mem.last_intent and len(w.split()) <= 12 and not target:
        if mem.last_intent == "biggest_folders":
            return done(biggest_folders(ctx, report, True))
        if mem.last_intent == "biggest_files":
            return done(biggest_files(ctx, conn, report, True))
        if mem.last_intent == "biggest_apps":
            return done(biggest_apps(ctx, True))
        if mem.last_intent == "what_can_i_clean":
            return done(what_can_i_clean(ctx, conn, True))
        if mem.last_intent == "folder_contents" and mem.last_target:
            target = mem.last_target
            return done(folder_contents(ctx, conn, mem.last_target, True))
    return None
