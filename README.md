# Linis

*Linis* (Filipino: "clean") is a local, safety-first cleanup tool for a Windows developer laptop.
It finds what you can safely remove, explains **why**, and lets you decide. See [PRD.md](PRD.md) for the full requirements.

## Promises

- **Coding projects are untouchable.** Every folder with `.git` (and every code folder) is protected. No command can delete from it.
- **Read-only until you say so.** `scan`, `status`, `files` and the other "Look" commands never change anything.
- **Review first, then confirm.** Nothing is deleted until you tick it, run `linis clean` and answer **y**. Big batches need the file count typed.
- **Recycle Bin only, with Undo.** `linis undo` restores the last cleanup. Linis never deletes permanently, and it refuses a file that wouldn't fit in the bin.
- **Re-checked at the last second.** A file that changed after the scan, a file now inside a project, or a duplicate whose kept copy is gone or different is dropped from the batch.
- **Everything related to programming is protected, anywhere.** Source and config files (`.py`, `.js`, `.html`, `.json`, `.sql`, `.ipynb` ...) and the setup files of developer tools (Python, Node, Git, JDK, VS Code, JetBrains IDEs, databases, Docker ...) can't be marked, moved or deleted. Parts of saved web pages are the exception.
- **Never touched:** Windows, Program Files, AppData, dotfolders (`.ssh`, `.git` …), secrets (`.env`, keys, password vaults) and cloud-only OneDrive files.
- **Local only.** Nothing is uploaded.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m pytest
```

## Typical use

```powershell
linis scan          # read-only scan of Downloads, Desktop, Documents, Pictures, Videos
linis status        # disk usage, what can be cleaned, protected projects
linis quick         # pre-ticks high-confidence junk, then opens the checklist
linis clean         # shows the list and asks y/N, then moves the files to the Recycle Bin
linis undo          # changed your mind? restores the last clean
```

| Group | Commands |
|---|---|
| Look (read-only) | `scan`, `status`, `projects`, `files`, `dupes`, `show <id>`, `explain <id>`, `storage` |
| Decide | `quick`, `review [--ai]`, `mark <id…>`, `unmark <id…>`, `keep <id…>` / `keep --pattern "*.psd"` |
| Act | `clean [--dry-run]`, `undo [batch]`, `history`, `move <id> <folder>` |
| Settings | `config folders list/add/remove/reset`, `config rules`, `config set <rule> <value>`, `info` |

Every suggestion has a **confidence** level:
- ●●● **high:** proven redundant (an exact duplicate whose copy stays, an installer for an app you have, an unfinished download, a zip that's already extracted). Quick Clean pre-ticks these.
- ●●○ **medium:** probably unneeded (an old installer with no matching app, leftovers from a saved web page). Listed, but not ticked.
- ●○○ **low:** big and old. Shown only with `linis files --all`.

Personal files (documents, photos, videos), recent files and important-sounding names (resume, thesis, receipt …) are never pre-ticked.

## Where is my disk space going?

`linis storage` measures the whole drive and explains the big items in plain words: Temp files, app caches, game data, Windows, installed apps. It is **read-only** (sizes and dates only, no file contents are read) and shows space really used on disk, so sparse files such as Google Play Games' disk image aren't over-counted. The first run takes about 2 minutes; the report is saved and reused for a day (`--refresh` measures again). Look inside any folder with `linis storage --in <folder>`.

Linis does not clean AppData itself (apps keep settings there). The report points to Windows' own tools instead, such as Settings > System > Storage > Temporary files.

## Optional: AI summaries (local)

With [Ollama](https://ollama.com) running, `linis explain <id>` asks a local model (default `qwen2.5:3b`) what a file is for, and `linis review --ai` adds that note to every file in the review list.

- **Advice only.** It never ticks, unticks or deletes anything, and it can't be more permissive than Linis's evidence: if Linis has no proof a file is redundant, "probably safe" is shown as "unsure".
- **Never sees protected files.** Secrets, project files, system files and cloud-only files are never read or sent.
- **Local only.** Linis refuses any Ollama address that isn't `localhost`. The model gets a short text digest (facts plus at most about 2,000 characters), never the raw file.
- Answers are cached, so a file is only asked about once (use `--refresh` to ask again). The first call is slow while Ollama loads the model.

```powershell
ollama pull qwen2.5:3b
linis explain 42
```

Every action is written to `%USERPROFILE%\.linis\audit.log`.

## Try it on fake files first

```powershell
.\.venv\Scripts\python scripts\make_sandbox.py          # creates %USERPROFILE%\LinisSandbox
.\.venv\Scripts\linis --sandbox "$HOME\LinisSandbox" scan
.\.venv\Scripts\linis --sandbox "$HOME\LinisSandbox" quick
```

The tests use the same kind of sandbox and never touch your real files. Tests that use the real Recycle Bin restore their fake files afterwards.
