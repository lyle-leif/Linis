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
 "top_folders": [{"path": "", "size": 0, "hint": ""}],
 "screens": {"analyzed": 0, "total": 0, "suggested": 0, "suggested_bytes": 0}}
```
`disk.breakdown` (only when a storage report is saved) groups what fills the used space, biggest first: `[{"key", "label", "hint", "bytes", "path"|null}]` with keys `files`, `apps`, `windows`, `appdata`, `other` and `hidden` (`hidden` = used minus everything measured, never negative). `disk.measured_at` is the report time. It never measures anything.
`screens` is cheap (no Ollama or OCR check) and falls back to zeros if anything goes wrong.
`temp` is `temp_clean.summary`: `{"old_bytes", "total_bytes", "days", "when", "from": "plan"|"storage"|null}`
(cheap, never fails; `from: null` means "scan to see"). `caches` is `{"total", "tools", "when"}` only when
`caches_list` already ran in this window, else `null` (the Overview never runs the tools).
`hidden` is `{"total", "items", "when"}` from the 30 s `hidden_list` cache or a quick `hidden_files.find`
(`total` = `hidden_files.total_known`: what Linis can act on, never the page file); `null` if that fails.

### Setup and Start with Windows (v1.0)
- `setup_check()` returns `{"ok": bool, "items": [{"key", "name", "ok", "detail", "fix", "optional"}]}`.
  - Keys: `ollama`, `chat_model`, `vision_model`, `ocr`, `pillow`.
  - `fix` is a command such as `ollama pull qwen2.5vl:3b` or a short instruction. It is read-only: nothing is downloaded.
  - The page caches the result and shows it after the Overview has loaded, so a slow Ollama check never delays the page.
- `startup_status()` and `startup_set(on)` return `{"enabled", "current", "note"}`.
  - Only a real `true` (or the string "true") turns it on.
  - It writes only `HKCU\…\CurrentVersion\Run\Linis` = `"<Linis.exe>" --tray`. Sandbox mode keeps it in memory.

### Window look
- `ui_prefs()` returns the saved settings, or `{}` (also when the file is missing or broken).
- `ui_prefs_set(prefs)` merges and saves, then returns the saved settings; `{error}` if nothing valid was sent.
  - Only `{"theme": "green" | "mono"}` and `{"mascot": {"x", "y"}}` are kept: the colour theme, and where Walis sits as fractions 0..1 of the free space in the window. `{"quick_chat_seen": true}` records that the first-run "Click me" hint was shown. `{"screens_auto": true | false}` turns automatic screenshot analysis on or off (default on; the tray icon reads it too). Other keys and values are dropped.
  - Clicking a floating Walis opens a quick-chat bubble in the page. It uses the same `chat_start` / `chat_progress` calls and the same single conversation as the Assistant page, so nothing new is needed here.
  - Saved in `~/.linis/ui.json`, because the window's own storage is wiped when it closes.

### Icons
- `icons(kind, keys)` returns `{"icons": {key: "file:///…png" | null}}`: the real icon of each app (`kind` `"app"`, keys are app names) or folder (`kind` `"folder"`, keys are folder paths that Linis itself listed in `overview`, `storage_report` or `folder`; any other path gives null). At most 300 keys. Read-only.
- The icons are read from Windows (the uninstall entry's `DisplayIcon`, or the folder's shell icon) and cached as small PNGs in `~/.linis/icons`. `overview` already includes `icon` for `top_apps` and `top_folders`. Nothing is downloaded. In sandbox mode only sandbox paths are read.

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
- `scan()` can take minutes. Returns `{"files", "seconds", "suggestions"}`. Refused while the Screenshot Analyzer runs.

## Screenshots
The Screenshot Analyzer (`linis.core.screens`) reads each screenshot's text with Windows' offline
OCR and asks a local vision model (Ollama on localhost, `qwen2.5vl:3b`) for a caption and tags.
It only reads the pictures. `evidence` then *suggests* some (kind `screenshot`): blank ones
(medium), near-duplicates (medium, with a copy that stays) and old memes/games/social posts (low).
Receipts, school, IDs, code, errors, documents and anything personal are **never** suggested.
Screenshots are personal files, so `quick()` never ticks them: the user ticks them by hand with
`mark` / `unmark` / `set_checked`, and cleaning is the normal `clean_preview` → `clean` → `undo` flow.

**The OCR text never leaves Python.** No method returns it. `query` searches it server-side and only
the matching screenshots come back.

**Threading.** Analysis takes minutes, so it does NOT run on the single worker thread: it runs on its
own thread with its own SQLite connection. Progress is kept in a lock-protected dict that
`screens_progress` reads. Only one run at a time.

- `screens_status()` returns `{"total", "analyzed", "pending", "kept", "by_tag": {tag: count}, "suggested", "suggested_bytes", "ocr", "vision_model", "running", "tags": [...]}`. `vision_model` is null when no vision model is installed (text only). `by_tag` is sorted biggest first.
- `screens_auto()` looks in the Screenshots folder only (no full scan; it does not change the Overview's "Last scan") and lists new pictures. If automatic analysis is on and some are waiting, it starts the same background run as `screens_start(false)`. Returns `{"found", "pending", "folder", "started", "running", "auto"}`, plus `"skipped"` when the folder is missing or outside the scan folders. The page calls it a moment after opening and each time the Screenshots page opens. It only reads and suggests.
- `screens_start(text_only=false)` starts a run in the background and returns `{"started": true, "text_only"}` at once. Returns `{"error"}` if a run is already going. `text_only` (only a real `true` counts) skips the vision model. At the end the core refreshes the suggestions.
- `screens_progress()` returns `{"running", "i", "n", "current_name", "done", "message", "cancelled", "error", "text_only", "started_at", "result"}`.
  `i` of `n` is the picture being read now; `current_name` is its file name (never a path). `done` is true once a run has ended.
  `message` is the plain-words summary for a toast; `error` is set if the run stopped on a problem.
  `result` (after a run) is `{"analyzed", "skipped", "failed", "seconds", "vision_model", "ocr"}`. Poll it every ~700 ms while `running`.
- `screens_cancel()` returns `{"ok": true, "running"}`. The run stops after the current picture; what was done is kept, so the next run continues.
- `screens_list(tag=null, query="")` returns `{"items": [...], "count", "query", "tag", "ticked": {"count", "bytes"}}`.
  `tag` is one of the core's `TAGS` (`code`, `error`, `chat`, `receipt`, `school`, `id_document`, `meme`, `game`, `social`, `shopping`, `map`, `document`, `blank`, `other`), or `suggested` / `kept`; any other value returns `{"error"}`.
  `query` matches words in the text, caption, tags and name (all words must match). `ticked` counts every ticked screenshot, whatever the filter. Each item:
  `{"id", "name", "size", "mtime", "caption", "tags", "kept_reason", "width", "height", "blank", "folder", "suggestion": {"confidence", "reasons": [""], "keeper_name"} | null, "marked", "checked", "thumb"}`.
  `id` is the file id that `mark`/`unmark`/`set_checked` take. `kept_reason` set means it is never suggested (`suggestion` is then null and the page shows no tick box).
  `thumb` is a `file:///` URI of a cached 256 px JPEG (`~/.linis/thumbs`), made lazily for the first 300 items; null after that or if the picture can't be read. `folder` is only for `open_target` ("Open folder").
