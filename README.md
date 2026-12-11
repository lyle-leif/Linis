# Linis

*Linis* (Filipino: "clean") is a local, safety-first cleanup tool for a Windows developer laptop.
It finds what you can safely remove, explains **why**, and lets you decide. See [PRD.md](PRD.md) for the full requirements.

## Promises

- **Coding projects are untouchable.** Every folder with `.git` (and every code folder) is protected. No command can delete from it.
- **Read-only until you say so.** `scan`, `status`, `files` and the other "Look" commands never change anything.
- **Review first, then confirm.** Nothing is deleted until you tick it, run `linis clean` and answer **y**. Big batches need the file count typed.
- **Recycle Bin only, with Undo.** `linis undo` restores the last cleanup. Linis never deletes permanently, and it refuses a file that wouldn't fit in the bin.
- **Re-checked at the last second.** A file that changed after the scan, a file now inside a project, or a duplicate whose kept copy is gone or different is dropped from the batch.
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
| Look (read-only) | `scan`, `status`, `projects`, `files`, `dupes`, `show <id>` |
| Decide | `quick`, `review`, `mark <id…>`, `unmark <id…>`, `keep <id…>` / `keep --pattern "*.psd"` |
| Act | `clean [--dry-run]`, `undo [batch]`, `history`, `move <id> <folder>` |
| Settings | `config folders list/add/remove/reset`, `config rules`, `config set <rule> <value>`, `info` |

Every suggestion has a **confidence** level:
- ●●● **high:** proven redundant (an exact duplicate whose copy stays, an installer for an app you have, an unfinished download, a zip that's already extracted). Quick Clean pre-ticks these.
- ●●○ **medium:** probably unneeded (an old installer with no matching app, leftovers from a saved web page). Listed, but not ticked.
- ●○○ **low:** big and old. Shown only with `linis files --all`.

Personal files (documents, photos, videos), recent files and important-sounding names (resume, thesis, receipt …) are never pre-ticked.

Every action is written to `%USERPROFILE%\.linis\audit.log`.

## Try it on fake files first

```powershell
.\.venv\Scripts\python scripts\make_sandbox.py          # creates %USERPROFILE%\LinisSandbox
.\.venv\Scripts\linis --sandbox "$HOME\LinisSandbox" scan
.\.venv\Scripts\linis --sandbox "$HOME\LinisSandbox" quick
```

The tests use the same kind of sandbox and never touch your real files. Tests that use the real Recycle Bin restore their fake files afterwards.
