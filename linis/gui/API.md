# Linis desktop app — JS ⇄ Python contract

The window is a pywebview window (Edge WebView2). The page calls Python through
`window.pywebview.api.<method>(...)`, which returns a Promise of plain JSON.
There is **no web server and no port**.

Every method returns an object. On failure it returns `{"error": "plain words"}`;
the UI shows it in a toast and changes nothing.

**Safety lives in Python, never in JS.** The UI never sends file paths to delete.
It sends an app name, a mode, or IDs, and Python recomputes and re-checks everything:
protection, still installed, running programs, Recycle Bin capacity. Permanent
deletion needs the literal string `"delete"` typed by the user and passed as
`confirm`.

Sizes are bytes (int). Times are unix seconds (float) or null.

## Overview
`overview()` returns:
```json
{"version": "0.7.0",
 "disk": {"drive": "C:", "total": 0, "free": 0, "used": 0},
 "last_scan": {"when": 0, "files": 0} | null,
 "suggestions": {"high": {"count": 0, "bytes": 0}, "medium": {...}, "low": {...}},
 "ticked": {"count": 0, "bytes": 0},
 "bin": {"linis_bytes": 0, "batches": 0},
 "top_apps": [{"name": "", "total": 0, "can_uninstall": true}],
 "top_folders": [{"path": "", "size": 0, "hint": ""}]}
```

## Storage
- `storage_report(refresh=false)` returns `{"created_at", "sections": [{"title", "rows": [{"path", "size", "hint", "estimated"}]}]}`
- `folder(path)` returns `{"path", "parent", "summary", "size", "items": [{"name", "path", "is_dir", "size", "summary", "can_clean", "estimated"}]}`. Read-only. Folders come first, biggest first.

## Apps
- `apps_list(refresh=false)` returns `{"measured_at", "total", "apps": [{"name", "publisher", "version", "total", "program", "data", "last_active", "protected", "hint", "can_uninstall", "dev_tool", "hard_block", "can_force", "has_uninstaller"}]}`
  - `dev_tool` (bool): a programming tool (Python, VS Code, Node, Git...). It can be removed only after the user types the app's exact name; `can_uninstall` stays false for it.
  - `hard_block` (string or null): why the app can never be removed, not even by force (Windows parts, drivers, shared runtimes).
  - `can_force` (bool): `hard_block` is null. Force remove may be offered, but only after the official uninstaller failed, didn't start, or left the app installed (or when the app has no uninstaller).
  - `has_uninstaller` (bool): Windows lists an uninstall command for it.
- `app_plan(name)` returns `{"name", "total", "program", "data", "protected", "hint", "can_uninstall", "dev_tool", "hard_block", "can_force", "has_uninstaller", "work": [{"path", "size"}], "targets": [{"path", "size", "ok", "reason"}], "cache": [{"path", "size", "ok", "reason"}], "cache_total", "running": ["exe"]}`
- `app_uninstall(name, typed_name="")` starts the app's OWN uninstaller and waits up to 5 minutes for Windows to drop it. Returns `{"started", "gone", "message"}`. It refuses hard-blocked and other protected apps, and refuses an app no longer listed under that exact name. A programming tool is allowed only when `typed_name` equals the app's exact name (case-sensitive, surrounding spaces ignored). A cancelled uninstaller (admin prompt declined) returns `started: true, gone: false`.
- `app_is_installed(name)` returns `{"installed": bool}`
- `leftovers(name, mode)` takes mode `all`, `keep_work` or `cache`. It returns a preview only, `{"items": [{"path", "size"}], "total", "too_big": [{"path", "size"}], "evict_bytes", "bin_off", "running": ["exe"], "kept": [{"path", "reason"}]}`. Modes `all` and `keep_work` return an error while the app is still installed. Mode `cache` returns an error while the app is running.
- `move_leftovers(name, mode, confirm="")` repeats every check, then moves the items to the Recycle Bin. Items too big for the bin are deleted permanently only when `confirm == "delete"`; otherwise they are skipped. Returns `{"batch_id", "moved": [{"path", "size"}], "permanent": [...], "skipped": [{"path", "reason"}], "moved_bytes", "free_before", "free_after"}`

