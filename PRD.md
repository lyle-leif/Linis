# Linis — Product Requirements Document

> *Linis* (Filipino: "clean") — a local, safety-first cleanup tool for a Windows developer laptop.

| | |
|---|---|
| **Owner** | Lyle Daniel Esguerra |
| **Status** | Draft — Phase 1 approved, not started |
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
- Permanent deletion (everything goes to the Recycle Bin).
- Uninstalling apps (Phase 4, and always through the app's own uninstaller).
- Cleaning system folders, the registry, browser caches or Windows Update leftovers.
- Cross-platform support.

## 3. Users

A single user: a CS student and developer on Windows 11 with ~18 git repos spread across the home folder, OneDrive Desktop/Documents, `~\Projects` and PlatformIO. Hardware: RTX 3050 (6 GB), 24 GB RAM. Desktop, Documents and Pictures are redirected to **OneDrive**.

## 4. Safety rules (non-negotiable)

| # | Rule |
|---|---|
| S1 | Any folder containing `.git` is **protected**. No delete or move action exists for it or anything inside it. |
| S2 | Repos with uncommitted or unpushed changes show a warning badge. |
| S3 | "Delete" = move to the Windows **Recycle Bin**. Permanent deletion is never automatic. |
| S4 | Two-step cleanup: files are **marked**, then reviewed in a checklist, then confirmed. **Undo** is supported. |
| S5 | All analysis runs locally. Nothing is ever uploaded. AI only via local Ollama (`localhost`). |
| S6 | Never touch system folders (Windows, Program Files, ProgramData, AppData) or dotfolders (`.ssh`, `.git`, `.config`, …). |
| S7 | The scanner is read-only (dry run by default). Only the cleanup module can change files. |
| S8 | Secrets (`.env*`, `.pem`, `.key`, `.pfx`, `.p12`, `.kdbx`, `id_rsa*`, `id_ed25519*`, `.ovpn`, `wallet.dat`, `*.keystore`) can never be marked or deleted. |
| S9 | Every file is re-verified at delete time (unchanged since scan, still not protected). The UI is never trusted alone. |
| S10 | Cloud-only OneDrive placeholders are never opened (no hidden downloads). |

## 5. Phases

| Phase | Scope | Interface |
|---|---|---|
| **1 — MVP** | Scanner, Project Guard, Classifier, trust layer, file summaries, review/clean/undo | **CLI** (`linis …`) |
| 2 | Screenshot Analyzer: OCR + local vision captions + tags (code, chat, receipt, school, meme) | CLI + GUI |
| 3 | Downloads Watcher (watchdog) with toast notifications | Background service |
| 4 | App Manager (installed apps, size, last used, open the app's uninstaller) + richer stats | GUI |
| Later | Tauri + React + Tailwind desktop GUI on top of the same Python core (FastAPI bridge, PyInstaller sidecar) | GUI |

The core library has no CLI code in it, so the GUI can reuse it unchanged.

## 6. Phase 1 requirements

### 6.1 Scanner
- Walk the configured folders: Downloads, Desktop, Documents, Pictures, Pictures\Screenshots, Videos, plus the whole home folder for project discovery. Skip excluded system folders and dotfolders.
- Store path, size, extension, created/modified/accessed times, OneDrive flag and cloud-only flag in SQLite.
- Duplicate hashing: group by size → hash the first 64 KB → full BLAKE2b only for remaining collisions. Cloud-only files are never hashed.
- Must not modify any file or its timestamps.

### 6.2 Project Guard
- Find every folder with `.git`; stop descending at the first repo found.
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

Never auto-suggested (still markable by hand, with a warning): files in Documents; names like resume, CV, thesis, certificate, transcript, passport, ID, receipt, contract, birth; files created or modified in the last 14 days; files that are open or locked. Quick Clean also never selects documents, images or videos.

### 6.5 File summaries ("what is this file for?")
- **Facts summary** (always on, no AI): one line from metadata and safe peeks.
  *e.g.* `Installer · Discord · from discord.com · 3 months old · Discord is installed`
- **AI summary** (optional): local Ollama, `qwen2.5:3b` by default. 1–2 sentences plus an advisory verdict (keep / probably safe / unsure). Cached by file hash. Runs only on demand or for the review list.
- The AI is **advice only**. It can never tick a file, raise confidence or override a block. Secret or hard-blocked files are never read or sent to the model.

### 6.6 Review, clean and undo
- Interactive checklist (arrow keys + space) with a running total of space freed.
- `y/N` confirmation. Batches over **5 GB or 200 files** require typing the file count.
- Re-check every file at delete time. Changed or newly protected files are dropped with a notice.
- Warn that deleting OneDrive files also removes the cloud copy.
- Warn if Windows Storage Sense will auto-empty the Recycle Bin (which would break Undo).
- **Undo** restores a batch from the Recycle Bin to its original paths. If a path is already taken, restore as `name (restored).ext`.
- `keep` decisions persist by path and hash; `keep --pattern` adds glob rules.
- Audit log (JSON lines) at `~\.linis\audit.log` for every mark, unmark, keep, clean, undo and move.

### 6.7 CLI commands

| Command | Purpose |
|---|---|
| `linis scan [PATH…]` | Read-only scan + Project Guard |
| `linis status` | Dashboard: disk usage, cleanable GB, protected projects, warnings |
| `linis projects [--open NAME] [--web NAME]` | Repo table; open in VS Code or GitHub. No delete option. |
| `linis files [--type T] [--in FOLDER] [--sort size\|age] [--all]` | Labelled files with IDs, summaries and confidence |
| `linis dupes` | Duplicate groups with the keeper starred |
| `linis show <id>` | Preview a file (text snippet, archive listing, or open in viewer) |
| `linis explain <id>` | AI "what is this for" summary |
| `linis quick` | Pre-tick high-confidence junk → review checklist |
| `linis mark / unmark / keep <id…>` | Manual decisions |
| `linis move <id> <dest>` | Move a file elsewhere |
| `linis review [--ai]` | Interactive checklist |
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
- Delete, mark and move are refused for: a file in a repo, the repo root, a parent of a repo, a nested repo, `.git` internals, AppData / Windows / Program Files, a junction into a repo, `..` traversal, and paths outside the scan roots.
- A file whose folder became a repo after marking is refused at clean time.
- Secrets are refused even when marked by hand.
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
- ≥ 95% of Quick Clean pre-ticked items are kept ticked by the user (a precision proxy).
- A full scan of the default folders finishes in under 2 minutes after the first run.
- Undo succeeds for 100% of batches while the Recycle Bin still holds them.

## 10. Phase 1 milestones
1. Skeleton: repo, venv, `pyproject.toml`, DB schema, sandbox generator
2. Safety module + tests (test-first)
3. Scanner + `scan`
4. Project Guard + `projects`
5. Classifier, installed apps, evidence/confidence, hard blocks + `files`, `dupes`, `status`, `show`
6. Marking, keeps, review checklist, `quick`
7. Clean / undo / history / move + audit log
8. Summaries: facts + `explain` + `review --ai`
9. Config commands, polish, README, real read-only scan

Each milestone ends with run/test instructions and a single commit authored by the owner.

## 11. Open questions / risks
- **Recycle Bin restore** depends on the `$I` file format; verify it on this Windows build early (milestone 7 spike).
- **NTFS last-access time** may be disabled or coarse, so it's never the sole reason for a suggestion.
- **OneDrive deletes sync to the cloud;** cloud recovery depends on OneDrive's own recycle bin (30 days).
- **Python 3.14 wheels:** confirm that all dependencies install cleanly.
