"""Chat commands that ask Linis to DO something ("delete CapCut", "clear temp files", "undo").

The rule: whatever the user asks either gets done, or gets clear feedback:
"I can't X because Y. What I can do instead: Z (say 'yes' and I'll do it)."

Nothing here acts. ``route`` only decides and writes the plan: it returns a
``Pending`` that the TERMINAL asks y/N (or the option choice) for and then
carries out. Offers ("say yes and I'll open Settings > Apps") are kept in the
conversation memory and become a ``Pending`` only when the user says yes.

Everything here is read-only (the apps report may be built and cached).
"""

from __future__ import annotations

import os
import re
import sqlite3
import subprocess
from dataclasses import dataclass, field

from . import apps, intents, storage, summarize
from .config import Context


@dataclass
class Pending:
    kind: str            # "remove_app" | "clear_cache" | "force_remove" | "open" | "scan" | "quick" | "clean" | "undo"
    #                      | "empty_leftovers" | "screens_analyze" | "screens_browse" (target = folder to browse)
    #                      | "temp_clean" | "cache_clear" (see ``options``)
    #                      | "system_action" (options = {"key": "hibernation"|"vhdx:<id>"|…, "action": <hidden_files
    #                        action id>, "options": {"trim": bool, "sparse": bool}})
    app: str | None = None       # exact installed app name (remove_app, clear_cache, force_remove, empty_leftovers)
    target: str | None = None    # for "open": a URI (ms-settings:storagesense, ms-settings:appsfeatures) or folder path
    summary: str = ""            # one line repeated before acting, e.g. "Removing CapCut…"
    needs_typed_name: bool = False   # a programming tool: the user must type the app's exact name first
    # temp_clean / cache_clear: {"days": 1|3|7|30|0|None, "destination": "permanent"|"recycle"|None,
    #                            "tools": [...], "models": [...], "docker_all": bool}  (None = the saved setting)
    options: dict = field(default_factory=dict)


@dataclass
class Parsed:
    verb: str | None       # canonical verb ("delete", "remove", "uninstall", "clear", "move"...) or None
    obj: str               # raw text after the verb
    negated: bool          # "don't delete", "huwag burahin" (within 3 words before the verb)
    imperative: bool       # the message starts with the verb (after greetings / polite words)
    polite: bool           # "please", "can you", "paki"...


@dataclass
class ActionResult:
    name: str
    text: str
    pending: Pending | None = None     # set now: the terminal asks the user and acts
    offer: Pending | None = None       # set only if the user answers "yes" next
    reason: str = ""                   # why (answers a follow-up "why?")
    tables: list = field(default_factory=list)   # intents.Table rows computed by code (never by the model)


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #
_VERBS = (r"get rid of|free up|uninstall|i-?delete|delete|remove|clean|clear|free|empty|erase|trash|wipe|"
          r"burahin|bura|tanggalin|alisin|move|copy|compress|zip|rename|encrypt|format|defrag|upload|"
          r"back ?up|sort|organi[sz]e")
VERB_RE = re.compile(r"(?<![\w-])(" + _VERBS + r")(?![\w])")
_CANON = {"i-delete": "delete", "idelete": "delete", "burahin": "delete", "bura": "delete", "tanggalin": "remove",
          "alisin": "remove", "free up": "free", "back up": "backup", "backup": "backup", "organise": "organize"}
IMPOSSIBLE_VERBS = {"move", "copy", "compress", "zip", "rename", "encrypt", "format", "defrag", "upload", "backup",
                    "sort", "organize"}
REMOVE_VERBS = {"delete", "remove", "uninstall", "get rid of", "erase", "trash", "wipe"}
CACHE_VERBS = {"clean", "clear", "free", "empty"}

_GREETING = re.compile(r"^(?:(?:hey|hi|hello|yo|ok|okay|oh|so|um|uh|hmm)\b[\s,!.:]*)?(?:linis\b[\s,!.:]*)?")
_POLITE = re.compile(r"^(?:please|pls|plz|kindly|can you|could you|would you|will you|i want to|i wanna|"
                     r"i need to|i'd like to|i would like to|help me|let's|lets|paki-?|paki\s+)\s*")
_FILLER = re.compile(r"^(?:just|also|then|now|go|and)\s+")
_NEGATIONS = {"don't", "dont", "not", "never", "huwag", "wag", "'di", "di", "dun't", "doesn't", "shouldn't"}


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().replace("’", "'").replace("‘", "'")).strip()


def parse(text: str) -> Parsed:
    low = _norm_text(text)
    rest = _GREETING.sub("", low, count=1)
    polite = False
    for _ in range(4):
        m = _POLITE.match(rest) or _FILLER.match(rest)
        if not m or not m.group(0):
            break
        polite = polite or bool(_POLITE.match(rest))
        rest = rest[m.end():]
    m = VERB_RE.match(rest) or VERB_RE.search(low)     # "pakidelete": the verb is only visible in ``rest``
    if m is None:
        return Parsed(None, "", False, False, polite)
    verb = _CANON.get(m.group(1), m.group(1))
    imperative = bool(VERB_RE.match(rest))
    if imperative:
        before_text = low[:len(low) - len(rest)]
        obj = rest[m.end():]
    else:
        before_text = low[:m.start()]
        obj = low[m.end():]
    before = [w.strip(",.!?") for w in before_text.split()][-3:]
    negated = any(w in _NEGATIONS or w.startswith("'di") for w in before)
    return Parsed(verb, obj.strip(), negated, imperative and not negated, polite)


# --------------------------------------------------------------------------- #
# The object of the sentence
# --------------------------------------------------------------------------- #
STOPWORDS = {"the", "my", "to", "up", "free", "space", "files", "file", "app", "apps", "program", "cache", "data",
             "mo", "ang", "yung", "ko", "na", "all", "of", "it", "its", "everything", "including", "and",
             "leftovers", "leftover", "from", "this", "laptop", "pc", "computer", "please", "now", "completely",
             "fully", "pls", "plz", "a", "an", "nalang", "lang", "po", "naman"}
# Words that are the user's own stuff, never an app name on their own ("delete my photos").
PERSONAL = {"photo", "photos", "pictures", "picture", "music", "songs", "videos", "video", "documents", "document",
            "downloads", "download", "desktop", "screenshots", "movies", "recordings", "games", "stuff", "things",
            "junk", "thesis", "folder", "folders"}
_PURPOSE = re.compile(r"\b(?:to free|to make|to get|to save|to clear|to gain|to have|so that|so i|so we|"
                      r"for (?:more )?(?:space|room|storage)|para|because|since|kasi|coz|cause)\b.*$")
_EXCEPT = re.compile(r"(?:,|\bbut\b|\band\b)?\s*\b(?:not|except|hindi|but keep|keep)\b.*$")
_BIN = re.compile(r"\b(?:from|in|inside)\s+(?:the\s+|my\s+)?recycle ?bin\b")
_EXT = re.compile(r"(?<![a-z0-9])[\w-]*\.[a-z0-9]{2,5}(?![a-z0-9])")
TEMP_RE = re.compile(r"(?<![a-z])(?:%temp%|temp|temporary|tmp)(?![a-z])")
JUNK_RE = re.compile(r"\b(junk|suggest\w*|recommend\w*|what you (?:suggest|recommend|found)|safe ones?|high ones?|"
                     r"proven)\b")
TICKED_RE = re.compile(r"\b(ticked|marked|checked|selected)\b")
SYSTEM_RE = re.compile(r"\b(windows|system32|system ?files?|program ?files|programdata|program data|registry|"
                       r"(?:whole|entire) (?:drive|disk|pc|laptop|computer|c)|(?:c|d) drive|boot)\b|"
                       r"(?<![a-z])[a-z]:\\?(?![\w\\])")
EVERYTHING_RE = re.compile(r"\b(everything|all (?:my )?files|all of (?:it|them)|whole thing)\b")


@dataclass
class Obj:
    words: list[str]
    text: str                 # cleaned (purpose / "not X" clauses removed), before stopwords
    cache_only: bool = False
    leftovers: bool = False
    temp: bool = False
    junk: bool = False
    ticked: bool = False
    has_ext: bool = False
    everything: bool = False
    system: bool = False
    raw_words: list[str] = field(default_factory=list)


def clean_obj(obj: str, verb: str | None) -> Obj:
    t = _norm_text(obj)
    t = re.sub(r"'s\b", "", t)
    t = _PURPOSE.sub("", t)
    t = _EXCEPT.sub("", t)
    t = _BIN.sub(" ", t)
    t = t.strip(" ,.!?;:")
    raw_words = re.findall(r"[a-z0-9%][a-z0-9.+&%_-]*", t)
    raw_words = [w.rstrip(".") for w in raw_words if w.rstrip(".")]
    o = Obj([w for w in raw_words if w not in STOPWORDS], t, raw_words=raw_words)
    o.leftovers = bool(re.search(r"\bleftovers?\b", t))
    o.cache_only = ("cache" in raw_words and verb != "uninstall" and not o.leftovers
                    and not re.search(r"\b(?:and|with|including|plus)\s+(?:all\s+)?(?:its\s+|the\s+|of\s+)?"
                                      r"(?:cache|data)\b", t)
                    and not EVERYTHING_RE.search(t))
    o.temp = bool(TEMP_RE.search(t))
    o.junk = bool(JUNK_RE.search(t))
    o.ticked = bool(TICKED_RE.search(t))
    o.has_ext = bool(_EXT.search(t))
    o.everything = bool(EVERYTHING_RE.search(t))
    o.system = bool(SYSTEM_RE.search(t))
    return o


