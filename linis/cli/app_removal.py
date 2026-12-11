"""Removing an app (or only its cache), step by step, with the human deciding every step.

Used by ``linis apps uninstall`` and by the chat ("delete CapCut").

1. Show the plan and the choices: remove the app + all its data, remove the app but keep
   your own work (projects, saves...), or only clear its cache.
2. Start the app's OWN uninstaller (you click through it) and wait until Windows says it's gone.
3. Re-measure what's left, check it's safe (no running programs, no code projects, nothing
   shared with other apps), and move it to the Recycle Bin after your y.
   Anything too big for the bin would be deleted permanently: that needs the typed word ``delete``.
4. Offer to permanently delete ONLY those items from the bin (typed ``delete``), because the
   space only comes back then.
5. Report the real free space before and after.

Force remove (``force_flow``) is never the first choice: it's offered only after the app's own
uninstaller failed, didn't start, or left the app installed (or with ``linis apps uninstall --force``).
It moves the program folder, data and shortcuts to the Recycle Bin and removes Windows' uninstall
entry (with a backup), after your y. Programming tools need their exact name typed first; Windows
parts, drivers and shared runtimes are never removed.
"""

from __future__ import annotations

import os
import shutil
from typing import Callable

from rich.markup import escape
from rich.text import Text

from linis.core import apps, audit, cleanup, recyclebin

from .ui import console, human_size

Ask = Callable[[str], str]

MODES = {"1": "all", "2": "keep_work", "3": "cache"}


def _ask(prompt: str) -> str:
    try:
        return console.input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        return ""


def _yes(ask: Ask, q: str) -> bool:
    return ask(f"[warn]{q}[/] [y/N] ").strip().lower() in ("y", "yes", "oo", "sige")


def _typed_delete(ask: Ask, q: str) -> bool:
    return ask(f"[danger]{q}[/] Type [bold]delete[/] to confirm, or press Enter to keep: ").strip().lower() == "delete"


def _free(path: str) -> int:
    drive = os.path.splitdrive(os.path.abspath(path))[0] or "C:"
    try:
        return shutil.disk_usage(drive + "\\").free
    except OSError:
        return 0


def _drive(path: str) -> str:
    return os.path.splitdrive(os.path.abspath(path))[0] or "C:"


def _find(ctx, name: str) -> tuple[apps.AppsReport, apps.App | None]:
    rep = apps.load(ctx)
    if rep is None:
        rep = apps.build_report(ctx)
        apps.save(ctx, rep)
    found = apps.find(rep, name)
    exact = [a for a in found if a.name.lower() == name.lower()]
    pick = exact or found
    return rep, (pick[0] if len(pick) == 1 else None)


def _show_folders(items: list[apps.Leftover]) -> None:
    for lo in items:
        if lo.ok:
            console.print(f"  {human_size(lo.size):>10}  ", Text(lo.path, style="path"))
        else:
            console.print(f"  [muted]{'kept':>10}  [/]", Text(lo.path, style="muted"),
                          Text(f"  ({lo.reason})", style="muted"))


def plan_text(app: apps.App, targets: list[apps.Leftover], cache: list[apps.Leftover]) -> None:
    work = [w for lo in targets if lo.ok for w in lo.work]
    work_size = sum(s for _, s in work)
    console.print(f"[title]{escape(app.name)}[/]  total {human_size(app.total)}  ·  program "
                  f"{human_size(app.install_size)}  ·  cache/data {human_size(app.data_size)}")
    if work:
        console.print(f"[warn]Careful: {human_size(work_size)} of it is YOUR own work, not cache:[/]")
        for w, s in work:
            console.print(f"  {human_size(s):>10}  ", Text(w, style="path"))
    console.print("[muted]Choose:[/]")
    console.print(f"  [bold]1[/] Remove the app and ALL its data ({human_size(sum(lo.size for lo in targets if lo.ok))})"
                  + (" — including your work above" if work else ""))
    if work:
        console.print(f"  [bold]2[/] Remove the app but KEEP your work ({human_size(work_size)} stays)")
    console.print(f"  [bold]3[/] Only clear its cache ({human_size(sum(c.size for c in cache if c.ok))}); the app stays")
    console.print("  [bold]N[/] Cancel")
    console.print("[muted]Uninstalling can't be undone with linis undo. Leftover folders go to the Recycle Bin first.[/]")


