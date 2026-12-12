# Linis — Product Requirements Document

> *Linis* (Filipino: "clean") — a local, safety-first cleanup tool for a Windows developer laptop.

| | |
|---|---|
| **Owner** | Lyle Daniel Esguerra |
| **Status** | Draft v2 — Phase 1 approved, not started |
| **Last updated** | 2026-12-11 |
| **Platform** | Windows 11, local only |

---

## 1. Problem

My laptop fills up with old installers, duplicate downloads, extracted archives, screenshots and temp files. Generic cleaners are risky: they don't know what a coding project is, they can delete things I need, and they often upload data. I want a cleaner that **knows my code is sacred**, **proves** a file is redundant before suggesting it, and **always lets me undo**.

## 2. Goals

1. Reclaim disk space with very little effort (Quick Clean → review → confirm).
2. **Never** lose an important file by accident: protected projects, secrets and personal files are safe by design.
3. Explain every suggestion: what the file is, why it's flagged, and how confident Linis is.
4. Run 100% locally: no uploads, no telemetry, no cloud AI.
5. Be a good learning project: clean architecture, tested core, readable code.

### Non-goals (for now)
- Automatic or silent permanent deletion (cleaning always goes to the Recycle Bin; the only permanent deletes need the typed word `delete`, S17).
- Uninstalling apps (Phase 4, and always through the app's own uninstaller).
- Cleaning system folders, the registry, browser caches or Windows Update leftovers.
- Cross-platform support.

## 3. Users

A single user: a CS student and developer on Windows 11 with ~18 git repos spread across the home folder, OneDrive Desktop/Documents, `~\Projects` and PlatformIO. Hardware: RTX 3050 (6 GB), 24 GB RAM. Desktop, Documents and Pictures are redirected to **OneDrive**.

## 4. Safety rules (non-negotiable)

| # | Rule |
|---|---|
| S1 | Any folder containing `.git` — **a folder or a file** (worktrees and submodules use a `.git` file) — is **protected**. No delete or move action exists for it or anything inside it. |
| S2 | Repos with uncommitted or unpushed changes show a warning badge. |
| S3 | "Delete" = move to the Windows **Recycle Bin**. Permanent deletion is never automatic: it happens only for app leftovers and Linis's own bin items, and only after the typed word `delete` (S17). Before each batch, Linis checks the bin's remaining capacity and **refuses any file that would not fit**, because Windows permanently deletes files that are too large for the bin. |
| S4 | Two-step cleanup: files are **marked**, then reviewed in a checklist, then confirmed. **Undo** is supported. |
| S5 | All analysis runs locally. Nothing is ever uploaded. AI only via local Ollama (`localhost`). |
| S6 | Never touch system folders (Windows, Program Files, ProgramData, AppData) or dotfolders (`.ssh`, `.git`, `.config`, …). |
| S7 | The scanner is read-only (dry run by default). Only the cleanup module can change files. |
| S8 | Secrets (`.env*`, `.pem`, `.key`, `.pfx`, `.p12`, `.kdbx`, `id_rsa*`, `id_ed25519*`, `.ovpn`, `wallet.dat`, `*.keystore`) can never be marked or deleted. |
| S9 | Every file is re-verified at delete time (unchanged since scan, still not protected). The UI is never trusted alone. |
| S10 | Cloud-only OneDrive placeholders are never opened (no hidden downloads) and **never deleted in Phase 1**: they would go to OneDrive's online recycle bin, not the Windows one, so local Undo could not restore them. |
| S11 | **Code folders without git** (containing `package.json`, `pyproject.toml`, `requirements.txt`, `platformio.ini`, `Cargo.toml`, `go.mod`, `*.sln`, `*.csproj`, `pom.xml`, `build.gradle`, `CMakeLists.txt`, `Makefile`) are never auto-suggested; marking a file inside one by hand shows a warning. |
| S12 | **Programming files are hard-protected anywhere** (not only inside projects): source/config/project-data extensions and the setup files of developer tools (editors, runtimes, compilers, databases, CLIs). They can't be marked, moved, deleted or sent to the AI. Parts of saved web pages are exempt. |
| S13 | **`linis storage` is read-only.** It reads sizes and dates only (never file contents), never follows links, reports space actually used on disk, and its hints are plain text pointing to Windows' or the app's own tools. Linis never cleans AppData, Windows or Program Files, except old temp files under S24 and developer caches under S25. |
| S14 | **The assistant can never delete.** It has no tool that cleans, recycles or removes files; it can only *request* a clean, and the terminal (not the model) shows the plan and waits for the human's y. Ticking a file with soft warnings needs the human's own y; hard-protected files can't be ticked at all. Every assistant tool call is logged; file contents of secrets, protected and cloud-only files never reach the model. Local Ollama only. |
| S15 | **`linis browse` selects only inside the scan folders.** Any folder may be viewed; files outside the scan folders, in projects, programming files, secrets and dotfolders are shown locked with the reason. Browsing reads metadata only. |
| S16 | **Numbers come from code, not the model.** Tables in chat (biggest folders, folder contents, suggestions) are built by Linis from its own measurements; the model may comment but never draws numbers it didn't get from a tool. Requests to tick a named file go straight to the safety checks. Folder/file summaries read metadata and, only for allowed files, a short peek (never secrets, programming or protected files, cloud-only files, system or AppData files). |
| S17 | **Apps are removed only by their own uninstaller, after the human's choice.** Linis never deletes program files itself. Leftover app folders (AppData Local/Roaming/LocalLow, ProgramData) may be removed only after the app is confirmed uninstalled (or, for cache-only clearing, while it is not running), only the app's own folders (never a publisher's parent folder, a shared Windows folder, a link, a folder another installed app uses, or one containing a code repository), after the human's y, to the Recycle Bin first. The user's own work found inside (Projects, Drafts, Saves…) is shown first and can be kept. Anything too big for the Recycle Bin, and emptying Linis's own items from the bin, happens only after the typed word `delete`. Linis never empties the whole Recycle Bin. Programming tools need the user to type the app's exact name first. Windows components, drivers and shared runtimes are never offered. Sandbox mode never starts a real uninstaller. **Force remove** (v0.8) is offered only after the official uninstaller couldn't start, failed or left the app listed. It moves the program folder, the app's data and its shortcuts to the Recycle Bin (user work kept), and removes the Windows uninstall entry after saving a `.reg` backup. All of it is one batch that Undo restores, files and entry. Program Files / HKLM need the Windows admin prompt, and the elevated helper re-checks every path itself (S21). |
| S18 | **`linis watch` runs only while its window is open.** Background watching happens only in the tray, and only after the user turns on *Start with Windows*. It is off by default, and the switch is on the Overview page, in the tray menu, in `linis startup on/off` and in the installer (unticked). The tray only notifies: it never deletes or ticks (its watcher runs with `mark=False`). It adds one value, `HKCU\…\Run\Linis`; no services. The only scheduled task is the opt-in weekly temp clean, `\Linis\Temp clean` (S24), which runs as the user without admin and is removed when turned off or uninstalled. `linis watch` reports; it never deletes, and only marks with `--mark` (proven items, still needing `clean` + y). |
| S19 | **The chat never answers with a silent no.** A request either becomes an action the human confirms in the terminal, or gets feedback: what can't be done, why, and what Linis can do instead. A stale offer never runs: anything but an immediate yes cancels it. |
| S20 | **The desktop app is presentation only.** The page never sends a path to delete. It sends app names, modes, file ids and the typed word. `linis.gui.api` re-runs every check the CLI runs: protected apps, still installed, running programs, Recycle Bin capacity, typed `delete` for anything permanent, and an allow-list for what it may open. |
| S21 | **What Force remove can never touch**, whatever the user types: Windows components, drivers and shared runtimes; a drive root; anything under `C:\Windows`; `Program Files`, `ProgramData`, the user profile, AppData or a known user folder itself; any folder containing a code repository; links/junctions; Linis itself. The page and the job file are never trusted: `force_remove.path_block` runs again in the elevated helper. |
| S22 | **Screenshot analysis is read-only and local; it can only suggest.** OCR is Windows' offline engine and the vision model runs on localhost (`llm.ensure_local`). Receipts, school, IDs, code, errors, documents and anything the model calls personal are never suggested. "Code" and "error" come from the text, never from the model alone. A near-duplicate needs the same picture **and** the same text; the newest copy stays. Screenshots are personal files: never auto-ticked. The OCR text is never shown in lists, and `linis screens forget` erases it. |
| S24 | **Old temp files may be deleted permanently after a button confirm** that shows the size and says it can't be undone (the one exception to the typed `delete`). The user picks the items, the age cutoff (1/3/7/30 days or everything not in use) and the destination (permanent, the default, or the Recycle Bin, which asks before deleting what doesn't fit; it never switches silently). Roots are only the user's Temp folder and, if the user turns it on, `C:\Windows\Temp` through the admin helper `Linis.exe --temp-helper <job>`, which re-checks every path itself. Not configurable: links and junctions are never followed or removed; anything in use (a program running from it, a folder named like a running program, a file a program holds open) is skipped; every item is re-checked right before deleting (still there, still old, still inside its root, `_hard_refusal`, not Linis's data folder); Never folders are left; the page sends item ids, never paths. `safety.check_path` is unchanged: temp cleanup is its own narrow path. One History batch per run; Undo says plainly that permanent deletes can't come back. The weekly auto-clean is off by default; it uses the saved settings, never "everything not in use", never Windows\Temp, and skips itself when C: has under 2 GB free or another cleanup runs. |
| S25 | **Developer caches are cleared only by the tool's own fixed command after the user's yes** (`npm cache clean --force`, `py -m pip cache purge`, `dotnet nuget locals all --clear`, `docker system prune -f`, `ollama rm <model>` …): argv lists, no shell, no window, timeouts; unknown tools, options and model names are refused; Docker's `-a --volumes` only when ticked; the confirm shows the exact command. The one exception is selected Hugging Face model folders directly inside `hub`, which Linis deletes itself (Recycle Bin if they fit, else permanent after a confirm). The sandbox never runs a real command. All other permanent deletes keep the typed `delete` (S17). |
| S26 | **Big hidden files change only through Windows' own commands, after the user's yes.** Hibernation (`powercfg /h off|on`, `/type reduced|full`, following the current state), WSL/Docker disk images (`diskpart` compact, attached read-only; always a separate select+detach script if anything fails; success = detached and size measured before/after), the component store (`DISM /StartComponentCleanup`, never `/ResetBase`), reserved storage, Delivery Optimization, and a read-only restore-point measurement. Fixed argv lists, no shell, through the admin helper `Linis.exe --system-helper <job>`, which takes keys and action ids, never paths, and finds the disk image again itself. Linis never deletes a hibernation file, page file, disk image or update folder, and never touches the page file. A disk image is skipped while it is held open, its distro is running or vmmem/vmmemWSL (Docker Desktop for Docker) runs; checked again right before attaching. Long commands are never killed on a timeout ("can't be stopped once started"), the laptop is kept awake, and admin actions are blocked on battery below 30%. Each change shows what you give up and its undo. The sandbox never runs a command. |
| S23 | **The installer is per-user and needs no admin.** It never touches `%USERPROFILE%\.linis`. Its uninstaller removes only what the installer added: the program folder, the shortcuts, its own PATH entry, and the `Run\Linis` value if it points at that install. The installed app runs the same core with the same rules; Force remove's admin helper is `Linis.exe --force-helper <job>` and re-checks every path itself (S21). |

