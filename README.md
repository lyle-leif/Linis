# Linis

*Linis* (Filipino for "clean") is a safe cleanup tool for Windows. It finds what you can remove, tells you why, and waits for your decision. It runs on your computer and uploads nothing.

## The app

![Linis desktop app: overview, temporary files, suggestions, apps, storage and the assistant](docs/showreel-app.gif)

## The command line

![Linis in the terminal: scan, files, quick, clean, undo, temp and apps](docs/showreel-cli.gif)

<sub>Both demos were recorded on made-up files.</sub>

## Safety

- **Recycle Bin first.** Cleaning your files moves them to the Recycle Bin, and `linis undo` brings them back.
- **Nothing happens without your yes.** Scanning and looking never change anything. The one exception you can choose: weekly Temp cleaning, off by default.
- **Permanent deletes are spelled out.** Old temporary files need a confirmation that shows the size. Emptying Linis's items from the bin, or app leftovers too big for it, needs the typed word `delete`. Developer caches are cleared by each tool's own command after your yes.
- **Code is protected.** Git repositories, code folders, source files, secrets (`.env`, keys) and system folders can't be cleaned.

## Install

Download `Linis-Setup-<version>.exe` from the [latest release](https://github.com/lyle-leif/Linis/releases/latest) and run it. It installs for you only, with no admin prompt.

The installer isn't code-signed, so Windows SmartScreen may warn: choose **More info → Run anyway**.

The assistant and the Screenshot Analyzer are optional and need [Ollama](https://ollama.com/download). `linis doctor` shows what's missing.

## Quick start

```powershell
linis gui      # open the app
```

Or in the terminal:

```powershell
linis scan     # look (read-only)
linis quick    # pre-tick the proven junk
linis clean    # move it to the Recycle Bin, after your y
linis undo     # changed your mind
```

## Commands

Add `--help` to any command for all its options.

### Look (changes nothing)

| Command | What it does |
|---|---|
| `linis scan` | Scan Downloads, Desktop, Documents, Pictures and Videos |
| `linis status` | Disk use, what can be cleaned, protected projects |
| `linis files [--type installer] [--sort size]` | Suggestions, each with an ID and a reason |
| `linis show <id>` | Everything about one file, with a preview |
| `linis explain <id>` | Ask the local AI what a file is for |
| `linis dupes` | Identical files |
| `linis projects` | Your protected code projects |
| `linis storage [--in <folder>]` | Where your disk space went |
| `linis watch [--once]` | Watch Downloads and say what can go |

### Choose

| Command | What it does |
|---|---|
| `linis quick` | Tick the high-confidence items and review them |
| `linis browse [folder]` | Full-screen file browser for ticking |
| `linis review [--ai]` | Checklist of everything ticked |
| `linis mark <id…>` / `linis unmark <id…>` | Tick or untick |
| `linis keep <id…>` / `linis keep --pattern "*.psd"` | Never suggest these again |

### Act

| Command | What it does |
|---|---|
| `linis clean [--dry-run]` | Move ticked files to the Recycle Bin |
| `linis undo [batch]` / `linis history` | Restore, and see past cleanups |
| `linis move <id> <folder>` | Move a file instead of cleaning it |
| `linis bin` | Uninstall leftovers still in the Recycle Bin |
| `linis bin empty --linis-only` | Permanently delete only what Linis put there |

### Temporary files and developer caches

| Command | What it does |
|---|---|
| `linis temp [--days 30]` | See what is old, new or in use |
| `linis temp clean [--recycle]` | Delete old temporary files |
| `linis temp never add <folder>` | Never touch this folder |
| `linis temp --set auto=weekly` | Clean Temp every week |
| `linis caches` | Sizes of npm, pnpm, yarn, pip, NuGet, Gradle, Docker, Ollama and Hugging Face caches |
| `linis caches clear <tool>` | Clear one with its own command |

### Apps

| Command | What it does |
|---|---|
| `linis apps` | Apps by the space they really use |
| `linis apps show <name>` | Where an app keeps its data |
| `linis apps uninstall <name>` | Run its uninstaller, then recycle the leftovers |
| `linis apps uninstall <name> --cache-only` | Only clear its cache |
| `linis apps uninstall <name> --force` | For when its own uninstaller fails |

### Big Windows files

These use Windows' own commands, shown before you confirm.

| Command | What it does |
|---|---|
| `linis system` | Sizes and what you can do |
| `linis system hibernate off` / `reduced` / `on` | Free or restore the hibernation file |
| `linis system compact <disk>` | Shrink a WSL or Docker disk |
| `linis system wsl-shutdown` | Stop WSL so its disk can be compacted |
| `linis system update-cleanup` / `update-downloads` | Windows Update leftovers |
| `linis system delivery-cache` | Delivery Optimization cache |
| `linis system reserved off` / `on`, `restore-points` | Reserved storage and restore points |

### Screenshots and assistant (local AI)

| Command | What it does |
|---|---|
| `linis screens` | Read and tag your screenshots; suggest only the safe ones |
| `linis screens find <words>` | Search them |
| `linis screens forget` | Erase what was read from them |
| `linis chat` | Ask about your files; type `exit` to leave |
| `linis do "clean my downloads"` | Give the assistant one job |

The assistant can look, scan and tick, but it can't delete: you always confirm.

### Settings

| Command | What it does |
|---|---|
| `linis info` / `linis doctor` | Where Linis keeps data; check the optional parts |
| `linis config rules` / `set <rule> <value>` | Cleanup rules |
| `linis config folders list` / `add` / `remove` / `reset` | Which folders are scanned |
| `linis startup on` / `off` / `status` | Start a notify-only tray icon with Windows (off by default) |

## Build from source

Needs Python 3.12 or newer.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev,gui,screens,app]"
.\.venv\Scripts\python -m pytest
```

To build the installer (needs [Inno Setup](https://jrsoftware.org/isinfo.php)):

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

To try Linis on fake files:

```powershell
.\.venv\Scripts\python scripts\make_sandbox.py
.\.venv\Scripts\linis --sandbox "$HOME\LinisSandbox" gui
```

## Privacy and license

[PRIVACY.md](PRIVACY.md) · [MIT License](LICENSE) · [Requirements](PRD.md)