def _leftover_paths(targets: list[apps.Leftover], mode: str) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    for lo in targets:
        if not lo.ok or not os.path.exists(lo.path):
            continue
        if mode == "keep_work" and lo.work:
            for p in apps.split_around(lo.path, [w for w, _ in lo.work]):
                out.append((p, apps.storage.measure(p)[0] if os.path.isdir(p) else os.path.getsize(p)))
        else:
            out.append((lo.path, apps.storage.measure(lo.path)[0]))
    return [(p, s) for p, s in out if s > 0 or os.path.isdir(p)]


def move_to_bin(ctx, conn, items: list[tuple[str, int]], label: str, ask: Ask) -> "cleanup.PathsResult | None":
    """Capacity checks, then y/N (or typed delete for what can't fit), then recycle. Returns None if cancelled."""
    if not items:
        console.print("[ok]Nothing left behind.[/]")
        return None
    procs = apps.running_in([p for p, _ in items])
    if procs:
        console.print("[warn]These programs are running from those folders. Close them first, then try again:[/]")
        for pid, exe in procs[:10]:
            console.print(f"  [muted]{pid}[/] ", Text(exe, style="path"))
        audit.log(ctx, "leftovers_blocked_running", label=label, processes=[e for _, e in procs[:10]])
        return None
    total = sum(s for _, s in items)
    cap = recyclebin.capacity(_drive(items[0][0]))
    too_big = [(p, s) for p, s in items if cap.nuke_on_delete or s > cap.max_bytes]
    fits = [(p, s) for p, s in items if (p, s) not in too_big]
    console.print(f"[title]{label}[/]: {human_size(total)} in {len(items)} item(s):")
    for p, s in items[:15]:
        console.print(f"  {human_size(s):>10}  ", Text(p, style="path"))
    if len(items) > 15:
        console.print(f"  [muted]… and {len(items) - 15} more[/]")
    allow: set[str] = set()
    if fits:
        evict = recyclebin.eviction_bytes(_drive(fits[0][0]), sum(s for _, s in fits))
        if evict > 0:
            console.print(f"[warn]This will push {human_size(evict)} of older items out of the Recycle Bin, "
                          "including undo data from earlier Linis cleanups.[/]")
        if not _yes(ask, f"Move {human_size(sum(s for _, s in fits))} to the Recycle Bin?"):
            fits = []
            console.print("[muted]Kept. Nothing was moved.[/]")
    if too_big:
        why = ("Your Recycle Bin is turned off, so" if cap.nuke_on_delete
               else f"{human_size(sum(s for _, s in too_big))} is too big for the Recycle Bin "
                    f"(it holds {human_size(cap.max_bytes)}), so")
        console.print(f"[danger]{why} this part would be deleted PERMANENTLY — no undo:[/]")
        for p, s in too_big:
            console.print(f"  {human_size(s):>10}  ", Text(p, style="path"))
        if _typed_delete(ask, "Delete it permanently?"):
            allow = {p for p, _ in too_big}
        else:
            too_big = []
            console.print("[muted]Kept those folders.[/]")
    todo = fits + too_big
    if not todo:
        return None
    console.print(f"[silver]{label}: moving…[/]")
    res = cleanup.recycle_paths(ctx, conn, todo, label=label, allow_permanent=allow)
    for p, s in res.moved:
        console.print(f"[ok]→ Recycle Bin[/] {human_size(s):>10}  ", Text(p, style="path"))
    for p, s in res.permanent:
        console.print(f"[danger]✗ deleted permanently[/] {human_size(s):>10}  ", Text(p, style="path"))
    for p, why in res.skipped:
        console.print(f"[warn]skipped[/] ", Text(p, style="path"), Text(f"  — {why}", style="muted"))
    return res


