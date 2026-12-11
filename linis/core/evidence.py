"""Evidence: decide what to *suggest* for cleanup, with confidence and reasons.

Principle: suggest only with proof.

    high    exact duplicate (a kept copy exists) · unfinished download ·
            installer whose app is installed · .zip verified as fully extracted ·
            Thumbs.db
    medium  old installer with no matching app · installer matched only by
            download site · leftover Office lock file · crash dump
    low     big file not modified for a long time · .rar/.7z that looks extracted

Then every candidate goes through ``safety.check_path``. Anything blocked, in
a code folder, in Documents, recent, open, or important-looking is dropped —
it may still be marked by hand, but Linis will never *suggest* it. Files you
told Linis to keep (``linis keep``) are dropped too.

This module only writes to the ``files.label`` and ``suggestions`` tables.
"""

from __future__ import annotations

import fnmatch
import json
import os
import sqlite3
import time
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Collection

from . import classifier, db, installed_apps, safety, scanner, summarize
from .config import Context

RANK = {"high": 3, "medium": 2, "low": 1}
MB = 1024 * 1024


@dataclass
class Suggestion:
    file_id: int
    path: str
    size: int
    label: str
    confidence: str
    kind: str
    reasons: list[str] = field(default_factory=list)
    keeper_id: int | None = None
    summary: str = ""


# --------------------------------------------------------------------------- #
# Proof checks
# --------------------------------------------------------------------------- #
def verify_extracted_zip(zip_path: str | Path) -> Path | None:
    """Return the folder if EVERY file in the zip exists there with the same size."""
    zp = Path(zip_path)
    stem = zp.stem
    candidates = [zp.parent / stem]
    if stem.endswith(")") and " (" in stem:  # "project (1).zip" -> "project"
        candidates.append(zp.parent / stem.rsplit(" (", 1)[0])
    folders = [c for c in candidates if c.is_dir() and not c.is_symlink()]
    if not folders:
        return None
    try:
        with zipfile.ZipFile(zp) as z:
            entries = [i for i in z.infolist() if not i.is_dir()]
    except (OSError, zipfile.BadZipFile, RuntimeError):
        return None
    if not entries:
        return None
    tops = {i.filename.replace("\\", "/").split("/", 1)[0] for i in entries}
    for folder in folders:
        layouts = [folder]
        if len(tops) == 1:
            only = next(iter(tops))
            layouts.append(folder.parent)       # zip "project/..." extracted next to it
            layouts.append(folder / only)       # extracted into "project/project/..."
        for base in layouts:
            ok = True
            for i in entries:
                target = base / i.filename.replace("/", os.sep)
                try:
                    if target.stat().st_size != i.file_size:
                        ok = False
                        break
                except OSError:
                    ok = False
                    break
            if ok:
                return folder
    return None


def is_kept(row, keeps: list[sqlite3.Row]) -> bool:
    path = os.path.normcase(row["path"])
    name = row["name"].lower()
    for k in keeps:
        if k["path"] and os.path.normcase(k["path"]) == path:
            return True
        if k["pattern"]:
            pat = k["pattern"].lower()
            if fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(path.lower(), pat):
                return True
        if k["partial_hash"] and k["size"] == row["size"]:
            ph = row["partial_hash"]
            if ph is None and not row["cloud_only"]:
                try:
                    ph = scanner.partial_hash(row["path"])
                except OSError:
                    continue
            if ph == k["partial_hash"]:
                return True
    return False


# --------------------------------------------------------------------------- #
# Refresh
# --------------------------------------------------------------------------- #
def refresh(ctx: Context, conn: sqlite3.Connection, *, now: float | None = None) -> list[Suggestion]:
    return refresh_detailed(ctx, conn, now=now)[0]