## 5. Phases

| Phase | Scope | Interface |
|---|---|---|
| **1 — v0.1** | Scanner, Project Guard, Classifier, trust layer, facts summaries, review/clean/undo — the usable cleaner | **CLI** (`linis …`) |
| **1 — v0.2** | AI summaries via local Ollama (`explain`, `review --ai`) | CLI |
| **2 — v0.9** | Screenshot Analyzer: Windows offline OCR + local vision captions (qwen2.5vl:3b via Ollama) + tags (code, chat, receipt, school, meme…); suggests blank, near-duplicate and old meme screenshots | CLI (`linis screens`) + GUI + chat |
| **3 — v1.0** | Installable Windows app (PyInstaller + per-user Inno Setup installer, `linis` on PATH). Opt-in tray that watches Downloads in the background and only notifies. Setup check (`linis doctor`). | `Linis-Setup.exe`, tray |
| **3 — v1.1** | Temp files and developer caches, user-controlled: old Temp files (pick items, cutoff and destination; in-use and link-safe; permanent after a button confirm), optional C:\Windows\Temp (admin prompt) and weekly auto-clean (Task Scheduler, off by default); npm/pnpm/yarn/pip/NuGet/Docker/Ollama/Hugging Face caches by their own commands (S24, S25) | GUI Clean page, `linis temp`, `linis caches`, chat |
| **3 — v1.2** | Big hidden files: hibernation file (off / reduced / on), WSL and Docker disk images (compact, optional trim and auto-shrink), Windows Update component cleanup, reserved storage, Delivery Optimization, restore-point size; page file explained only (S26) | GUI Clean page, `linis system`, chat |
| 4 | App Manager (installed apps, size, last used, open the app's uninstaller) + richer stats | GUI |
| **v0.7** | Desktop GUI, black theme: pywebview (Edge WebView2) + vanilla HTML/CSS/JS on the same Python core. No server or port: the page calls `linis.gui.api.Api` directly. Tauri was dropped because it would need a Rust toolchain, a sidecar and a local HTTP bridge for no safety gain. | GUI (`linis gui`) |

The core library has no CLI code in it, so the GUI can reuse it unchanged.

## 6. Phase 1 requirements

### 6.1 Scanner
- Walk the configured folders: Downloads, Desktop, Documents, Pictures, Pictures\Screenshots, Videos, plus the whole home folder for project discovery. Skip excluded system folders and dotfolders.
- Store path, size, extension, created/modified/accessed times, OneDrive flag and cloud-only flag in SQLite.
- Duplicate hashing: group by size → hash the first 64 KB → full BLAKE2b only for remaining collisions. Cloud-only files are never hashed.
- Must not modify any file or its timestamps.
- **Incremental rescans:** a file whose path, size and modified time are unchanged keeps its stored hash and label; only new or changed files are re-read. Files that disappeared are removed from the index.
- **Drives:** Phase 1 supports only the system drive (C:). Paths on other drives are refused for cleanup (each drive has its own `$Recycle.Bin`); multi-drive support comes later.

### 6.2 Project Guard
- Find every folder with a `.git` folder **or** `.git` file; stop descending at the first repo found.
- Also record **code folders without git** (see S11) so they show in `linis projects` as "unversioned — not backed up" with a hint to run `git init`.
- Read the remote URL (GitHub link if it's a GitHub remote), branch, last commit, dirty state and unpushed commit count. Handle repos with no remote or no upstream.
- Report the size of regenerable folders (`node_modules`, `.venv`, `target`, `build`, `dist`) as information only.

### 6.3 Classifier
Labels: `installer`, `archive`, `document`, `image`, `video`, `screenshot`, `duplicate`, `junk/temp`, `code`, `other`.
- Duplicate keeper suggestion: best location first (Documents/Pictures > Desktop > Downloads), then the oldest copy.
- Installed-apps reader: read-only registry `Uninstall` keys, to match installers to installed apps.

### 6.4 Trust layer
Each suggestion has a **confidence** (high / medium / low) and **reasons**.

| Confidence | Examples | Quick Clean |
|---|---|---|
| High | Verified exact duplicate with a kept copy; partial download (`.crdownload`, `.part`, `.tmp`); installer whose app is installed; archive verified as extracted | Pre-ticked |
| Medium | Old installer with no matched app; Thumbs.db-style junk | Listed, unticked |
| Low | Large file untouched for a long time | Only with `--all` |

Proof checks:
- **Duplicates:** never mark every copy in a group. At delete time, byte-compare against the kept copy and confirm it still exists.
- **Archives:** redundant only if every entry exists in the sibling folder with the same size.
- **Installers:** matched against installed apps and download origin (`Zone.Identifier`, read-only).

Never auto-suggested (still markable by hand, with a warning): files in Documents; files inside code folders (S11); names like resume, CV, thesis, certificate, transcript, passport, ID, receipt, contract, birth; files created or modified in the last 14 days; files that are open or locked. Quick Clean also never selects documents, images or videos.

### 6.5 File summaries ("what is this file for?")
- **Facts summary** (always on, no AI): one line from metadata and safe peeks.
  *e.g.* `Installer · Discord · from discord.com · 3 months old · Discord is installed`
- **AI summary** (optional, **v0.2**): local Ollama, `qwen2.5:3b` by default. 1–2 sentences plus an advisory verdict (keep / probably safe / unsure). Cached by file hash. Runs only on demand or for the review list. **The AI is never more permissive than Linis's evidence:** a "probably safe" answer is shown as "unsure" unless Linis itself has high/medium proof and the file isn't personal or important.
- The AI is **advice only**. It can never tick a file, raise confidence or override a block. Secret or hard-blocked files are never read or sent to the model.

### 6.6 Review, clean and undo
- Interactive checklist (arrow keys + space) with a running total of space freed.
- `y/N` confirmation. Batches over **5 GB or 200 files** require typing the file count.
- Re-check every file at delete time. Changed or newly protected files are dropped with a notice.
- Warn that deleting OneDrive files also removes the cloud copy. Cloud-only placeholders are excluded from batches (S10).
- Check the Recycle Bin's remaining capacity before the batch; files that won't fit are dropped with a notice (S3).
- Warn if Windows Storage Sense will auto-empty the Recycle Bin (which would break Undo).
- **Undo** restores a batch from the Recycle Bin to its original paths. If a path is already taken, restore as `name (restored).ext`.
- `keep` decisions persist by path and hash; `keep --pattern` adds glob rules.
- Audit log (JSON lines) at `~\.linis\audit.log` for every mark, unmark, keep, clean, undo and move. **Unticking a pre-ticked item is logged** (with its confidence and reasons), so suggestion precision can be measured.

### 6.7 CLI commands

| Command | Purpose |
|---|---|
| `linis scan [PATH…]` | Read-only scan + Project Guard |
| `linis status` | Dashboard: disk usage, cleanable GB, protected projects, warnings |
| `linis projects [--open NAME] [--web NAME]` | Repo table; open in VS Code or GitHub. No delete option. |
| `linis files [--type T] [--in FOLDER] [--sort size\|age] [--all]` | Labelled files with IDs, summaries and confidence |
| `linis dupes` | Duplicate groups with the keeper starred |
| `linis show <id>` | Preview a file (text snippet, archive listing, or open in viewer) |
| `linis explain <id>` | AI "what is this for" summary (v0.2) |
| `linis quick` | Pre-tick high-confidence junk → review checklist |
| `linis mark / unmark / keep <id…>` | Manual decisions |
| `linis move <id> <dest>` | Move a file elsewhere |
| `linis review [--ai]` | Interactive checklist (`--ai` in v0.2) |
| `linis clean [--dry-run]` | Send ticked files to the Recycle Bin |
| `linis undo [BATCH]` | Restore a batch |
| `linis history` | Past batches and whether they can still be undone |
| `linis config folders\|rules …` | Settings |
| `--sandbox DIR` / `LINIS_SANDBOX` | Run against a fake home tree |

Style: monochrome (black / white / silver). Amber only for warnings, red only for delete prompts.

## 7. Architecture

```
Linis/
├─ linis/
│  ├─ cli/            # Typer + Rich + questionary (presentation only)
│  └─ core/           # config, db, safety, scanner, project_guard, classifier,
│                     # installed_apps, evidence, rules, summarize, ai_summary,
│                     # recyclebin, cleanup
├─ tests/             # pytest, fake trees built in tmp_path
├─ scripts/make_sandbox.py
└─ pyproject.toml
```

- **Python 3.14**, `sqlite3` (no ORM), `typer`, `rich`, `questionary`, `send2trash`, `pypdf`, `python-docx`, `pytest`.
- Git is read through the `git` CLI (subprocess), not GitPython.
- **Single safety choke point:** `safety.assert_deletable()` is called by every mutating operation.
- App data lives in `~\.linis\` (a dotfolder, so it's never scanned).
- SQLite tables: `scans`, `files`, `repos`, `marks`, `keeps`, `batches`, `batch_items`, `ai_cache`, `settings`.

## 8. Testing requirements

All safety guarantees are covered by automated tests that run on **fake files only**:
- Delete, mark and move are refused for: a file in a repo, the repo root, a parent of a repo, a nested repo, a worktree/submodule with a `.git` **file**, `.git` internals, AppData / Windows / Program Files, a junction into a repo, `..` traversal, and paths outside the scan roots.
- A file whose folder became a repo after marking is refused at clean time.
- Secrets are refused even when marked by hand.
- Cloud-only placeholders are never opened and never included in a clean batch.
- A file larger than the Recycle Bin's remaining capacity is dropped from the batch, never permanently deleted (capacity mocked).
- Files on a non-system drive are refused for cleanup.
- Files in a code folder without git are never auto-suggested.
- A rescan doesn't re-read unchanged files (hash reused) and picks up changed ones.
- Unticking a pre-ticked item writes an audit entry.
- Project Guard detects dirty, unpushed and no-upstream states.
- The scanner leaves mtimes unchanged and never opens cloud-only files.
- Clean → Undo round-trip restores identical bytes.
- Quick Clean never selects documents, images, videos, or protected, recent, important-named, medium- or low-confidence files.
- Duplicate invariant: the last copy can never be deleted.
- A file modified after the scan is dropped at clean time.
- An archive missing one extracted entry is not suggested.
- A kept file isn't re-suggested after a rescan, even when moved.
- The AI module never receives secret files, and works without Ollama (falls back to facts).

## 9. Success metrics
- 0 protected or important files deleted (the hard requirement).
- ≥ 95% of Quick Clean pre-ticked items are kept ticked by the user (a precision proxy, measured from untick entries in the audit log).
- An incremental rescan of the default folders finishes in under 2 minutes (the first full scan may take longer).
- Undo succeeds for 100% of batches while the Recycle Bin still holds them.

## 10. Phase 1 milestones
**v0.1 — the usable cleaner**
1. Skeleton: repo, venv, `pyproject.toml`, DB schema, sandbox generator
2. Safety module + tests (test-first), including `.git` files, code folders, drive and cloud-only rules
3. **Recycle Bin spike:** send a sandbox file to the bin, find its `$I` record, restore it, and query bin capacity. This proves the riskiest piece on this Windows build before anything depends on it.
4. Scanner (incremental) + `scan`
5. Project Guard + `projects`
6. Classifier, installed apps, evidence/confidence, facts summaries + `files`, `dupes`, `status`, `show`
7. Marking, keeps, review checklist, `quick`
8. Clean / undo / history / move + capacity check + audit log
9. Config commands, polish, README, real read-only scan → **tag v0.1**

**v0.2 — AI summaries**

10. `explain` + `review --ai` via local Ollama, hash cache, tests (mocked Ollama; secrets never sent)

Each milestone ends with run/test instructions and a single commit authored by the owner.

## 11. Open questions / risks
- **Recycle Bin restore** depends on the `$I` file format; verified early by the milestone 3 spike.
- **Recycle Bin capacity** is a per-drive setting; reading it reliably (registry vs. Shell API) is also part of the milestone 3 spike.
- **NTFS last-access time** may be disabled or coarse, so it's never the sole reason for a suggestion.
- **OneDrive deletes sync to the cloud;** cloud recovery depends on OneDrive's own recycle bin (30 days).
- **Python 3.14 wheels:** confirm that all dependencies install cleanly.