def offer_purge(ctx, conn, res, label: str, ask: Ask) -> None:
    if res is None or not res.moved:
        return
    size = sum(s for _, s in res.moved)
    console.print(f"Moved {human_size(size)} of {escape(label)} to the Recycle Bin. "
                  "Your disk space won't come back until they're gone from the bin.")
    if _typed_delete(ask, f"Permanently delete these {human_size(size)} from the Recycle Bin now? "
                          "This can't be undone, not even with linis undo."):
        pr = cleanup.purge_batch(ctx, conn, res.batch_id)
        console.print(f"[ok]Permanently deleted {human_size(pr.bytes_freed)} of Linis's own items "
                      "from the Recycle Bin.[/] [muted](Nothing else in your bin was touched.)[/]")
        for item in pr.missing:
            console.print("[muted]already gone from the bin:[/] ", Text(str(item if isinstance(item, str) else item[0]),
                                                                          style="path"))
    else:
        app_name = label.rsplit(" ", 1)[0]
        console.print(f"[muted]Kept in the Recycle Bin ({human_size(size)}). Say \"empty {escape(app_name)} leftovers\" "
                      "in the chat, or run  linis bin empty --linis-only , anytime to free the space.[/]")


def report_space(before: int, path: str, still_in_bin: int) -> None:
    after = _free(path)
    freed = max(0, after - before)
    drive = _drive(path)
    if freed > 0:
        console.print(f"[ok]Freed {human_size(freed)}[/] ({drive} now has {human_size(after)} free).")
    elif still_in_bin:
        console.print(f"0 B freed yet. {human_size(still_in_bin)} is in the Recycle Bin.")


def _typed_name(ask: Ask, app: apps.App, what: str = "remove") -> bool:
    """Programming tools: the user must type the app's exact name (with the warning first)."""
    console.print(f"[danger]{escape(app.name)} is a programming tool. Your code projects may use it; they can "
                  f"stop working if you {what} it.[/]")
    typed = ask(f"Type [bold]{escape(app.name)}[/] exactly to continue, or press Enter to cancel: ").strip()
    if typed != app.name:
        console.print(f"[warn]Linis won't uninstall {escape(app.name)} unless you type its exact name.[/] "
                      "Nothing changed.")
        return False
    return True