### Force remove
Never the first choice. The page offers it (a secondary "Force remove…" button) only after
`app_uninstall` didn't start, failed, or the app is still installed, and never when `can_force` is false.
The page sends only the app name and the words the user typed, never paths.

- `force_plan(name)` is read-only. Returns
  `{"name", "app", "program_folder", "items": [{"path", "size", "kind": "program"|"data"|"shortcut", "ok", "reason"}], "work": [{"path", "size"}], "registry_key", "running": ["exe"], "needs_admin", "blocked", "typed_name_required", "total", "too_big": [{"path", "size"}], "free_now", "dev_tool", "hard_block", "can_force", "has_uninstaller"}`.
  `work` is the user's own work that stays. `items` with `ok: false` are kept (with `reason`). `needs_admin`: Windows will show its admin prompt. `blocked`: the reason it can't be force removed.
- `force_remove(name, typed_name="", confirm="")` recomputes everything and re-checks it (hard block, app running, exact typed name for programming tools, nothing to do), then moves the items to the Recycle Bin and removes Windows' uninstall entry (a backup is saved so Undo can restore it). Items in `too_big` are deleted permanently only when `confirm == "delete"`. Returns
  `{"batch_id", "moved": [{"path", "size"}], "permanent": [...], "skipped": [{"path", "reason"}], "registry_removed", "cancelled", "message", "moved_bytes", "free_before", "free_after"}`.
  `cancelled: true` means the admin prompt was declined and nothing was changed. A refusal returns `{"error"}` and nothing was changed.

## Recycle Bin (Linis's own items only)
- `bin_list()` returns `{"batches": [{"id", "label", "started_at", "items", "bytes"}]}`
- `bin_purge(batch_id, confirm)` requires `confirm == "delete"`. Returns `{"purged", "missing", "failed", "bytes_freed"}`
- `open_target(target)` accepts only `ms-settings:…`, `shell:RecycleBinFolder`, or an existing folder.

## Review & clean
- `suggestions(min_confidence="low")` returns `{"items": [{"id", "name", "path", "size", "confidence", "summary", "reasons": [""], "marked", "checked"}]}`
- `mark(ids)` returns `{"marked": [id], "refused": [{"id", "reasons"}], "needs_override": [{"id", "name", "evidence"}]}`
- `confirm_override(ids)` is called only after the user clicked "Tick anyway". Returns the same shape.
- `unmark(ids)` and `set_checked(id, checked)` return `{"ok": true}`
- `quick()` ticks the high-confidence finds. Returns `{"marked", "bytes"}`
- `clean_preview()` returns `{"items": [{"id", "path", "size", "reason"}], "total", "big_batch"}`. `reason` is non-null when the item will be skipped.
- `clean(confirm)` requires `confirm === true`, sent from the confirm dialog. Returns `{"batch_id", "recycled", "bytes", "skipped": [{"path", "reason"}], "error"}`
- `undo(batch_id=null)` returns `{"batch_id", "label", "restored": [[orig, dest]], "failed": [[path, why]]}`
- `history()` returns `{"batches": [{"id", "label", "started_at", "status", "recycled", "in_bin", "restored", "purged", "total_bytes"}]}`
- `scan()` can take minutes. Returns `{"files", "seconds", "suggestions"}`

## Chat
`chat(text)` returns `{"text", "tables": [{"title", "columns", "rows"}], "pending_action": {"kind", "app", "target", "summary", "needs_typed_name"} | null, "overrides": [{"id", "name", "evidence"}], "model"}`

The UI acts on `pending_action`, and every action asks first:
- `remove_app` opens the Apps removal wizard for `app`.
- `remove_app` with `needs_typed_name` (a programming tool) opens the same wizard; it asks for the exact name before the uninstaller starts.
- `clear_cache` opens the wizard in cache mode.
- `force_remove` ("force remove CapCut") opens the wizard at the Force remove step (`force_plan` first, then `force_remove` after the user's click and typed words).
- `open` confirms, then calls `open_target`.
- `scan`, `quick`, `clean` and `undo` call the methods above after a confirm dialog. `clean` shows `clean_preview` first.
- `empty_leftovers` opens the Recycle Bin page filtered to `app`.