def refresh_detailed(
    ctx: Context, conn: sqlite3.Connection, *, now: float | None = None, allow_recent: Collection[int] = (),
) -> tuple[list[Suggestion], list[Suggestion]]:
    """Like ``refresh``, and also return the would-be suggestions for ``allow_recent`` files
    that were held back ONLY because they are recent (not open, not protected in any other way).

    The Downloads watcher uses this for files it just saw arrive: same evidence, same
    reasons — but they are never stored as suggestions (``linis review`` still waits
    ``recent_days`` before suggesting them).
    """
    now = now or time.time()
    allow_recent = set(allow_recent)
    recent_only: list[Suggestion] = []
    settings = db.all_settings(conn)
    roots = safety.scan_roots(ctx, conn)
    apps = installed_apps.list_installed(ctx)

    # 1. Labels.
    rows = conn.execute("SELECT * FROM files").fetchall()
    label_updates = []
    files: dict[int, dict] = {}
    for r in rows:
        d = dict(r)
        lab = classifier.label(d["name"], d["path"], ctx)
        if lab != d["label"]:
            label_updates.append((lab, d["id"]))
        d["label"] = lab
        files[d["id"]] = d
    conn.executemany("UPDATE files SET label = ? WHERE id = ?", label_updates)

    cands: dict[int, Suggestion] = {}

    def add(f: dict, confidence: str, kind: str, reason: str, *, keeper: int | None = None, summary: str = "") -> None:
        s = cands.get(f["id"])
        if s is None:
            cands[f["id"]] = Suggestion(f["id"], f["path"], f["size"], f["label"], confidence, kind,
                                         [reason], keeper, summary)
            return
        s.reasons.append(reason)
        if RANK[confidence] > RANK[s.confidence]:
            s.confidence, s.kind, s.keeper_id = confidence, kind, keeper
            s.summary = summary or s.summary

    age_days = lambda f: (now - f["mtime_ns"] / 1e9) / 86400  # noqa: E731

    for f in files.values():
        name, ext, lab = f["name"], f["ext"], f["label"]
        lower = name.lower()

        # 2. Junk.
        if ext == ".download" and classifier.webpage_folder(f["path"]) is not None:
            # "Save page as" stores scripts as *.js.download. If the page still exists the
            # file is skipped in step 7; if the page is gone, it's an orphaned leftover.
            add(f, "medium", "webpage",
                f"Leftover from a saved web page — {classifier.webpage_folder(f['path']).name} has no .html page next to it")
        elif ext in classifier.PARTIAL:
            what = "Temporary file" if ext in (".tmp", ".temp") else "Unfinished download"
            add(f, "high", "partial", f"{what} — it can't be opened as-is")
        elif lower == "thumbs.db":
            add(f, "high", "junk", "Windows thumbnail cache — Windows rebuilds it when needed")
        elif lower.startswith("~$") and f["size"] < 4096:
            add(f, "medium", "junk", "Leftover Office lock file from a document that was open")
        elif ext == ".dmp":
            add(f, "medium", "junk", "Crash dump — only useful for debugging a crash")

        # 3. Installers.
        if lab == "installer":
            origin = None if f["cloud_only"] else installed_apps.download_origin(f["path"])
            m = installed_apps.match_installer(name, apps, origin)
            src = f" · from {origin}" if origin else ""
            if m and m.via == "filename":
                add(f, "high", "installer", f"Installer for {m.app}, which is already installed",
                    summary=f"Installer · {m.app}{src} · {summarize.age_text(now - f['mtime_ns'] / 1e9)} · {m.app} is installed")
            elif m:
                add(f, "medium", "installer", f"Downloaded from {origin}; {m.app} is installed (matched by site, not name)",
                    summary=f"Installer{src} · {m.app} is installed")
            elif age_days(f) >= settings["installer_age_days"]:
                add(f, "medium", "installer",
                    f"Installer {int(age_days(f))} days old; no matching installed app — you may still need it",
                    summary=f"Installer{src} · {summarize.age_text(now - f['mtime_ns'] / 1e9)} · app not found")

        # 4. Archives.
        if lab == "archive" and not f["cloud_only"]:
            if ext == ".zip":
                folder = verify_extracted_zip(f["path"])
                if folder is not None:
                    ov = summarize.zip_overview(f["path"]) or {}
                    rel = folder.name
                    add(f, "high", "archive", f"Every file inside is already extracted in .\\{rel}\\",
                        summary=f"ZIP · {ov.get('files', '?')} files"
                                + (f", mostly {ov['top_ext']}" if ov.get("top_ext") else "")
                                + (f" · looks like {ov['kind']}" if ov.get("kind") else "")
                                + f" · already extracted to .\\{rel}\\")
            else:
                sibling = Path(f["path"]).with_suffix("")
                if sibling.is_dir():
                    add(f, "low", "archive", f"Looks extracted to .\\{sibling.name}\\ (can't verify {ext} contents)")

        # 5. Large and old.
        if f["size"] >= settings["large_file_mb"] * MB and age_days(f) >= settings["large_file_age_days"]:
            add(f, "low", "large_old",
                f"Large ({summarize.size_text(f['size'])}) and not modified in {int(age_days(f) // 30)} months")

    # 6. Duplicates (full-hash groups).
    groups: dict[str, list[dict]] = defaultdict(list)
    for f in files.values():
        if f["full_hash"] and not f["cloud_only"] and f["size"] > 0:
            groups[f["full_hash"]].append(f)
    for h, group in groups.items():
        if len(group) < 2:
            continue
        group.sort(key=lambda f: (classifier.folder_rank(f["path"], ctx), not f["ext"], f["ctime_ns"],
                                  len(f["name"]), f["path"].lower()))
        keeper = group[0]
        keeper_rel = _short(keeper["path"], ctx)
        for f in group[1:]:
            add(f, "high", "duplicate", f"Exact copy of {keeper_rel} (that copy stays)",
                keeper=keeper["id"], summary=f"Same as {keeper_rel} (kept)")

    # 6b. Screenshots the Screenshot Analyzer looked at (screens.py). Receipts, school, IDs, code,
    #     errors, documents and anything personal are never suggested (S22).
    from . import screens as _screens

    shots = {fid: d for fid, d in _screens.screen_rows(conn).items() if fid in files}
    usable = {fid: d for fid, d in shots.items() if not _screens.keep_reason(d["tags"], bool(d["personal"]))}
    by_dims: dict[tuple, list[int]] = defaultdict(list)
    for fid, d in shots.items():
        by_dims[(d["width"], d["height"])].append(fid)
    for fid, d in usable.items():
        f = files[fid]
        cap = f' · "{d["caption"]}"' if d.get("caption") else ""
        summary = f"Screenshot · {', '.join(d['tags'][:2])}{cap}"
        if d["blank"] and not (d["ocr_text"] or "").strip():
            add(f, "medium", "screenshot", "Blank or nearly blank screenshot", summary=summary)
        # near-duplicate: same picture AND same text; the newest (then largest) copy stays
        group = [g for g in by_dims[(d["width"], d["height"])] if g != fid and _screens.near_duplicate(d, shots[g])]
        if group:
            members = sorted(group + [fid], key=lambda i: (-files[i]["mtime_ns"], -files[i]["size"], i))
            keeper = members[0]
            if keeper != fid and fid in usable:
                add(f, "medium", "screenshot",
                    f"Almost the same as {_short(files[keeper]['path'], ctx)} (that one stays)",
                    keeper=keeper, summary=summary)
        if d["tags"] and set(d["tags"]) <= _screens.LOW_TAGS and age_days(f) >= 30:
            add(f, "low", "screenshot",
                f"{' / '.join(t.capitalize() for t in d['tags'])} screenshot, {int(age_days(f))} days old",
                summary=summary)

    # 7. Filter: kept by you, or not safe to *suggest*.
    keeps = conn.execute("SELECT * FROM keeps").fetchall()
    out: list[Suggestion] = []
    page_cache: dict[str, bool] = {}
    for fid, s in cands.items():
        f = files[fid]
        if keeps and is_kept(f, keeps):
            continue
        parent = str(Path(f["path"]).parent)
        if parent not in page_cache:
            page_cache[parent] = classifier.saved_webpage(f["path"]) is not None
        if page_cache[parent]:
            continue  # part of a saved web page: removing it breaks the page
        v = safety.check_path(f["path"], ctx, roots=roots, recent_days=settings["recent_days"])
        target = out
        if not v.suggestable:
            only_recent = (fid in allow_recent and v.ok and (v.soft & v.NO_SUGGEST) == {"recent"}
                           and not any("currently open" in w for w in v.warnings))
            if not only_recent:
                continue
            target = recent_only
        if not s.summary:
            s.summary = summarize.facts_line(f, now=now)
        if "onedrive" in v.soft:
            s.reasons.append("Synced to OneDrive — deleting also removes the cloud copy")
        target.append(s)

    conn.execute("DELETE FROM suggestions")
    conn.executemany(
        "INSERT INTO suggestions(file_id, confidence, kind, reasons, keeper_id, summary) VALUES (?,?,?,?,?,?)",
        [(s.file_id, s.confidence, s.kind, json.dumps(s.reasons), s.keeper_id, s.summary) for s in out],
    )
    conn.commit()
    order = lambda s: (-RANK[s.confidence], -s.size)  # noqa: E731
    return sorted(out, key=order), sorted(recent_only, key=order)


def _short(path: str, ctx: Context) -> str:
    p = Path(path)
    for name in ("Downloads", "Desktop", "Documents", "Pictures", "Videos"):
        f = ctx.folders.get(name)
        if f is not None:
            try:
                return str(Path(name) / p.relative_to(f))
            except ValueError:
                continue
    return str(p)


def load(conn: sqlite3.Connection, *, min_confidence: str = "medium") -> list[dict]:
    rows = conn.execute(
        """SELECT s.*, f.path, f.name, f.size, f.label, f.mtime_ns, f.onedrive, f.cloud_only, f.ext
           FROM suggestions s JOIN files f ON f.id = s.file_id"""
    ).fetchall()
    out = []
    for r in rows:
        if RANK[r["confidence"]] < RANK[min_confidence]:
            continue
        d = dict(r)
        d["reasons"] = json.loads(d["reasons"])
        out.append(d)
    order = {"installer": 0, "duplicate": 1, "partial": 2, "archive": 3, "junk": 4, "large_old": 5}
    return sorted(out, key=lambda d: (-RANK[d["confidence"]], order.get(d["kind"], 9), -d["size"]))