def remove_app_flow(ctx, conn, name: str, *, mode: str | None = None, ask: Ask = _ask) -> None:
    """The whole removal, every destructive step after the human's answer."""
    rep, app = _find(ctx, name)
    if app is None:
        found = apps.find(rep, name)
        console.print(f"[warn]{'Several apps match' if found else 'No installed app matches'} {escape(name)!r}.[/] "
                      + (", ".join(escape(a.name) for a in found[:8]) if found else "See them with  linis apps"))
        return
    block = apps.hard_block(app)
    dev = apps.is_dev_tool(app) and not block
    if mode == "cache":
        if app.protected and "no uninstaller" not in app.protected:
            console.print(f"[warn]🔒 Linis won't touch {escape(app.name)}: {escape(app.protected)}.[/]")
            return
    elif block:
        console.print(f"[warn]🔒 Linis won't uninstall {escape(app.name)}: {escape(block)}.[/]")
        return
    elif dev:
        if not _typed_name(ask, app):
            return
    elif app.protected:
        console.print(f"[warn]Linis can't start an uninstaller for {escape(app.name)}: {escape(app.protected)}.[/] "
                      "Nothing was changed.")
        _offer_force(ctx, conn, app, rep, ask)
        return
    typed = app.name if dev and mode != "cache" else ""
    targets = apps.removal_targets(ctx, app, report=rep)
    cache = apps.removal_targets(ctx, app, cache_only=True, report=rep)
    has_work = any(lo.work for lo in targets if lo.ok)
    if mode is None:
        plan_text(app, targets, cache)
        choice = ask("Your choice [1/2/3/N]: " if has_work else "Your choice [1/3/N]: ").strip().lower()
        mode = MODES.get(choice)
        if mode == "keep_work" and not has_work:
            mode = None
        if mode is None:
            console.print("[muted]Cancelled. Nothing changed.[/]")
            return
        if mode == "cache" and app.protected and "no uninstaller" not in app.protected:
            console.print(f"[warn]🔒 Linis won't touch {escape(app.name)}'s cache: {escape(app.protected)}.[/]")
            return
    if mode == "cache":
        return clear_cache_flow(ctx, conn, app, cache, ask)
    if not app.uninstall:
        console.print(f"[warn]{escape(app.name)} has no uninstaller Linis can start.[/] Nothing was changed.")
        _offer_force(ctx, conn, app, rep, ask, typed)
        return
    if not apps.still_installed(ctx, app.name):
        console.print(f"[warn]Windows no longer lists {escape(app.name)} under that exact name (it may have "
                      "updated). Nothing was changed. Refresh with  linis apps --refresh  and try again.[/]")
        return
    before = _free(targets[0].path if targets else str(ctx.home))
    console.print(f"[silver]Uninstalling {escape(app.name)}… follow the uninstaller's window.[/]")
    with console.status("[silver]Waiting for the uninstaller to finish (up to 5 minutes)…"):
        res = apps.uninstall(ctx, app, allow_dev_tool=True) if dev else apps.uninstall(ctx, app)
    if res.started and not res.gone:
        ask("[warn]Press Enter when the uninstaller window has closed.[/] ")
        res.gone = not apps.still_installed(ctx, app.name)
    if not res.started or not res.gone:
        console.print(f"[warn]{escape(res.message if not res.started else app.name + ' is still installed')}.[/] "
                      "Nothing else was deleted.")
        _offer_force(ctx, conn, app, rep, ask, typed)
        return
    console.print(f"[ok]{escape(app.name)} was uninstalled.[/]")
    targets = apps.removal_targets(ctx, app, report=rep)      # re-measure: the uninstaller may have removed some
    items = _leftover_paths(targets, mode)
    kept = [lo for lo in targets if not lo.ok]
    if kept:
        console.print("[muted]Linis keeps these:[/]")
        _show_folders(kept)
    if mode == "keep_work":
        for lo in targets:
            for w, s in lo.work:
                console.print(f"[ok]kept your work[/] {human_size(s):>10}  ", Text(w, style="path"))
    label = f"{app.name} leftovers"
    moved = move_to_bin(ctx, conn, items, label, ask)
    offer_purge(ctx, conn, moved, label, ask)
    in_bin = sum(s for _, s in moved.moved) if moved else 0
    if moved and getattr(moved, "batch_id", None) and cleanup_status(conn, moved.batch_id) in ("purged", "partly_purged"):
        in_bin = 0
    report_space(before, targets[0].path if targets else str(ctx.home), in_bin)
    apps.save(ctx, apps.build_report(ctx))


def _offer_force(ctx, conn, app: apps.App, rep, ask: Ask, typed_name: str = "") -> None:
    """After the official uninstaller failed / didn't start / left the app installed."""
    if apps.hard_block(app):
        return
    if _yes(ask, f"Force remove {app.name} instead? (Linis shows you everything first)"):
        force_flow(ctx, conn, app, rep=rep, ask=ask, typed_name=typed_name)
    else:
        console.print(f"[muted]OK. You can run  linis apps uninstall \"{escape(app.name)}\" --force  later.[/]")


_KIND = {"program": "program", "data": "data", "shortcut": "shortcut"}