# --------------------------------------------------------------------------- #
# Apps
# --------------------------------------------------------------------------- #
def _n(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def match_apps(report: apps.AppsReport, words: list[str]) -> list[apps.App]:
    """Installed apps the words name, confidently (whole words, or the name's start: 'capcut', 'zetavideo')."""
    q = " ".join(words).strip()
    if not q or len(_n(q)) < 3 or all(w in PERSONAL for w in words):
        return []
    qwords = re.findall(r"[a-z0-9]+", q)
    out = []
    for a in apps.find(report, q):
        aw = set(re.findall(r"[a-z0-9]+", a.name.lower()))
        if (a.name.lower() == q or all(w in aw for w in qwords)
                or (len(_n(q)) >= 4 and _n(a.name).startswith(_n(q)))):
            out.append(a)
    return out


def _report(ctx: Context) -> apps.AppsReport:
    return intents._apps_report(ctx)


def _size(n: int | None) -> str:
    return summarize.size_text(int(n or 0))


APPS_SETTINGS = Pending("open", target="ms-settings:appsfeatures", summary="Opening Settings > Apps…")
STORAGE_SENSE = Pending("open", target="ms-settings:storagesense",
                        summary="Opening Storage Sense (Settings > System > Storage)…")


def _protected_feedback(a: apps.App, what: str = "uninstall") -> ActionResult:
    why = a.protected or "it has no uninstaller registered"
    if "no uninstaller" in why and what != "cache":
        text = (f"I can't uninstall {a.name} the normal way because it has no official uninstaller registered. "
                f"What I can do instead: Force remove {a.name} (I show you exactly what goes to the Recycle Bin "
                "and keep your own work; say 'yes' and I'll show you the plan).")
        reason = (f"Linis normally removes apps only through their own official uninstaller, and {a.name} has none "
                  "registered. Force remove moves its program folder, data and shortcuts to the Recycle Bin "
                  "instead (after your confirmation), and saves a backup of its Windows entry so Undo can restore it.")
        return ActionResult("protected_app", text, offer=_force_pending(a), reason=reason)
    if "no uninstaller" in why:
        reason = (f"Linis only removes apps through their own official uninstaller, and {a.name} has none "
                  "registered, so removing its files by hand could leave Windows with a broken entry.")
    elif "programming" in why:
        reason = (f"{a.name} is a programming tool, and Linis protects everything related to programming "
                  "so it can never break your code or your tools.")
    else:
        reason = (f"{a.name} is part of Windows, a driver or a shared runtime; other apps need it, so removing "
                  "it could break them.")
    verb = f"clear {a.name}'s cache" if what == "cache" else f"uninstall {a.name}"
    text = (f"I can't {verb} because Linis protects it ({why}). "
            "What I can do instead: open Settings > Apps so you can check it yourself (say 'yes' and I'll do it).")
    return ActionResult("protected_app", text, offer=APPS_SETTINGS, reason=reason)


def _force_pending(a: apps.App) -> Pending:
    return Pending("force_remove", app=a.name, summary=f"Force removing {a.name}…",
                   needs_typed_name=apps.is_dev_tool(a))


def _dev_tool_remove(a: apps.App) -> ActionResult:
    """Programming tools: allowed, but only after the user types the app's exact name."""
    text = (f"**{a.name}** is a programming tool. Your code projects may use it, and they can stop working "
            f"if it's removed. If you're sure, I'll ask you to type its exact name (**{a.name}**) before "
            "anything starts; then its own official uninstaller runs.")
    reason = (f"Linis protects everything related to programming, so removing {a.name} needs you to type its "
              "exact name first: projects that use it can stop working.")
    return ActionResult("remove_dev_tool", text,
                        pending=Pending("remove_app", app=a.name, summary=f"Removing {a.name}…",
                                        needs_typed_name=True),
                        reason=reason)


def plan_force(ctx: Context, a: apps.App) -> ActionResult:
    block = apps.hard_block(a)
    if block:
        text = (f"I can't remove {a.name}, not even by force, because it's {block}. What I can do instead: "
                "open Settings > Apps so you can check it yourself (say 'yes' and I'll do it).")
        return ActionResult("force_blocked", text, offer=APPS_SETTINGS,
                            reason=f"{a.name} is {block}; removing it could break Windows or other apps.")
    dev = apps.is_dev_tool(a)
    lines = [f"Force remove **{a.name}** skips its own uninstaller. Linis will show you exactly what it moves "
             "to the Recycle Bin (its program folder, its data and shortcuts, and Windows' uninstall entry with a "
             "backup), keeps your own work, and asks before anything happens."]
    if dev:
        lines.append(f"Careful: {a.name} is a programming tool; your code projects may stop working. You'll type "
                     f"its exact name (**{a.name}**) to continue.")
    if a.can_uninstall:
        lines.append(f"Tip: its official uninstaller is usually cleaner. Say \"delete {a.name}\" to try that first.")
    reason = (f"Force remove is for apps whose own uninstaller can't start, fails, or leaves them installed. "
              "Everything goes to the Recycle Bin first, so Undo can bring it back.")
    return ActionResult("force_remove", "\n\n".join(lines), pending=_force_pending(a), reason=reason)


def _rel(path: str, root: str) -> str:
    try:
        r = os.path.relpath(path, root)
        return path if r.startswith("..") else r
    except ValueError:
        return path


def plan_remove(ctx: Context, a: apps.App, rep: apps.AppsReport) -> ActionResult:
    if apps.is_dev_tool(a) and not apps.hard_block(a):
        return _dev_tool_remove(a)
    if not a.can_uninstall:
        return _protected_feedback(a)
    lines = [f"**{a.name}** uses {_size(a.total)}: {_size(a.install_size)} program, "
             f"{_size(a.data_size)} cache and data."]
    try:
        targets = apps.removal_targets(ctx, a, report=rep)
    except OSError:
        targets = []
    work = [(w, s, lo.path) for lo in targets if lo.ok for w, s in lo.work]
    if work:
        names = ", ".join(_rel(w, root) for w, _, root in work[:3])
        lines.append(f"Careful: {_size(sum(s for _, s, _ in work))} of it is YOUR own work / projects ({names}).")
    kept = [lo for lo in targets if not lo.ok]
    if kept:
        lines.append("Linis will leave " + "; ".join(f"{lo.path} ({lo.reason})" for lo in kept[:2]) + ".")
    lines.append("I'll ask you to choose: remove the app and all its data, remove the app but keep your own "
                 "work (projects), or only clear its cache.")
    lines.append("Uninstalling can't be undone with linis undo; leftovers go to the Recycle Bin first.")
    lines.append(f"If its uninstaller fails or {a.name} stays installed, say \"force remove {a.name}\".")
    reason = (f"Linis removes {a.name} with its own official uninstaller (like Settings > Apps) and only after "
              "you choose, because uninstalling can't be undone; its leftover folders go to the Recycle Bin "
              "so you can still get them back.")
    return ActionResult("remove_app", "\n\n".join(lines),
                        pending=Pending("remove_app", app=a.name, summary=f"Removing {a.name}…"), reason=reason)


def plan_cache(ctx: Context, a: apps.App, rep: apps.AppsReport) -> ActionResult:
    if a.protected and "no uninstaller" not in a.protected:
        return _protected_feedback(a, "cache")
    try:
        targets = apps.removal_targets(ctx, a, cache_only=True, report=rep)
    except OSError:
        targets = []
    ok = [lo for lo in targets if lo.ok]
    size = sum(lo.size for lo in ok)
    kept = [lo for lo in targets if not lo.ok]
    if (not ok or size <= 0) and kept:
        text = (f"I can't clear {a.name}'s cache because {kept[0].reason}. What I can do instead: show what else "
                f"takes space (\"what can I clean?\"). {a.name} usually has its own 'Clear cache' in its settings.")
        return ActionResult("clear_cache", text, reason=f"Linis only clears folders that belong to {a.name} "
                                                        f"alone; here {kept[0].reason}.")
    if not ok or size <= 0:
        text = (f"I can't clear {a.name}'s cache because I found no cache folders for it (only its settings "
                "and your own files). What I can do instead: remove the whole app (say "
                f"\"delete {a.name}\"), or show what else takes space (\"what can I clean?\").")
        return ActionResult("clear_cache", text, reason=f"Linis only clears folders that are pure cache "
                                                        f"(Cache, GPUCache, logs...), and {a.name} has none.")
    text = (f"{a.name}'s cache is {_size(size)} in {len(ok)} folder(s). Clearing it keeps the app and your own "
            f"work; it may refill as you use {a.name}. Please close {a.name} first.")
    reason = (f"Cache folders only hold copies {a.name} can download or rebuild, so clearing them is safe; "
              "they go to the Recycle Bin and the app keeps working.")
    return ActionResult("clear_cache", text,
                        pending=Pending("clear_cache", app=a.name, summary=f"Clearing {a.name}'s cache…"),
                        reason=reason)


# --------------------------------------------------------------------------- #
# Feedback for what Linis can't do
# --------------------------------------------------------------------------- #
_IMPOSSIBLE_WHY = {
    "move": "Linis is a cleaner: it never moves your files around, so nothing ends up somewhere you don't expect",
    "copy": "Linis is a cleaner: it never copies files",
    "compress": "Linis never changes your files (zipping changes them and can break apps that use them)",
    "zip": "Linis never changes your files (zipping changes them and can break apps that use them)",
    "rename": "Linis never renames files, so apps and shortcuts that point to them keep working",
    "encrypt": "Linis never changes your files, and encryption is best done by Windows (BitLocker / Device "
               "encryption)",
    "format": "formatting erases a whole drive, and Linis never does anything that can't be undone that way",
    "defrag": "Windows already optimizes your drive on its own (Settings > System > Storage > Drive optimization)",
    "upload": "Linis works only on this laptop and never uploads anything",
    "backup": "Linis isn't a backup tool and never copies your files anywhere (use OneDrive or File History)",
    "sort": "Linis never reorganizes your files, so everything stays where you put it",
    "organize": "Linis never reorganizes your files, so everything stays where you put it",
}


def _verb_ing(v: str) -> str:
    return {"backup": "back up", "zip": "zip", "defrag": "defragment"}.get(v, v)


def _impossible_verb(ctx: Context, conn, verb: str, o: Obj) -> ActionResult:
    why = _IMPOSSIBLE_WHY.get(verb, "Linis only cleans")
    folder = None
    try:
        t = intents.find_target(ctx, o.text, storage.load(ctx), conn) if o.text else None
        if t and os.path.isdir(t):
            folder = t
    except OSError:
        folder = None
    if folder:
        instead = (f"open {folder} in File Explorer so you can {_verb_ing(verb)} them yourself "
                   "(say 'yes' and I'll do it)")
        offer = Pending("open", target=folder, summary=f"Opening {folder} in File Explorer…")
    else:
        instead = ("show what takes space (\"biggest folders\"), list what's safe to remove (\"what can I "
                   "clean?\"), or remove an app you don't use (\"delete <app name>\")")
        offer = None
    text = f"I can't {_verb_ing(verb)} files because {why}. What I can do instead: {instead}."
    return ActionResult("cant_" + verb, text, offer=offer, reason=why[0].upper() + why[1:] + ".")


def _system_feedback(o: Obj) -> ActionResult:
    what = "everything" if (o.everything and not o.system) else "Windows or system files"
    why = ("deleting them would break Windows or your apps; Linis only removes files it has proof are unneeded, "
           "and only after you say yes")
    text = (f"I can't delete {what} because {why}. What I can do instead: show the files Linis has proof for "
            "(\"what can I clean?\"), clear temp files with Windows' own cleaner (\"clear temp files\"), or "
            "remove an app you don't use (\"delete <app name>\").")
    return ActionResult("cant_system", text, reason="Linis never deletes Windows, Program Files or whole drives: "
                                                    + why + ".")


# --------------------------------------------------------------------------- #
# Short commands
# --------------------------------------------------------------------------- #
SCAN_RE = re.compile(r"^(?:re-?scan|scan)(?: (?:again|now|everything|my (?:files|folders|pc|laptop|computer)|"
                     r"(?:the )?(?:files|folders)))?[.!]*$")
UNDO_RE = re.compile(r"^(?:undo|restore|ibalik)(?: (?:it|that|them|everything|(?:the |my )?(?:last )?"
                     r"(?:clean|cleanup|clean-up|files|deleted files)))?(?: please| pls)?[.!]*$")
QUICK_RE = re.compile(r"^(?:run )?quick(?: clean)?[.!]*$")
FORCE_RE = re.compile(r"^force(?:[- ]?(?:remove|uninstall|delete)|fully remove)\s+(.+?)[.!?]*$")


def _short_commands(rest: str) -> ActionResult | None:
    if SCAN_RE.match(rest):
        return ActionResult("scan", "I'll scan your folders now (read-only; nothing is changed).",
                            pending=Pending("scan", summary="Scanning your folders…"),
                            reason="A scan only reads your folders so Linis's suggestions are up to date.")
    if UNDO_RE.match(rest):
        return ActionResult("undo", "I'll bring back the files from your last clean (from the Recycle Bin). "
                                    "You'll confirm with y first.",
                            pending=Pending("undo", summary="Undoing the last clean…"),
                            reason="Every clean only moves files to the Recycle Bin, so undo can put them back.")
    if QUICK_RE.match(rest):
        return _quick()
    return None


def _quick() -> ActionResult:
    return ActionResult("quick", "I'll run Quick Clean: it ticks the junk Linis has strong proof for and lists "
                                 "the rest for you to look at. Nothing is deleted until you press y on clean.",
                        pending=Pending("quick", summary="Running Quick Clean (ticking the proven junk)…"),
                        reason="Quick Clean only ticks files Linis has high-confidence proof for; ticking "
                               "deletes nothing.")


def _clean() -> ActionResult:
    return ActionResult("clean", "I'll show you the ticked files. They go to the Recycle Bin only after your y, "
                                 "and \"undo\" brings them back.",
                        pending=Pending("clean", summary="Cleaning the ticked files (you'll see the list first)…"),
                        reason="Cleaning only moves the files you ticked to the Recycle Bin after you confirm, "
                               "so it can always be undone.")


BIN_RE = re.compile(r"\b(recycle ?bin|recycling bin|trash ?bin|basurahan)\b")


def _recycle_bin(conn) -> ActionResult:
    from . import cleanup

    kept = cleanup.kept_in_bin(conn)
    size = sum(b.get("bytes", 0) for b in kept)
    why = ("Your Recycle Bin can hold files you deleted yourself and may still want back. Linis only "
           "permanently deletes what it moved there itself, and only after you type 'delete'.")
    if kept:
        text = (f"I can't empty your whole Recycle Bin, because it may hold files you still want back. What I can "
                f"do instead: permanently delete Linis's own items in it ({summarize.size_text(size)}, "
                f"{', '.join(b['label'] or 'cleanup' for b in kept[:4])}). Say 'yes' and I'll show them; "
                "you confirm by typing 'delete'.")
        offer = Pending("empty_leftovers", app="", summary="Emptying Linis's own items from the Recycle Bin…")
    else:
        text = ("I can't empty your whole Recycle Bin, because it may hold files you still want back, and Linis has "
                "no items of its own in it. What I can do instead: open the Recycle Bin so you can empty it "
                "yourself (say 'yes' and I'll open it).")
        offer = Pending("open", target="shell:RecycleBinFolder", summary="Opening the Recycle Bin…")
    return ActionResult("recycle_bin", text, offer=offer, reason=why)


def _temp() -> ActionResult:
    text = ("Linis doesn't delete Temp itself: Windows and your apps use it all the time, and deleting a file "
            "an app is using can break it. Windows' own cleaner (Storage Sense > Temporary files) skips in-use "
            "files, so it's the safe way. I'll open it for you.")
    return ActionResult("temp", text, pending=STORAGE_SENSE,
                        reason="Apps keep files open in Temp; Windows' Storage Sense skips files that are in use, "
                               "so it cleans Temp without breaking anything, which Linis can't guarantee.")


def _leftovers(rep: apps.AppsReport | None, o: Obj) -> ActionResult | None:
    words = [w for w in o.words if w not in ("recycle", "bin")]
    if not words:
        return None
    found = match_apps(rep, words) if rep else []
    name = found[0].name if len(found) == 1 else " ".join(w.capitalize() for w in words)
    text = (f"I'll permanently delete {name}'s leftovers that Linis put in the Recycle Bin. After this they "
            "can't be restored. You'll see the list and confirm first.")
    return ActionResult("empty_leftovers", text,
                        pending=Pending("empty_leftovers", app=name,
                                        summary=f"Emptying {name}'s leftovers from the Recycle Bin…"),
                        reason="Leftovers wait in the Recycle Bin so you can still get them back; emptying them "
                               "frees the space for good, so Linis asks first.")


# --------------------------------------------------------------------------- #
# Screenshots (Screenshot Analyzer, screens.py). Never a mass delete; OCR text is never shown here.
# --------------------------------------------------------------------------- #
SHOT_RE = re.compile(r"\bscreen[- ]?shots?\b")
SHOT_ANALYZE_RE = re.compile(r"\b(analy[sz]e|analy[sz]ing|check|scan|suriin|surii?n|tingnan|look (?:at|through|over)|"
                             r"go (?:through|over)|read|tag|describe|process)\b")
SHOT_FIND_RE = re.compile(r"\b(find|search|look(?:ing)? for|where(?:'s| is| are)?|hanapin|locate|show me|open|saan)\b|"
                          r"\bscreen[- ]?shots? (?:with|of|about|showing|that (?:says|shows|has|have)|containing|"
                          r"saying|na may|ng)\b")
SHOT_CLEANABLE_RE = re.compile(
    r"\b(which|what|any)\b.*\b(delete|remove|clean|trash|get rid|erase|safe|useless|unneeded|need)\b|"
    r"\bscreen[- ]?shots? (?:to|i can|that i can|i could|i should|safe to|ok to) (?:clean|delete|remove|trash)\b|"
    r"\b(can|should) i (?:delete|remove|clean|trash|get rid of)\b|"
    r"\b(useless|unneeded|unnecessary|junk|duplicate|blank) screen[- ]?shots?\b")
SHOT_COUNT_RE = re.compile(r"\b(how many|status|summary|analy[sz]ed)\b")
_SHOT_STOP = {"find", "search", "look", "looking", "for", "where", "where's", "is", "are", "my", "the", "a", "an",
              "screenshot", "screenshots", "screen", "shot", "shots", "with", "of", "about", "showing", "that", "says",
              "say", "shows", "show", "has", "have", "containing", "saying", "from", "me", "i", "took", "it", "please",
              "can", "you", "hanapin", "ko", "yung", "ang", "mo", "ng", "na", "may", "locate", "open", "saan", "which",
              "one", "there", "any", "in", "on", "word", "words", "text", "pls", "plz", "linis", "hey", "hi", "some",
              "all", "to", "po", "pakita", "where’s"}


def screen_suggestions(conn: sqlite3.Connection) -> list[dict]:
    """Screenshot suggestions (kind 'screenshot'): file_id, name, path, size, mtime, confidence, why, keeper_id."""
    import json

    rank = {"high": 3, "medium": 2, "low": 1}
    out = []
    for r in conn.execute("""SELECT s.file_id, s.confidence, s.reasons, s.keeper_id, f.name, f.path, f.size, f.mtime_ns
                             FROM suggestions s JOIN files f ON f.id = s.file_id WHERE s.kind = 'screenshot'"""):
        reasons = json.loads(r["reasons"] or "[]")
        out.append({"file_id": r["file_id"], "name": r["name"], "path": r["path"], "size": r["size"],
                    "mtime": r["mtime_ns"] / 1e9, "confidence": r["confidence"],
                    "why": reasons[0] if reasons else "", "keeper_id": r["keeper_id"]})
    out.sort(key=lambda s: (-rank.get(s["confidence"], 0), -s["size"], s["name"].lower()))
    return out


SCREENS_ANALYZE = Pending("screens_analyze", summary="Analyzing your screenshots (read-only, on this laptop)…")
_SHOT_WHY = ("Screenshots are personal files: many hold receipts, school work, IDs, chats or error messages you may "
             "still need. Linis reads them on this laptop and only suggests blank ones, near-duplicates (the newest "
             "copy stays) and old memes/games/social posts. It never ticks them for you; you tick them yourself and "
             "they go to the Recycle Bin, so undo works.")


def _shots_browse(ctx: Context, sugs: list[dict]) -> Pending:
    folder = ctx.folders.get("Screenshots")
    if folder is None or not os.path.isdir(folder):
        folder = os.path.dirname(sugs[0]["path"]) if sugs else ctx.home
    return Pending("screens_browse", target=str(folder),
                   summary=f"Opening linis browse in {folder} so you can tick the ones you want…")


def _shots_table(sugs: list[dict]) -> intents.Table:
    return intents.Table("Screenshots Linis suggests (nothing is ticked for you)", ["Size", "Name", "Why", "Confidence"],
                         [[_size(s["size"]), s["name"], s["why"], s["confidence"]] for s in sugs[:30]])


def _shots_state(ctx: Context, conn: sqlite3.Connection) -> tuple[int, list]:
    from . import screens

    return len(screens.candidates(ctx, conn)), screens.listing(conn)


def _shots_not_ready(total: int, analyzed: int) -> ActionResult | None:
    """Nothing to work with yet: offer a scan or the analyzer (never a silent no)."""
    if total == 0:
        text = ("I can't find any screenshots in Linis's last scan, so there's nothing to look at yet. What I can do "
                "instead: scan your folders (say 'yes' and I'll do it), then \"analyze my screenshots\".")
        return ActionResult("screens_none", text, offer=Pending("scan", summary="Scanning your folders…"),
                            reason="Linis only knows the files its last scan found, and that scan had no screenshots.")
    if analyzed == 0:
        text = (f"I haven't looked at your {total} screenshot(s) yet, so I can't tell which are safe to remove or "
                "what's in them. What I can do instead: analyze them now (read-only, on this laptop; say 'yes' "
                "and I'll do it).")
        return ActionResult("screens_not_analyzed", text, offer=SCREENS_ANALYZE,
                            reason="Linis needs to read each screenshot first (its text and a local AI caption) "
                                   "before it can suggest or find any.")
    return None


def _shots_suggest(ctx: Context, conn: sqlite3.Connection, *, asked_delete: bool = False) -> ActionResult:
    from . import db

    total, rows = _shots_state(ctx, conn)
    intro = ("I won't delete all your screenshots: they're personal files, and many hold things you may still need "
             "(receipts, school work, IDs, error messages). Linis only suggests the safe ones: blank, "
             "near-duplicates and old memes/games/social posts. ") if asked_delete else ""
    early = _shots_not_ready(total, len(rows))
    if early is not None:
        early.text = intro + early.text
        early.name = "screens_delete_feedback" if asked_delete else early.name
        return early
    sugs = screen_suggestions(conn)
    pending_n = max(0, total - len(rows))
    more = (f" {pending_n} screenshot(s) aren't analyzed yet (new, or they couldn't be read; say \"analyze my screenshots\")." if pending_n else "")
    name = "screens_delete_feedback" if asked_delete else "screens_suggest"
    if sugs:
        text = (intro + f"Linis suggests {len(sugs)} screenshot(s) ({_size(sum(s['size'] for s in sugs))}). "
                "Nothing is ticked for you: tick them with linis browse or in the app, then clean. They go to the "
                "Recycle Bin and undo works. Say 'yes' and I'll open linis browse in your Screenshots folder." + more)
        return ActionResult(name, text, offer=_shots_browse(ctx, sugs), reason=_SHOT_WHY, tables=[_shots_table(sugs)])
    kept = sum(1 for s in rows if s.kept_reason)
    recent_days = int(db.get_setting(conn, "recent_days") or 14)
    held = _shots_held_recent(ctx, conn, rows, recent_days)
    if held:
        text = (intro + f"None yet: {held} screenshot(s) would be suggested, but they're newer than {recent_days} "
                f"days, and Linis waits {recent_days} days before suggesting any file so you still have time to use "
                "it. Ask me again later, or tick one yourself in linis browse (it goes to the Recycle Bin).")
    else:
        text = (intro + f"Linis has no screenshot to suggest right now: of {len(rows)} analyzed, {kept} look "
                "important or personal (receipts, school, IDs, code, errors, documents), and the rest aren't blank, "
                "near-duplicates or old memes. What I can do instead: find one (\"find my gcash screenshot\"), or "
                "you can tick any yourself in linis browse (it goes to the Recycle Bin).")
    text += more
    offer = SCREENS_ANALYZE if pending_n else None
    return ActionResult(name, text, offer=offer, reason=_SHOT_WHY)


def _shots_held_recent(ctx: Context, conn: sqlite3.Connection, rows: list, recent_days: int) -> int:
    """How many screenshots would be suggested but are held back only because they're recent."""
    import time

    from . import evidence

    now = time.time()
    recent = [s.file_id for s in rows if not s.kept_reason and now - s.mtime < recent_days * 86400]
    if not recent:
        return 0
    try:
        _, held = evidence.refresh_detailed(ctx, conn, allow_recent=recent)
    except Exception:  # noqa: BLE001 - a counting problem must not break the chat
        return 0
    return sum(1 for s in held if s.kind == "screenshot")


def _shots_find(ctx: Context, conn: sqlite3.Connection, low: str, memory: intents.Memory | None) -> ActionResult:
    from . import screens

    words = [w for w in re.findall(r"[\w₱]+", low) if w not in _SHOT_STOP and len(w) > 1]
    total, rows = _shots_state(ctx, conn)
    early = _shots_not_ready(total, len(rows))
    if early is not None:
        return early
    if not words:
        return _shots_status(ctx, conn)
    q = " ".join(words)
    hits = screens.search(conn, q)
    if not hits:
        pending_n = max(0, total - len(rows))
        text = (f"I can't find a screenshot with \"{q}\" among the {len(rows)} I've analyzed. What I can do "
                "instead: try other words (\"find screenshot with <word>\")"
                + (f", or analyze the {pending_n} new one(s) first (say 'yes' and I'll do it)." if pending_n
                   else ", or open linis browse to look through them yourself."))
        return ActionResult("screens_find", text, offer=SCREENS_ANALYZE if pending_n else None,
                            reason="Linis searches the text it read from each screenshot, its caption and its tags; "
                                   "all the words must match.")
    import time

    rows_out = [[time.strftime("%Y-%m-%d", time.localtime(s.mtime)), s.name, ", ".join(s.tags), s.caption or "—"]
                for s in hits]
    if memory is not None:
        memory.last_files = [s.file_id for s in hits]
    text = (f"Found {len(hits)} screenshot(s) with \"{q}\". See one with  linis screens show <name>  (add --text "
            "to see what it says).")
    return ActionResult("screens_find", text, reason="Linis matched your words against the text it read from each "
                                                      "screenshot, its caption and its tags (all on this laptop).",
                        tables=[intents.Table(f"Screenshots matching \"{q}\"", ["Date", "Name", "Tags", "Caption"],
                                              rows_out)])


def _shots_status(ctx: Context, conn: sqlite3.Connection) -> ActionResult:
    total, rows = _shots_state(ctx, conn)
    early = _shots_not_ready(total, len(rows))
    if early is not None:
        return early
    sugs = screen_suggestions(conn)
    pending_n = max(0, total - len(rows))
    text = (f"You have {total} screenshot(s): {len(rows)} analyzed, {sum(1 for s in rows if s.kept_reason)} kept "
            f"(important or personal), {len(sugs)} suggested ({_size(sum(s['size'] for s in sugs))}). "
            "Ask \"which screenshots can I delete?\" or \"find my gcash screenshot\"."
            + (f" {pending_n} aren't analyzed yet (new, or they couldn't be read; say 'yes' and I'll analyze them)." if pending_n else ""))
    return ActionResult("screens_status", text, offer=SCREENS_ANALYZE if pending_n else None, reason=_SHOT_WHY)


def screenshots_route(ctx: Context, conn: sqlite3.Connection, text: str, p: Parsed,
                      memory: intents.Memory | None = None) -> ActionResult | None:
    """Chat about screenshots. None = not about screenshots (or a named file: the normal routes handle it)."""
    low = _norm_text(text)
    if not SHOT_RE.search(low) or _EXT.search(low):
        return None
    if p.verb is not None and p.negated:
        return ActionResult("ack_keep", "OK, I won't touch your screenshots. Nothing changed.",
                            reason="You asked me not to, so I left them alone.")
    if p.verb in IMPOSSIBLE_VERBS and p.imperative:
        return None                                   # "move my screenshots": the usual can't-do feedback
    if p.imperative and p.verb in (REMOVE_VERBS | CACHE_VERBS):
        return _shots_suggest(ctx, conn, asked_delete=True)
    if SHOT_CLEANABLE_RE.search(low):
        return _shots_suggest(ctx, conn)
    if SHOT_FIND_RE.search(low):
        return _shots_find(ctx, conn, low, memory)
    if SHOT_ANALYZE_RE.search(low):
        total, _ = _shots_state(ctx, conn)
        if total == 0:
            return _shots_not_ready(0, 0)
        return ActionResult("screens_analyze", "I'll read your screenshots on this laptop: their text (Windows' "
                                               "offline text recognition) and a short caption from the local AI. "
                                               "Nothing is changed or deleted, and nothing leaves this laptop. "
                                               "You'll confirm with y first.",
                            pending=SCREENS_ANALYZE,
                            reason="Reading each screenshot lets Linis find them by their words and suggest only "
                                   "the safe ones to remove; it only reads the files.")
    if SHOT_COUNT_RE.search(low):
        return _shots_status(ctx, conn)
    return None


# --------------------------------------------------------------------------- #
# Old temp files and developer caches (temp_clean.py / dev_caches.py, PRD S24/S25).
# Always a Pending that the terminal confirms; the reply states the options understood.
# --------------------------------------------------------------------------- #
DEV_VERB_RE = re.compile(r"(?<![\w-])(clean|clear|delete|remove|prune|purge|empty|free up|free|erase|wipe|trash|"
                         r"get rid of|i-?delete|burahin|bura|tanggalin|alisin|linisin|lilinisin|"
                         r"paki-?linis(?:in)?)(?![\w])")
TAGALOG_VERB_RE = re.compile(r"(?<![\w-])(burahin|tanggalin|alisin|linisin|lilinisin|paki-?linis(?:in)?)(?![\w])")
DEV_TOOL_RE = re.compile(r"(?<![\w.-])(npm|pnpm|yarn|pip|nuget|dotnet|\.net|gradle|docker|ollama|hugging ?face|hf)"
                         r"(?![\w-])")
_TOOL_CANON = {"dotnet": "nuget", ".net": "nuget", "hugging face": "huggingface", "huggingface": "huggingface",
               "hf": "huggingface"}
_CACHE_WORD = re.compile(r"\b(caches?|store|stores)\b")
_DAYS_RE = re.compile(r"\b(\d+|a|an|one|isang)\s*-?\s*(days?|araw|weeks?|linggo|months?|buwan)\b")
_NOT_IN_USE_RE = re.compile(r"\b(not (?:being )?(?:in )?use[d]?|any age|everything|hindi ginagamit)\b")
_RECYCLE_RE = re.compile(r"\b(recycle ?bin|recycling bin|recycle|basurahan)\b")
_PERMANENT_RE = re.compile(r"\b(permanent(?:ly)?|for good|forever)\b")
_DOCKER_ALL_RE = re.compile(r"(?<![\w-])(all|-a|everything|images?|volumes?|lahat)(?![\w-])")
_CMD_TEXT = {"npm": "npm cache clean --force", "pnpm": "pnpm store prune", "yarn": "yarn cache clean",
             "pip": "py -m pip cache purge", "nuget": "dotnet nuget locals all --clear",
             "docker": "docker system prune -f", "ollama": "ollama rm <model>"}
_MODEL_STOP = {"model", "models", "the", "my", "a", "an", "and", "ang", "mo", "yung", "na", "po", "please", "pls",
               "cache", "caches", "from", "in", "on", "of", "to", "all", "old", "ko", "these", "those", "this", "that",
               "both", "also", "with", "plus", "hub", "folder", "folders", "up", "space", "disk", "linis", "hey",
               "hi", "can", "you", "i", "want", "rm", "it", "them", "named", "called", "llm", "llms", "local",
               "ai", "face", "hugging", "huggingface", "hf", "ollama", "paki", "lang", "nalang", "naman", "your",
               "free", "get", "rid", "now", "too", "files", "file", "or", "via", "could", "would", "will",
               "kindly", "plz", "just", "go", "ahead", "for", "me", "us"}


def _days_phrase(days: int) -> str:
    return "that aren't in use (any age)" if days == 0 else f"older than {days} day{'s' if days != 1 else ''}"


def parse_temp_options(low: str) -> dict:
    """{"days": 1|3|7|30|0|None, "destination": "permanent"|"recycle"|None} (+ "too_long": n when > 30 days)."""
    days: int | None = None
    out: dict = {}
    m = _DAYS_RE.search(low)
    if m:
        n = int(m.group(1)) if m.group(1).isdigit() else 1
        unit = m.group(2)
        n *= 7 if unit.startswith(("week", "linggo")) else 30 if unit.startswith(("month", "buwan")) else 1
        if n > 30:
            out["too_long"] = n
        else:
            days = next(c for c in (1, 3, 7, 30) if c >= max(1, n))
    elif _NOT_IN_USE_RE.search(low):
        days = 0
    dest = "recycle" if _RECYCLE_RE.search(low) else "permanent" if _PERMANENT_RE.search(low) else None
    out.update(days=days, destination=dest)
    return out


def _dev_imperative(low: str) -> re.Match | None:
    """The cleaning verb, when the message asks for it (not a question, not negated)."""
    rest = _GREETING.sub("", low, count=1)
    for _ in range(4):
        m = _POLITE.match(rest) or _FILLER.match(rest)
        if not m or not m.group(0):
            break
        rest = rest[m.end():]
    m = DEV_VERB_RE.match(rest) or TAGALOG_VERB_RE.search(low)
    if m is None:
        return None
    vm = DEV_VERB_RE.search(low) if m.re is DEV_VERB_RE else m
    before = [w.strip(",.!?") for w in low[:vm.start()].split()][-3:]
    if any(w in _NEGATIONS or w.startswith("'di") for w in before):
        return None
    return m


def _temp_request(conn: sqlite3.Connection, low: str) -> ActionResult:
    from . import temp_clean

    opts = parse_temp_options(low)
    if "too_long" in opts:
        return ActionResult("temp_options", f"I can look for temp files older than 1, 3, 7 or 30 days (or everything "
                                            f"that isn't in use), not {opts['too_long']} days. Say e.g. \"delete temp "
                                            "files older than 30 days\".",
                            reason="Linis offers a few fixed cutoffs so the list it shows you is predictable.")
    s = temp_clean.settings(conn)
    days = opts["days"] if opts["days"] is not None else s["older_days"]
    dest = opts["destination"] or s["destination"]
    how = "move them to the Recycle Bin" if dest == "recycle" else "delete them permanently"
    saved = [w for w, v in (("age", opts["days"]), ("destination", opts["destination"])) if v is None]
    text = (f"I'll look for temp files {_days_phrase(days)} and {how} — I'll show you the list and ask first. "
            "Files in use are skipped.")
    if saved:
        text += f" ({' and '.join(saved).capitalize()} from your saved settings.)"
    options = {"days": opts["days"], "destination": opts["destination"], "tools": [], "models": [],
               "docker_all": False}
    return ActionResult("temp_clean", text,
                        pending=Pending("temp_clean", summary="Cleaning old temporary files (you'll see the list and "
                                                              "confirm first)…", options=options),
                        reason="Programs leave files in Temp and rarely clean them up. Linis only takes items old "
                               "enough (or not in use), re-checks each one right before deleting, skips anything in "
                               "use or on your Never list, and asks you first.")


def _model_tokens(text: str) -> list[str]:
    toks = re.findall(r"[A-Za-z0-9][\w.:/-]*", text)
    out = []
    for t in toks:
        t = t.rstrip(".,!?;")
        low = t.lower()
        if not t or low in _MODEL_STOP or DEV_VERB_RE.fullmatch(low) or DEV_TOOL_RE.fullmatch(low) \
                or low in ("prune", "purge", "delete", "remove", "clear", "clean", "erase", "wipe", "trash"):
            continue
        out.append(t)
    return out


def _cache_request(ctx: Context, low: str, text: str, verb: str) -> ActionResult | None:
    from . import dev_caches

    tools: list[str] = []
    for m in DEV_TOOL_RE.finditer(low):
        t = _TOOL_CANON.get(m.group(1), m.group(1))
        if t not in tools:
            tools.append(t)
    cache_word = bool(_CACHE_WORD.search(low))
    keep: list[str] = []
    for t in tools:
        if t == "docker":
            ok = verb in ("prune", "purge") or bool(re.search(r"\b(cache|data|images?|containers?|volumes?|build)\b",
                                                              low))
        elif t == "ollama":
            ok = bool(re.search(r"\b(models?|cache)\b", low)) or ":" in low
        elif t == "huggingface":
            ok = bool(re.search(r"\b(models?|cache|hub)\b", low))
        else:
            ok = cache_word or verb in ("clear", "clean", "purge", "prune", "empty", "linisin", "lilinisin")
        if ok:
            keep.append(t)
    if not keep:
        return None
    notes: list[str] = []
    if "gradle" in keep:
        keep.remove("gradle")
        notes.append(dev_caches.GRADLE_HINT)
    models: list[str] = []
    if "ollama" in keep or "huggingface" in keep:
        wanted = _model_tokens(text)
        for tool in ("ollama", "huggingface"):
            if tool not in keep:
                continue
            mine = [w for w in wanted if (w.startswith("models--") or "/" in w) == (tool == "huggingface")] \
                if len([x for x in ("ollama", "huggingface") if x in keep]) > 1 else wanted
            installed = dev_caches.items_for(ctx, tool)
            what = "Ollama model" if tool == "ollama" else "Hugging Face model"
            if installed is None:
                keep.remove(tool)
                notes.append(f"{'Ollama' if tool == 'ollama' else 'The Hugging Face hub'} isn't on this laptop, so "
                             f"there's no {what} to remove.")
                continue
            names = [i.name for i in installed]
            listing = ", ".join(f"{i.name} ({_size(i.size)})" for i in installed) or "none"
            if not mine:
                return ActionResult("cache_pick_model", f"Which {what}? Installed: {listing}. Say e.g. \"remove "
                                                        f"{'ollama' if tool == 'ollama' else 'hugging face'} model "
                                                        f"{names[0] if names else '<name>'}\".",
                                    reason=f"I only remove {what}s you name exactly, so I never remove the wrong one.")
            found, unknown = [], []
            for w in mine:
                hit = next((n for n in names if n == w), None)
                if hit is None and tool == "ollama":
                    hit = next((n for n in names if n == w + ":latest"), None)
                if hit is None and tool == "huggingface":
                    cand = w if w.startswith("models--") else "models--" + w.replace("/", "--")
                    hit = next((n for n in names if n.lower() == cand.lower()), None)
                (found if hit else unknown).append(hit or w)
            if unknown:
                return ActionResult("cache_unknown_model",
                                    f"I can't find {what} {', '.join(repr(u) for u in unknown)}. Installed: {listing}. "
                                    "Nothing changed.",
                                    reason=f"I only remove {what}s that are in the exact installed list.")
            models += [f for f in found if f not in models]
    if not keep:
        return ActionResult("cache_feedback", " ".join(notes) + " Nothing changed.",
                            reason="Linis only runs each tool's own clear command, and only for tools it found.")
    docker_all = "docker" in keep and bool(_DOCKER_ALL_RE.search(low))
    parts = []
    for t in keep:
        if t == "ollama":
            parts.append(f"remove the Ollama model(s) {', '.join(m for m in models if not m.startswith('models--'))}"
                         " (ollama rm)")
        elif t == "huggingface":
            parts.append(f"move the Hugging Face model folder(s) {', '.join(m for m in models if m.startswith('models--'))}"
                         " to the Recycle Bin")
        elif t == "docker":
            parts.append("prune Docker (docker system prune " + ("-a --volumes -f: this also removes unused images "
                                                                  "and volumes)" if docker_all else "-f)"))
        else:
            parts.append(f"clear the {t} cache ({_CMD_TEXT[t]})")
    text = ("I'll " + "; ".join(parts) + " — I'll show you the exact command and ask first for each one.")
    if notes:
        text += " " + " ".join(notes)
    options = {"days": None, "destination": None, "tools": keep, "models": models, "docker_all": docker_all}
    return ActionResult("cache_clear", text,
                        pending=Pending("cache_clear", summary="Clearing developer caches (you'll see each command "
                                                               "and confirm first)…", options=options),
                        reason="Caches are copies the tools download again when they need them. Linis only runs "
                               "each tool's own clear command, shows it to you, and asks first.")


def temp_caches_route(ctx: Context, conn: sqlite3.Connection, text: str) -> ActionResult | None:
    """"clean my temp files", "clear npm and pip cache", "remove ollama model llama3.1:8b", "prune docker"…
    None = not about temp files or developer caches."""
    low = _norm_text(text)
    m = _dev_imperative(low)
    if m is None:
        return None
    verb = m.group(1)
    if DEV_TOOL_RE.search(low):
        r = _cache_request(ctx, low, text, verb)
        if r is not None:
            return r
    if TEMP_RE.search(low) and "uninstall" not in low:
        return _temp_request(conn, low)
    return None


# --------------------------------------------------------------------------- #
# Big hidden files (hidden_files.py / system_helper.py, PRD S26).
# Always a Pending "system_action" that the terminal confirms (y/N + Windows' admin prompt);
# the reply states the action and the exact command. Linis never deletes these files itself.
# --------------------------------------------------------------------------- #
_SYS_CLI = {"hibernate_off": "linis system hibernate off", "hibernate_reduced": "linis system hibernate reduced",
            "hibernate_on": "linis system hibernate on", "wsl_shutdown": "linis system wsl-shutdown",
            "component_cleanup": "linis system update-cleanup",
            "open_storage_settings": "linis system update-downloads",
            "open_system_protection": "linis system restore-points --open",
            "reserved_off": "linis system reserved off", "reserved_on": "linis system reserved on",
            "measure_restore_points": "linis system restore-points",
            "clear_delivery_opt": "linis system delivery-cache"}


def system_cli_command(key: str, action: str, options: dict | None = None) -> str:
    """The ``linis system …`` command for a row's action (display only)."""
    if action == "compact_vhdx":
        o = options or {}
        return (f"linis system compact {key.split(':', 1)[-1]}" + (" --trim" if o.get("trim") else "")
                + (" --sparse" if o.get("sparse") else ""))
    return _SYS_CLI.get(action, f"linis system ({action})")


_SYS_HIB = re.compile(r"\b(hibernat\w*|hiberfil(?:\.sys)?|fast startup)\b")
_SYS_PAGE = re.compile(r"\b(page ?file(?:\.sys)?|paging file|swap ?file)\b")
_SYS_VHDX = re.compile(r"(?:\b|_)(vhdx|virtual (?:hard )?disks?|disk images?)\b")
_SYS_DISK = re.compile(r"\b(disks?|drives?|vhdx|images? file|virtual disks?)\b")
_SYS_WSL = re.compile(r"\b(wsl2?|linux|ubuntu|debian|kali|opensuse|fedora|arch|alpine)\b")
_SYS_DOCKER = re.compile(r"\bdocker\b")
_SYS_UPD_DL = re.compile(r"\b(update downloads?|downloaded updates?|softwaredistribution|update download folder)\b")
_SYS_UPD = re.compile(r"\b(windows ?update|update files?|update cache|winsxs|component store|old updates?|"
                      r"old windows components?)\b")
_SYS_RESERVED = re.compile(r"\breserved (?:storage|space)\b")
_SYS_DELIVERY = re.compile(r"\bdelivery optimi[sz]ation\b|\bdo cache\b")
_SYS_RESTORE = re.compile(r"\b(restore points?|shadow ?(?:copies|storage)|system protection)\b")

_SYS_DELETE = re.compile(r"(?<![\w-])(delete|remove|erase|trash|wipe|get rid of|i-?delete|burahin|bura|tanggalin|"
                         r"alisin)(?![\w])")
_SYS_OFF = re.compile(r"\b(turn(?:ed)? (?:it )?off|switch (?:it )?off|disable|deactivate|stop using|patayin|i-?off|"
                      r"off)\b")
_SYS_ON = re.compile(r"\b(turn (?:\w+ )?(?:back )?on|switch (?:\w+ )?(?:back )?on|enable|re-?enable|activate|"
                     r"buhayin|i-?on|ibalik)\b")
_SYS_SMALLER = re.compile(r"\b(smaller|shrink|reduce[d]?|liitan|paliitin|maliit)\b")
_SYS_COMPACT = re.compile(r"\b(compact\w*|shrink|reclaim|smaller|reduce|liitan|paliitin|i-?compact)\b")
_SYS_CLEAN = re.compile(r"\b(clean(?: ?up)?|clear|free(?: up)?|empty|purge|linisin|lilinisin|paki-?linis(?:in)?|"
                        r"delete|remove|i-?delete|burahin|tanggalin|alisin)\b")
_SYS_SHUTDOWN = re.compile(r"\b(shut ?down|shutdown|stop|close|turn off|patayin|i-?shutdown)\b")
_SYS_MEASURE = re.compile(r"\b(how (?:big|much|large)|size|measure|gaano kalaki|ilan|space)\b")
_SYS_TRIM = re.compile(r"\b(trim|fstrim)\b")
_SYS_SPARSE = re.compile(r"\b(sparse|auto-?shrink)\b")


def _sys_negated(low: str, m: re.Match) -> bool:
    before = [w.strip(",.!?") for w in low[:m.start()].split()][-3:]
    return any(w in _NEGATIONS or w.startswith("'di") for w in before)


def _sys_possible(row) -> str:
    parts = []
    for a in row.actions:
        if a.blocked:
            parts.append(f"{a.label.lower()} — not now: {a.blocked}")
        elif a.id == "compact_vhdx" and row.in_use:
            parts.append(f"{a.label.lower()} — not now: {row.in_use}")
        else:
            parts.append(f"{a.label.lower()} ({system_cli_command(row.key, a.id)})")
    return "; ".join(parts) or "nothing right now"


def _sys_feedback(name: str, text: str, reason: str, offer: Pending | None = None) -> ActionResult:
    return ActionResult(name, text, offer=offer, reason=reason)


def _sys_plan(ctx: Context, rows, key: str, action: str, options: dict | None = None,
              intro: str | None = None) -> ActionResult:
    """A system_action Pending when the action is valid now, else feedback with the reason (S19)."""
    from . import hidden_files as hf

    options = {k: True for k, v in (options or {}).items() if v}
    row = hf.by_key(rows, key)
    if row is None:
        return _sys_feedback("system_not_found", "I didn't find that on this laptop, so there's nothing to change. "
                                                 "Say \"linis system\" in a terminal to see the big hidden files "
                                                 "Linis found.", "Linis only acts on what it finds itself.")
    act = row.action(action)
    if act is None:
        lead = (row.note + " ") if row.note else ""
        return _sys_feedback("system_not_now", f"{lead}So I can't do that now. What I can do with {row.name}: "
                                               f"{_sys_possible(row)}. Nothing changed.",
                             f"Linis only offers what is possible in the current state ({row.note or row.name}).")
    dropped = [k for k in options if k not in act.options]
    for k in dropped:
        options.pop(k)
    try:
        hf.validate(rows, key, action, options)
    except ValueError as e:
        return _sys_feedback("system_not_now", f"I can't {act.label.lower()} right now: {e}. What I can do with "
                                               f"{row.name}: {_sys_possible(row)}. Nothing changed.",
                             f"{row.name}: {e}.")
    env = hf.default_env(ctx)
    pf = hf.preflight(env, action)
    if pf["block"]:
        return _sys_feedback("system_battery", f"{pf['block']} Then ask me again. Nothing changed.",
                             "Admin actions can't be stopped once started, so Linis blocks them on low battery.")
    if action == "compact_vhdx":
        v = hf.vhdx_for(env, key)
        cmds = [subprocess.list2cmdline(c) for c in hf.compact_commands(v, options)] if v else [act.command]
    elif action in hf.OPENERS:
        cmds = [f"open {hf.OPENERS[action]}"]
    else:
        cmds = [c.strip() for c in act.command.split(" ; ") if c.strip()]
    cmd_text = " then ".join(f"`{c}`" for c in cmds)
    label = act.label[0].lower() + act.label[1:]
    size = f" ({_size(row.size)})" if row.size else ""
    text = (intro + " " if intro else "") + f"I'll {label} — {row.name}{size}. Windows' own command: {cmd_text}."
    if act.frees_estimate:
        text += f" Frees about {_size(act.frees_estimate)}."
    if action == "wsl_shutdown":
        text += " Running Linux programs (and Docker) will stop."
    elif action not in hf.OPENERS:
        text += f" Trade-off: {row.tradeoff}"
    if dropped:
        text += f" ({', '.join(dropped)} isn't available for this disk, so I left it out.)"
    if act.undo:
        text += f" Undo: {act.undo}."
    text = text.replace("..", ".")
    if act.admin:
        text += f" I'll show you the details and ask first; Windows shows its admin prompt. {hf.NO_STOP}"
    else:
        text += " I'll ask first."
    if pf["warning"]:
        text += " " + pf["warning"]
    text += f" (Same as: {system_cli_command(key, action, options)})"
    pend = Pending("system_action", summary=f"{act.label} (you'll see the command and confirm first)…",
                   options={"key": key, "action": action, "options": options})
    return ActionResult("system_action", text, pending=pend,
                        reason=f"{row.what} Linis never deletes it itself; it uses Windows' own command, shows it to "
                               "you and asks first.")


def _sys_pick_disk(rows, low: str, docker: bool):
    """(row, feedback) for a disk named in the message."""
    disks = [r for r in rows if r.key.startswith("vhdx:")]
    if not disks:
        return None, _sys_feedback("system_not_found", "I didn't find a WSL or Docker disk image on this laptop, so "
                                                       "there's nothing to compact. Nothing changed.",
                                   "Linis only compacts disk images it finds itself (WSL distros, Docker Desktop).")
    ids = ", ".join(r.key[5:] for r in disks)
    if docker:
        mine = [r for r in disks if r.key.startswith("vhdx:docker")]
        pick = next((r for r in mine if r.key == "vhdx:docker-data"), mine[0] if mine else None)
        if pick is None:
            return None, _sys_feedback("system_not_found", f"I didn't find Docker Desktop's disk image on this laptop. "
                                                           f"Disks Linis found: {ids}. Nothing changed.",
                                       "Linis only compacts disk images it finds itself.")
        return pick, None
    named = [r for r in disks if not r.key.startswith("vhdx:docker")
             and (r.key[5:] in low or r.key[5:].replace("-", " ") in low)]
    if len(named) == 1:
        return named[0], None
    wsl = [r for r in disks if not r.key.startswith("vhdx:docker")]
    if len(wsl) == 1:
        return wsl[0], None
    if not wsl:
        return None, _sys_feedback("system_not_found", f"I didn't find a WSL disk image on this laptop. Disks Linis "
                                                       f"found: {ids}. Nothing changed.",
                                   "Linis only compacts disk images it finds itself.")
    return None, _sys_feedback("system_pick_disk", f"Which disk? Linis found: {ids}. Say e.g. \"compact "
                                                   f"{wsl[0].key[5:]} disk\".",
                               "I only act on the one disk you name, so I never compact the wrong one.")


def system_route(ctx: Context, conn: sqlite3.Connection, text: str) -> ActionResult | None:
    """"turn off hibernation", "shrink docker disk", "compact wsl", "clean windows update files",
    "delete pagefile" (feedback)… None = not about big hidden files."""
    low = _norm_text(text)
    hib, page = _SYS_HIB.search(low), _SYS_PAGE.search(low)
    vhdx, docker = _SYS_VHDX.search(low), _SYS_DOCKER.search(low)
    wsl = _SYS_WSL.search(low)
    disk_word = _SYS_DISK.search(low)
    upd_dl, upd = _SYS_UPD_DL.search(low), _SYS_UPD.search(low)
    reserved, delivery, restore = _SYS_RESERVED.search(low), _SYS_DELIVERY.search(low), _SYS_RESTORE.search(low)
    if not any((hib, page, vhdx, wsl, upd_dl, upd, reserved, delivery, restore)) and not (docker and disk_word):
        return None
    delete = _SYS_DELETE.search(low)
    if delete and _sys_negated(low, delete):
        return None

    from . import hidden_files as hf

    def rows():
        return hf.find(ctx)

    # ---- "delete pagefile / hiberfil.sys / the vhdx": never; explain the safe way
    if page and (delete or _SYS_OFF.search(low)):
        return _sys_feedback(
            "cant_pagefile", "I can't delete or turn off the page file (pagefile.sys): Windows uses it as extra "
                             "memory when RAM is full, and apps can crash without it. Linis never changes it. What I "
                             "can do instead: shrink other big hidden files — e.g. \"turn off hibernation\" "
                             "(powercfg /h off) or \"compact wsl\". Nothing changed.",
            "The page file is part of Windows' memory; deleting it can crash apps or Windows.")
    if hib and delete:
        rs = rows()
        res = _sys_plan(ctx, rs, "hibernation", "hibernate_off")
        offer = res.pending
        text = ("I won't delete hiberfil.sys myself — Windows owns it and would just make it again, and deleting it "
                "by hand can break Hibernate and Fast Startup. The safe way is Windows' own command `powercfg /h "
                "off`, which removes the file for you.")
        if offer is not None:
            text += " Say 'yes' and I'll show you the details and ask first (linis system hibernate off)."
        else:
            text += " " + res.text
        return _sys_feedback("cant_delete_hiberfil", text, "Linis never deletes Windows' hibernation file; "
                                                           "turning hibernation off removes it safely.", offer)
    if (vhdx or (disk_word and (docker or wsl))) and delete:
        rs = rows()
        pick, fb = _sys_pick_disk(rs, low, bool(docker))
        offer = None
        text = ("I won't delete a WSL/Docker disk image (.vhdx): it holds all of the Linux or Docker files, and "
                "deleting it loses them. The safe way is compacting it, which only gives back unused space.")
        if pick is not None:
            res = _sys_plan(ctx, rs, pick.key, "compact_vhdx")
            offer = res.pending
            text += (f" Say 'yes' and I'll show you the command and ask first ({system_cli_command(pick.key, 'compact_vhdx')})."
                     if offer is not None else " " + res.text)
        elif fb is not None:
            text += " " + fb.text
        return _sys_feedback("cant_delete_vhdx", text, "A disk image is a whole Linux/Docker drive; Linis never "
                                                       "deletes it, only compacts it with diskpart.", offer)

    # ---- hibernation
    if hib:
        if _SYS_SMALLER.search(low):
            return _sys_plan(ctx, rows(), "hibernation", "hibernate_reduced")
        on, off = _SYS_ON.search(low), _SYS_OFF.search(low)
        if on and not off:
            if _sys_negated(low, on):
                return None
            return _sys_plan(ctx, rows(), "hibernation", "hibernate_on")
        if off and not on:
            if _sys_negated(low, off):
                return None
            return _sys_plan(ctx, rows(), "hibernation", "hibernate_off")
        return None

    # ---- restore points (measure / open System Protection)
    if restore:
        if delete or _SYS_CLEAN.search(low):
            rs = rows()
            res = _sys_plan(ctx, rs, "restore_points", "open_system_protection")
            return _sys_feedback("cant_restore_points",
                                 "I don't delete restore points myself — they let you roll Windows back. You can "
                                 "change how much space they use in Windows' System Protection. Say 'yes' and I'll "
                                 "open it (linis system restore-points --open), or ask \"how big are my restore "
                                 "points?\".", "Restore points are Windows' safety net; Linis only measures them.",
                                 res.pending)
        if _SYS_MEASURE.search(low):
            return _sys_plan(ctx, rows(), "restore_points", "measure_restore_points")
        if re.search(r"\b(open|show)\b", low):
            return _sys_plan(ctx, rows(), "restore_points", "open_system_protection")
        return None

    # ---- reserved storage
    if reserved:
        on, off = _SYS_ON.search(low), _SYS_OFF.search(low)
        if on and not off:
            return _sys_plan(ctx, rows(), "reserved_storage", "reserved_on")
        if off or (delete or _SYS_CLEAN.search(low)):
            return _sys_plan(ctx, rows(), "reserved_storage", "reserved_off")
        return None

    # ---- Delivery Optimization
    if delivery:
        if _SYS_CLEAN.search(low):
            return _sys_plan(ctx, rows(), "delivery_opt", "clear_delivery_opt")
        return None

    # ---- WSL shutdown
    sd = _SYS_SHUTDOWN.search(low)
    if wsl and sd and not _SYS_COMPACT.search(low) and not _sys_negated(low, sd):
        rs = rows()
        row = next((r for r in rs if r.action("wsl_shutdown")), None)
        if row is None:
            return _sys_feedback("system_not_now", "WSL isn't using any disk Linis found right now, so there's nothing "
                                                   "to shut down. Nothing changed.",
                                 "Linis offers wsl --shutdown only when WSL is holding a disk it could compact.")
        return _sys_plan(ctx, rs, row.key, "wsl_shutdown")

    # ---- compact a disk image
    if (vhdx or wsl or (docker and disk_word)) and _SYS_COMPACT.search(low):
        rs = rows()
        pick, fb = _sys_pick_disk(rs, low, bool(docker))
        if pick is None:
            return fb
        return _sys_plan(ctx, rs, pick.key, "compact_vhdx",
                         {"trim": bool(_SYS_TRIM.search(low)), "sparse": bool(_SYS_SPARSE.search(low))})

    # ---- Windows Update
    if upd_dl and _SYS_CLEAN.search(low):
        return _sys_plan(ctx, rows(), "update_downloads", "open_storage_settings")
    if upd and _SYS_CLEAN.search(low):
        return _sys_plan(ctx, rows(), "component_store", "component_cleanup")
    return None


# --------------------------------------------------------------------------- #
# Small talk: answered at once, without the local AI
# --------------------------------------------------------------------------- #
HELP_REPLY = ("I can tell you what's using your space, which apps are big and what looks safe to clean, "
              "and I can start a cleanup, an uninstall, a cache clear or a Windows space fix. "
              "I always ask before changing anything. Try \"what's taking up space?\", "
              "\"biggest apps\" or \"clear temp files\".")
_SMALLTALK = (
    (re.compile(r"(?:hi|hello|hey|yo|good (?:morning|afternoon|evening)|kumusta|kamusta)(?: there| linis)?"),
     "Hi! Ask me what's using your space, or what's safe to clean."),
    (re.compile(r"(?:thanks|thank you|ty|salamat)(?: so much| a lot| linis| po)?"), "You're welcome."),
    (re.compile(r"(?:help|what can you do|what do you do|what can i (?:ask|say)|how can you help(?: me)?)"),
     HELP_REPLY),
)


def smalltalk(low: str) -> ActionResult | None:
    said = low.strip().rstrip("?!. ")
    for pattern, answer in _SMALLTALK:
        if pattern.fullmatch(said):
            return ActionResult("smalltalk", answer)
    return None


# --------------------------------------------------------------------------- #
# The router
# --------------------------------------------------------------------------- #
def route(ctx: Context, conn: sqlite3.Connection, text: str, memory: intents.Memory | None = None
          ) -> ActionResult | None:
    """Decide what an action request means. None = not an action (normal routing continues)."""
    if len(text) > 300:
        return None
    p = parse(text)
    low = _norm_text(text)
    talk = smalltalk(low)
    if talk is not None:
        return talk
    rest = _GREETING.sub("", low, count=1)
    for _ in range(4):
        m = _POLITE.match(rest) or _FILLER.match(rest)
        if not m or not m.group(0):
            break
        rest = rest[m.end():]
    rest = rest.strip()
    shots = screenshots_route(ctx, conn, text, p, memory)
    if shots is not None:
        return shots
    big = system_route(ctx, conn, text)          # before temp/caches: "delete docker data vhdx" is never a prune
    if big is not None:
        return big
    dev = temp_caches_route(ctx, conn, text)
    if dev is not None:
        return dev
    if not p.negated:
        short = _short_commands(rest.rstrip("?"))
        if short is not None:
            return short
        fm = FORCE_RE.match(rest)
        if fm:
            return _force_request(ctx, clean_obj(fm.group(1), "uninstall"))
    if p.verb is not None and p.negated and p.verb not in IMPOSSIBLE_VERBS:
        try:
            found = match_apps(_report(ctx), clean_obj(p.obj, p.verb).words)
        except Exception:
            found = []
        if len(found) == 1:
            return ActionResult("ack_keep", f"OK, I won't touch {found[0].name}. Nothing changed.",
                                reason="You asked me not to, so I left it alone.")
        return None
    if p.verb is None or p.negated or not p.imperative:
        return None
    if p.verb in IMPOSSIBLE_VERBS:
        return _impossible_verb(ctx, conn, p.verb, clean_obj(p.obj, p.verb))
    o = clean_obj(p.obj, p.verb)

    if BIN_RE.search(low) and not o.leftovers and p.verb in ("empty", "clear", "clean", "delete", "erase", "wipe", "remove", "trash"):
        return _recycle_bin(conn)
    if o.temp and p.verb != "uninstall":
        return _temp()
    rep = None
    try:
        rep = _report(ctx)
    except Exception:  # an apps report problem must not break the chat
        rep = None
    if o.leftovers and p.verb in ("empty", "delete", "remove", "clear", "clean", "erase", "trash", "wipe"):
        r = _leftovers(rep, o)
        if r is not None:
            return r
    if p.verb in ("clean", "delete", "remove", "clear", "empty", "get rid of", "trash") and o.junk:
        return _quick()
    if p.verb == "clean" and (o.ticked or not o.words) and not o.everything and not o.system:
        return _clean()
    if p.verb in ("delete", "remove", "trash") and o.ticked and not o.words[1:]:
        return _clean()

    found = match_apps(rep, o.words) if rep is not None else []
    if len(found) > 1:
        names = ", ".join(a.name for a in found[:8])
        return ActionResult("pick_app", f"Several installed apps match \"{' '.join(o.words)}\": {names}. "
                                        f"Which one? Say e.g. \"{p.verb} {found[0].name}\".",
                            reason="Several installed apps match that name, and I only act when exactly one "
                                   "app matches, so I never remove the wrong one.")
    if len(found) == 1:
        a = found[0]
        if o.cache_only or p.verb in CACHE_VERBS:
            return plan_cache(ctx, a, rep)
        return plan_remove(ctx, a, rep)

    if o.system or (o.everything and not o.words):
        return _system_feedback(o)
    if p.verb == "uninstall":
        q = " ".join(o.words) or o.text
        text = (f"I can't uninstall \"{q}\" because I can't find an installed app with that name. What I can "
                "do instead: show your apps by size (\"which apps take space?\"), or open Settings > Apps so you "
                "can look for it (say 'yes' and I'll do it).")
        return ActionResult("app_not_found", text, offer=APPS_SETTINGS,
                            reason=f"No installed app's name matches \"{q}\" in Windows' list of installed apps.")
    return None   # a file, a folder, or something for the model


def _force_request(ctx: Context, o: Obj) -> ActionResult:
    try:
        rep = _report(ctx)
    except Exception:
        rep = None
    found = match_apps(rep, o.words) if rep is not None else []
    q = " ".join(o.words) or o.text
    if len(found) > 1:
        names = ", ".join(a.name for a in found[:8])
        return ActionResult("pick_app", f"Several installed apps match \"{q}\": {names}. Which one? Say e.g. "
                                        f"\"force remove {found[0].name}\".",
                            reason="I only act when exactly one app matches, so I never remove the wrong one.")
    if not found:
        text = (f"I can't force remove \"{q}\" because I can't find an installed app with that name. What I can "
                "do instead: show your apps by size (\"which apps take space?\"), or open Settings > Apps so you "
                "can look for it (say 'yes' and I'll do it).")
        return ActionResult("app_not_found", text, offer=APPS_SETTINGS,
                            reason=f"No installed app's name matches \"{q}\" in Windows' list of installed apps.")
    return plan_force(ctx, found[0])


# --------------------------------------------------------------------------- #
# Follow-ups
# --------------------------------------------------------------------------- #
YES_RE = re.compile(r"^\s*(?:yes|y|yep|yup|yeah|ya|oo|opo|sige|ok|okay|sure|go|go ahead|do it|please do|"
                    r"yes please|ok go|sige na)\s*[.!]*\s*$", re.I)
WHY_RE = re.compile(r"^\s*(?:why|bakit|how come)(?:\s+(?:not|naman|hindi|po|can'?t you|won'?t you|is that|"
                    r"that|so|though))?\s*[?!.]*\s*$", re.I)


def is_yes(text: str) -> bool:
    return bool(YES_RE.match(text))


def is_why(text: str) -> bool:
    return bool(WHY_RE.match(text))


ACTING_TOOLS = {"mark", "unmark", "keep", "scan", "quick", "request_clean", "request_undo"}


def suggestions(ctx: Context, conn: sqlite3.Connection) -> list[str]:
    """3-5 concrete things the user can say that Linis will do."""
    out: list[str] = []
    try:
        rep = apps.load(ctx)
    except Exception:
        rep = None
    top = next((a for a in (rep.apps if rep else []) if a.can_uninstall and a.total > 0), None)
    if top:
        out.append(f"\"delete {top.name}\" (uses {_size(top.total)})")
    out.append("\"clear temp files\" (opens Windows' safe cleaner)")
    out.append("\"what can I clean?\" (files Linis has proof are unneeded)")
    try:
        from . import evidence

        sug = evidence.load(conn, min_confidence="high")
        if sug:
            out.append(f"\"tick {sug[0]['name']}\" ({_size(sug[0]['size'])})")
    except Exception:
        pass
    out.append("\"undo\" (bring back the last clean)")
    return out[:5]


def guard_text(ctx: Context, conn: sqlite3.Connection) -> str:
    return "\n\nI didn't change anything. Here's what I can do:\n" + "\n".join(
        f"- {s}" for s in suggestions(ctx, conn))