- `screens_forget(confirm)` requires `confirm == "forget"` (typed by the user; case and surrounding spaces are ignored). It erases the stored text, captions, tags and thumbnails, then refreshes the suggestions. The screenshots themselves are untouched. Returns `{"forgotten": n}`. Refused while a run is going.
- `screens_delete_preview(ids)` takes screenshot file ids (never paths) and returns `{"items": [{"id", "path", "size", "reason"}], "total", "big_batch"}` like `clean_preview`; an item with a `reason` will not move. Changes nothing. An empty list or an id that is not a screenshot Linis knows is an error.
- `screens_delete(ids, confirm)` requires `confirm === true`. It re-checks those ids (same safety rules and Recycle Bin capacity as `clean`; one copy of an exact duplicate always stays) and moves only them to the Recycle Bin as one batch, so `undo` brings them back. Ticks made elsewhere are not touched and not cleaned. Returns `{"batch_id", "recycled", "bytes", "skipped": [{"path", "reason"}], "error"}`. Refused while an analysis is running.

## Chat
`chat_start(text)` → `{started}` then `chat_progress()` → `{running, partial, reply}` (poll; `reply` is the `chat` shape) show the answer as it's written; `chat_warm()` loads the model early. `chat(text)` returns `{"text", "tables": [{"title", "columns", "rows"}], "pending_action": {"kind", "app", "target", "summary", "needs_typed_name", "options"} | null, "overrides": [{"id", "name", "evidence"}], "model"}`