def force_plan_text(fp, app: apps.App) -> None:
    ok = [i for i in fp.items if i.ok]
    kept = [i for i in fp.items if not i.ok]
    console.print(f"[title]Force remove {escape(app.name)}[/]  [muted]({human_size(fp.total)})[/]")
    console.print("[muted]Its own uninstaller is skipped. Everything below goes to the Recycle Bin, so Undo can "
                  "bring it back.[/]")
    for i in ok:
        console.print(f"  {human_size(i.size):>10}  [muted]{_KIND.get(i.kind, i.kind):<8}[/] ", Text(i.path, style="path"))
    if fp.registry_key:
        console.print("  [muted]registry  Windows' uninstall entry (a backup is saved so Undo can restore it)[/]")
    if fp.work:
        console.print(f"[ok]Your projects stay ({human_size(sum(s for _, s in fp.work))}):[/]")
        for w, s in fp.work:
            console.print(f"  {human_size(s):>10}  ", Text(w, style="path"))
    if kept:
        console.print("[muted]Linis won't touch:[/]")
        for i in kept:
            console.print(f"  [muted]{'kept':>10}  [/]", Text(i.path, style="muted"), Text(f"  ({i.reason})", style="muted"))
    if fp.needs_admin:
        console.print("[warn]Windows will ask for admin permission (it's in Program Files).[/]")


def force_flow(ctx, conn, app: apps.App | str, *, rep=None, ask: Ask = _ask, typed_name: str = ""):
    """Force remove: plan, y/N, typed name for programming tools, typed delete for what can't fit the bin.

    ``typed_name``: the exact name the user already typed earlier in the same flow (not asked twice)."""
    from linis.core import force_remove as fr

    if isinstance(app, str):
        rep, found = _find(ctx, app)
        if found is None:
            many = apps.find(rep, app)
            console.print(f"[warn]{'Several apps match' if many else 'No installed app matches'} {escape(app)!r}.[/] "
                          + (", ".join(escape(a.name) for a in many[:8]) if many else "See them with  linis apps"))
            return None
        app = found
    block = apps.hard_block(app)
    if block:
        console.print(f"[warn]🔒 Linis won't remove {escape(app.name)}, not even by force: {escape(block)}.[/]")
        return None
    fp = fr.plan(ctx, app, report=rep)
    if fp.blocked:
        console.print(f"[warn]🔒 Linis won't force remove {escape(app.name)}: {escape(fp.blocked)}.[/]")
        return None
    if fp.running:
        console.print(f"[warn]{escape(app.name)} is running. Close these, then try again:[/]")
        for exe in fp.running[:10]:
            console.print("  ", Text(str(exe), style="path"))
        return None
    if not [i for i in fp.items if i.ok] and not fp.registry_key:
        console.print(f"[ok]Nothing of {escape(app.name)} is left for Linis to remove.[/]")
        return None
    force_plan_text(fp, app)
    typed = typed_name.strip() if typed_name and typed_name.strip() == app.name else ""
    if (fp.typed_name_required or apps.is_dev_tool(app)) and not typed:
        console.print(f"[danger]{escape(app.name)} may be used by your code projects; they can stop working.[/]")
        typed = ask(f"Type [bold]{escape(app.name)}[/] exactly to continue, or press Enter to cancel: ").strip()
        if typed != app.name:
            console.print("[muted]Cancelled. Nothing changed.[/]")
            return None
    if not _yes(ask, f"Force remove {app.name} ({human_size(fp.total)} to the Recycle Bin)?"):
        console.print("[muted]Cancelled. Nothing changed.[/]")
        return None
    confirm_delete = False
    if fp.too_big:
        console.print(f"[danger]{human_size(sum(s for _, s in fp.too_big))} is too big for the Recycle Bin, so this "
                      "part would be deleted PERMANENTLY — no undo:[/]")
        for p, s in fp.too_big:
            console.print(f"  {human_size(s):>10}  ", Text(p, style="path"))
        confirm_delete = _typed_delete(ask, "Delete it permanently?")
        if not confirm_delete:
            console.print("[muted]Those stay where they are.[/]")
    where = fp.program_folder or next((i.path for i in fp.items if i.ok), None) or str(ctx.home)
    before = _free(where)
    console.print(f"[silver]Force removing {escape(app.name)}…[/]")
    try:
        res = fr.run(ctx, conn, app, typed_name=typed, confirm_delete=confirm_delete, report=rep)
    except fr.ForceRefused as e:
        console.print(f"[warn]{escape(str(e))}[/]")
        return None
    if res.cancelled:
        console.print("[warn]You declined the admin prompt. Nothing was changed.[/]")
        return res
    for p, s in res.moved:
        console.print(f"[ok]→ Recycle Bin[/] {human_size(s):>10}  ", Text(p, style="path"))
    for p, s in res.permanent:
        console.print(f"[danger]✗ deleted permanently[/] {human_size(s):>10}  ", Text(p, style="path"))
    for p, why in res.skipped:
        console.print("[warn]skipped[/] ", Text(p, style="path"), Text(f"  — {why}", style="muted"))
    if res.registry_removed:
        console.print("[ok]Removed Windows' uninstall entry[/] [muted](a backup is saved; Undo restores it)[/]")
    if res.message:
        console.print(escape(res.message))
    label = f"{app.name} files"
    if res.batch_id:
        offer_purge(ctx, conn, res, label, ask)
    in_bin = sum(s for _, s in res.moved)
    if res.batch_id and cleanup_status(conn, res.batch_id) in ("purged", "partly_purged"):
        in_bin = 0
    report_space(before, where, in_bin)
    apps.save(ctx, apps.build_report(ctx))
    return res


def cleanup_status(conn, batch_id: int) -> str | None:
    row = conn.execute("SELECT status FROM batches WHERE id = ?", (batch_id,)).fetchone()
    return row["status"] if row else None


def clear_cache_flow(ctx, conn, app: apps.App, cache: list[apps.Leftover] | None, ask: Ask) -> None:
    cache = cache if cache is not None else apps.removal_targets(ctx, app, cache_only=True)
    procs = apps.running_in(apps.app_folders(app))
    if procs:
        console.print(f"[warn]{escape(app.name)} is running. Close it first (its cache is in use), then ask again.[/]")
        for pid, exe in procs[:5]:
            console.print(f"  [muted]{pid}[/] ", Text(exe, style="path"))
        return
    items = [(lo.path, lo.size) for lo in cache if lo.ok and os.path.exists(lo.path)]
    if not items:
        kept = [lo for lo in cache if not lo.ok]
        if kept:
            console.print(f"[warn]Linis won't clear {escape(app.name)}'s cache: {escape(kept[0].reason)}.[/] "
                          "Use the app's own setting instead (most apps have 'Clear cache' in Settings).")
        else:
            console.print(f"[ok]{escape(app.name)} has no cache to clear.[/]")
        return
    before = _free(items[0][0])
    console.print(f"[silver]Clearing {escape(app.name)}'s cache…[/] [muted]Your projects and settings stay.[/]")
    label = f"{app.name} cache"
    moved = move_to_bin(ctx, conn, items, label, ask)
    offer_purge(ctx, conn, moved, label, ask)
    in_bin = sum(s for _, s in moved.moved) if moved else 0
    if moved and cleanup_status(conn, moved.batch_id) in ("purged", "partly_purged"):
        in_bin = 0
    report_space(before, items[0][0], in_bin)


def empty_leftovers_flow(ctx, conn, name: str, ask: Ask = _ask) -> None:
    batches = cleanup.kept_in_bin(conn, label_contains=name)
    if not batches:
        console.print(f"[muted]No {escape(name)} leftovers from Linis are in the Recycle Bin.[/]")
        return
    for b in batches:
        bid = b["id"] if isinstance(b, dict) else getattr(b, "id", None)
        size = b.get("bytes", 0) if isinstance(b, dict) else getattr(b, "bytes", 0)
        label = (b.get("label") if isinstance(b, dict) else getattr(b, "label", "")) or name
        if _typed_delete(ask, f"Permanently delete {escape(label)} ({human_size(size)}) from the Recycle Bin?"):
            pr = cleanup.purge_batch(ctx, conn, bid)
            console.print(f"[ok]Permanently deleted {human_size(pr.bytes_freed)}.[/]")
        else:
            console.print("[muted]Kept in the Recycle Bin.[/]")