The UI shows `pending_action` as a question under the reply, with Yes / No buttons. Nothing runs until Yes;
No answers "OK, nothing was changed." The question is answered once. After Yes:
- `remove_app`: the card first reads `app_plan` and asks "Uninstall <app> (size)?". If the app holds the user's
  work, the card also offers "Uninstall, keep my work". Yes opens the removal wizard past its Choose step and
  starts `app_uninstall` straight away; the leftovers (`leftovers` → `move_leftovers`) are still shown once.
  When the wizard closes, the chat says what happened (removed, still installed, or nothing changed).
- `remove_app` for a programming tool (`dev_tool`): the card asks for the exact name and Yes stays disabled
  until it matches; that typed name goes to `app_uninstall`.
- Apps `app_plan` says can't be removed: the card gives the reason, with no Yes.
- `clear_cache`: the card asks "Clear <app>'s cache (size)?". Yes opens the wizard at the leftovers step in cache mode.
- `force_remove` ("force remove CapCut") opens the wizard at the Force remove step (`force_plan` first, then `force_remove` after the user's click and typed words).
- `open`, `scan`, `quick`, `screens_analyze`: the chat's Yes is the confirmation (no second dialog).
- `clean` and `undo` call the methods above. `clean` shows `clean_preview` first.
- `empty_leftovers` opens the Recycle Bin page filtered to `app`.
- `temp_clean` (`options: {"days", "destination"}`) opens the Clean page's temp card, sets the pickers, starts
  `temp_scan_start`, and when the scan ends opens the confirm with every item selected. Nothing is deleted
  until the user presses the red button.
- `cache_clear` (`options: {"tools", "models", "docker_all"}`) scrolls to the caches card and opens the Clear
  confirm for `tools[0]`, with `models` ticked and, if `docker_all`, the Docker options ticked.
- `system_action` (`options: {"key", "action", "options"}`) scrolls to the Big hidden files card and opens the
  confirm for that item and action, with `options` (e.g. `{"trim": true}`) pre-ticked. Nothing runs until the
  user presses the button (and, for admin actions, says yes to Windows' admin prompt).

## Temporary files & caches (v1.1, PRD S24/S25)
The top of the Clean page. **The page never sends a path** (S20): temp items are ids from the current
plan, caches are a tool name, option keys and model names. Every long job runs on its own thread with its
own SQLite connection; the page polls `*_progress` every ~500 ms. Only a real `true` (or `"true"`) is yes.

### Old temporary files
- `temp_scan_start(days=null, include_windows=null)` → `{"started": true, "days"}` or `{"error"}`.
  `days` is one of 1, 3, 7, 30, 0 (0 = everything not in use; null = the saved setting).
  `include_windows` null = the saved `windows` setting. Refused while a scan or a clean is running. Read-only.
- `temp_scan_progress()` → `{"running", "i", "n", "current_name", "done", "cancelled", "error", "started_at", "result"}`.
  `i` of `n` top-level entries; `current_name` is a name, never a path. `result`: `{"items", "old_bytes", "seconds"}`.
- `temp_scan_cancel()` → `{"ok": true, "running"}`. A cancelled scan never replaces the last full one.
- `temp_scan_result()` → `{"has_plan": false}` or the plan for the page:
  ```json
  {"has_plan": true, "earlier": false, "created_at": 0, "days": 7, "cutoff": 0, "roots": ["C:\\...\\Temp"],
   "seconds": 0, "cancelled": false,
   "totals": {"total_bytes", "total_files", "old_bytes", "new_bytes", "in_use_bytes", "never_bytes",
              "items", "links", "errors", "truncated"},
   "sources": [{"name", "owner", "size", "old_bytes", "items"}],
   "items": [{"id", "name", "top", "root", "owner", "size", "files", "newest", "is_dir"}],
   "more": 0, "more_bytes": 0, "more_ids": [0],
   "in_use": [{"name", "why", "size"}]}
  ```
  The plan is kept in memory and saved (`~\.linis\temp_plan.json`); in a new window the saved one comes
  back with `earlier: true`. `sources`: top 12 by what can go. `items`: biggest first, at most 500;
  `more` / `more_bytes` / `more_ids` are the rest (ids are stable, so "select all" can include them).
  `name` is the path relative to its root (display only); `root` is an index into `roots`. `in_use`: top 20.
- `temp_clean_start(ids, destination)` → `{"started": true, "items", "bytes", "destination"}` or `{"error"}`.
  `ids`: a list of ints from the current plan; anything else (strings, paths, bools) is ignored, unknown
  ids are ignored, nothing left = error. `destination`: `"permanent"` or `"recycle"`. Refused while a scan or
  clean runs, and when another cleanup (the weekly run) holds `autoclean`'s lock ("Another cleanup is
  running"). `temp_clean.execute` re-checks every item right before deleting it. Afterwards the cleaned
  items are taken out of the plan (`temp_scan_result` shows what is left).
- `temp_clean_progress()` → `{"running", "i", "n", "current_name", "overflow", "done", "error", "started_at", "result"}`.
  `overflow` (bytes) is set while the job waits for the user: Recycle mode, and that much doesn't fit in the
  bin. The page asks "X GB doesn't fit in the Recycle Bin. Delete that part permanently?" and answers with
  `temp_overflow_answer(yes)`. No answer in 10 minutes (or Cancel) = no, and "no" deletes nothing.
  `result`: `{"message", "bytes_freed", "free_after", "bytes_removed", "destination", "batch_id", "deleted",
  "recycled", "partial", "skipped_count", "skipped": [{"name", "why"}] (top 20), "locked_files", "cancelled", "declined"}`.
- `temp_clean_cancel()` → `{"ok": true, "running"}`; stops between files (and answers a pending question with no).
- `temp_overflow_answer(yes)` → `{"ok": true}`, or `{"error"}` when nothing is waiting.

### Settings
- `temp_settings_get()` → `{"older_days", "destination", "never": ["path"], "windows", "auto": "off"|"weekly",
  "auto_enabled", "day_choices", "destinations", "windows_temp"}`. `auto_enabled` is whether the
  Task Scheduler task exists. `never` paths are for display only.
- `temp_settings_set(key, value)` → the same dict, or `{"error"}` with the validation message. Keys:
  `older_days` (1/3/7/30/0), `destination` (`permanent`/`recycle`), `windows` (bool: also scan
  `C:\Windows\Temp`, deleted through the admin helper), `auto` (`weekly` creates the task `\Linis\Temp clean`,
  `off` removes it). `never` / `always` can't be set here (they'd need paths).
- `temp_never_add(id)` → `{"ok", "name", "removed", "bytes"}`. Adds the item's TOP-LEVEL folder inside its
  Temp root (worked out in Python from the id) to Never touch, and takes that folder's items out of the
  current plan (their bytes move to `never_bytes`). Refused while a clean runs.
- `temp_never_remove(index)` → the settings dict. `index` into `never`.

### Developer caches
- `caches_list(refresh=false)` → `{"caches": [{"tool", "label", "available", "size", "path", "command", "hint",
  "note", "items": [{"name", "size", "detail"}] | null, "options": {"key": "label"}}], "measured_at", "total"}`.
  Runs `dev_caches.find` (short timeouts) in the calling thread, not the worker; cached for 60 s
  (`refresh` = measure again). `command` is the joined command line, for display. A row with
  `available: false` is "not installed"; a row with no `command` and no `items` is hint-only.
- `caches_commands(tool, options=null, items=null)` → `{"tool", "label", "commands": ["…"], "items": [...], "bytes"}`.
  Read-only: the exact commands a clear would run (for the confirm dialog). Same checks as `caches_clear`.
- `caches_clear(tool, options=null, items=null)` → `{"started": true, "tool", "commands"}` or `{"error"}`.
  Checked BEFORE anything runs: `tool` must be in `dev_caches.TOOLS` and installed; `options` a dict whose
  keys are in that row's `options` (true values only); `items` a list of names from that row's `items`
  (required, non-empty, for model rows; refused for other rows); then `dev_caches.commands_for` must accept
  them. One clear at a time.
- `caches_progress()` → `{"running", "tool", "overflow", "done", "error", "started_at", "result": {"tool", "ok",
  "message", "bytes_freed", "partial", "output"}}`. `overflow` (bytes) is set when Hugging Face model
  folders don't fit in the Recycle Bin; answer with `caches_overflow_answer(yes)` (no answer = no).
- `caches_overflow_answer(yes)` → `{"ok": true}` or `{"error"}`.

## Big hidden files (v1.2, PRD S26)
The Clean page, below "Temporary files & caches". **The page never sends a path** (S20): only an item
`key` (`hibernation`, `pagefile`, `vhdx:<id>`, `update_downloads`, `component_store`, `reserved_storage`,
`restore_points`, `delivery_opt`), an action id from `hidden_files.ACTIONS` and option names. `path` in a row
is for display only. Every change is one of Windows' own fixed commands, run by `system_helper` (through the
admin prompt for `hidden_files.ADMIN_ACTIONS`); Linis never deletes these files itself.

- `hidden_list(refresh=false)` → `{"items": [Hidden], "total", "preflight": {"ok", "warning", "block"},
  "running", "measured_at"}`. A `Hidden` row is `{"key", "name", "path", "size" (null = unknown without
  admin), "what", "tradeoff", "in_use" (reason or null), "note", "actions": [{"id", "label", "command"
  (display), "frees_estimate" | null, "admin", "undo", "needs_free" | null, "stoppable", "options":
  {"name": "label"}, "blocked" | null}]}`. Only the actions valid right now are listed; the page file has
  none. `preflight` is the battery check for admin actions (warning on battery, block below 30%). Runs
  `hidden_files.find` in the calling thread (fast); cached for 30 s, and dropped after every action.
- `hidden_run(key, action, options=null)` → `{"started": true, "command", "key", "action"}` or `{"error"}`.
  Checked BEFORE anything runs, against a fresh `find`: known action id, known key, the action valid for that
  row now, option names from that action's `options` (true values only; anything else is refused), not
  blocked (free space), the disk not in use, the battery not too low. One action at a time ("still
  running" refusal). Runs `system_helper.run` on its own thread with its own database connection; openers
  (`open_storage_settings`, `open_system_protection`) and `wsl_shutdown` finish at once without the admin
  prompt.
- `hidden_progress()` → `{"running", "key", "action", "label", "command", "phase", "still_running",
  "elapsed", "started_at", "done", "error", "result": {"ok", "message", "size_before", "size_after",
  "freed", "free_after", "output_tail", "skipped"} | null}`. Never times out: DISM and diskpart can't be
  stopped, so after `system_helper.STILL_RUNNING_AFTER` seconds `still_running` is true and the page keeps
  checking. `skipped` means the admin prompt was declined. `error` is a refusal found by the helper's own
  second check (nothing was changed).
