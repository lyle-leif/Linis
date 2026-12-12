# Linis

*Linis* (Filipino: "clean") is a local, safety-first cleanup tool for a Windows developer laptop.
It finds what you can safely remove, explains **why**, and lets you decide. See [PRD.md](PRD.md) for the full requirements.

## Promises

- **Coding projects are untouchable.** Every folder with `.git` (and every code folder) is protected. No command can delete from it.
- **Read-only until you say so.** `scan`, `status`, `files` and the other "Look" commands never change anything.
- **Review first, then confirm.** Nothing is deleted until you tick it, run `linis clean` and answer **y**. Big batches need the file count typed.
- **Recycle Bin first, with Undo.** `linis undo` restores the last cleanup. Cleaning files never deletes permanently, and refuses a file that wouldn't fit in the bin. The only permanent deletes are ones you type `delete` for (app leftovers too big for the bin, emptying Linis's own items from the bin), and old temporary files, which you confirm with a button that shows the size and says it can't be undone.
- **Re-checked at the last second.** A file that changed after the scan, a file now inside a project, or a duplicate whose kept copy is gone or different is dropped from the batch.
- **Everything related to programming is protected, anywhere.** Source and config files (`.py`, `.js`, `.html`, `.json`, `.sql`, `.ipynb` ...) and the setup files of developer tools (Python, Node, Git, JDK, VS Code, JetBrains IDEs, databases, Docker ...) can't be marked, moved or deleted. Parts of saved web pages are the exception.
- **Never touched:** Windows, Program Files and AppData (except old Temp files, developer caches and an app you remove, below, when you choose), dotfolders (`.ssh`, `.git` …), secrets (`.env`, keys, password vaults) and cloud-only OneDrive files.
- **Local only.** Nothing is uploaded. See [PRIVACY.md](PRIVACY.md).

Released under the [MIT License](LICENSE).

## Install (Windows app)

Download `Linis-Setup-<version>.exe` from the [latest release](https://github.com/lyle-leif/Linis/releases/latest) (or build it yourself, below) and run it.
- Installs for **you only**, in `%LOCALAPPDATA%\Programs\Linis`, with **no admin prompt**.
- Adds Linis to the Start menu, plus an optional desktop icon.
- Optionally puts the `linis` command on your PATH. Open a **new** terminal afterwards.
- Linis isn't code-signed, so Windows SmartScreen may warn the first time: choose **More info → Run anyway**.
- Uninstall from Windows **Settings → Apps → Installed apps → Linis**. The uninstaller removes only what the installer added: the program folder, the shortcuts, its PATH entry and its startup entry. Your Linis data in `%USERPROFILE%\.linis` (cleanup history, Undo information, settings) stays until you delete it yourself.

Optional parts (the assistant and the Screenshot Analyzer) use [Ollama](https://ollama.com/download) on this laptop. The **Setup** card on the Overview page, or `linis doctor`, shows what's missing and the exact command for it. Linis never downloads them itself.

### Start with Windows (off by default)

Turn it on with the **Start with Windows** switch on the Overview page, the installer's checkbox, the tray menu or `linis startup on`. A tray icon then watches Downloads in the background and shows a Windows notification when something can go: "setup.exe (45 MB) can go: Discord is installed." It **never deletes or ticks anything**: you open Linis and decide. Turn it off with the same switch or `linis startup off`.

### Build the installer yourself

```powershell
.\.venv\Scripts\python -m pip install -e ".[gui,screens,app]"
winget install JRSoftware.InnoSetup
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

The build gives `dist\Linis\` (`Linis.exe` for the window, `linis-cli.exe` for the terminal; the installer adds `bin\linis.cmd` to PATH) and `dist\Linis-Setup-<version>.exe`.

## Setup (from source)

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m pytest
```

## Desktop app (black theme)

```powershell
.\.venv\Scripts\python -m pip install -e ".[gui]"
linis gui
```

A window with seven pages: **Overview**, **Storage**, **Apps**, **Clean**, **Screenshots**, **Recycle Bin** and **Assistant**.
It uses the same safe core as the commands, with the same rules:
- every action asks you first;
- removing an app runs the app's own uninstaller, and its leftovers go to the Recycle Bin;
- anything permanent needs you to type `delete`;
- Undo works the same as `linis undo`.

The window runs on this laptop: no web server, no port, nothing online. The page never sends file paths to delete. It sends an app name or a file id, and Python re-checks every safety rule itself.
Try it on fake files first: `linis --sandbox <folder> gui`.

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
| Look (read-only) | `scan`, `status`, `projects`, `files`, `dupes`, `show <id>`, `explain <id>`, `storage`, `apps`, `watch` |
| Decide | `browse [folder]`, `quick`, `review [--ai]`, `mark <id…>`, `unmark <id…>`, `keep <id…>` / `keep --pattern "*.psd"` |
| Act | `clean [--dry-run]`, `undo [batch]`, `history`, `move <id> <folder>` |
| Assistant | `chat`, `do "<task>"` (free local AI; it does what you ask after your answer, or tells you why not) |
| Recycle Bin | `bin` (Linis's own items still in the bin), `bin empty --linis-only` (typed `delete`; never the whole bin) |
| Settings | `config folders list/add/remove/reset`, `config rules`, `config set <rule> <value>`, `info` |

Every suggestion has a **confidence** level:
- ●●● **high:** proven redundant (an exact duplicate whose copy stays, an installer for an app you have, an unfinished download, a zip that's already extracted). Quick Clean pre-ticks these.
- ●●○ **medium:** probably unneeded (an old installer with no matching app, leftovers from a saved web page). Listed, but not ticked.
- ●○○ **low:** big and old. Shown only with `linis files --all`.

Personal files (documents, photos, videos), recent files and important-sounding names (resume, thesis, receipt …) are never pre-ticked.

## Browse and pick files yourself

`linis browse` opens a full-screen file browser: folders on the left, the files inside on the right, with size, age and Linis's suggestion (● high, amber ● medium). Move with the arrow keys, **space** ticks a file (or every allowed file in a folder), **/** filters by name, **s** sorts by name/size/age, **v** peeks inside a file (read-only), **e** asks the local AI about it, **r** opens the review list and **c** goes to `linis clean`.

You can look at any folder, but you can only tick files inside your scan folders (Downloads, Desktop, Documents, Pictures, Videos). Projects, programming files, secrets, AppData and system folders show a 🔒 with the reason. Ticks are ordinary marks: `review`, `clean` and `undo` work the same, and `clean` re-checks every file before it goes to the Recycle Bin.

## Chat with the assistant (free, local)

`linis chat` starts a conversation with an assistant that runs on your own laptop through [Ollama](https://ollama.com): no account, no API key, nothing is uploaded, no cost. Ask things like *"what is taking space?"*, *"why can't I delete hello-repo?"* or *"clean my downloads"*. `linis do "clean my downloads"` gives it one job and exits.

The assistant can look things up, scan, tick and untick files, and explain its picks with Linis's evidence. It **argues back**: if you ask it to tick something that looks important (a personal document, a recent file, an important name, no proof it's redundant), it shows the evidence and you have to answer **y** yourself to tick it anyway. Protected files can never be ticked, whatever you or the assistant say.

It **cannot delete**. When it wants to clean, Linis shows you the normal `linis clean` list and waits for *your* y. Undo still works. Slash commands (`/status`, `/scan`, `/quick`, `/browse`, `/review`, `/clean`, `/undo`, `/storage`) work even when the AI is off.

Common questions are answered by Linis's own code with **real tables** (no made-up numbers): *"what eats my storage?"*, *"show all"*, *"what's inside Temp?"*, *"what's inside that?"*, *"is it safe to delete it?"*, *"what can I clean?"*. The assistant remembers what you were talking about, so "that" and "it" work. Asking it to tick a file by name ("tick thesis.docx", "mark it anyway") always goes through Linis's safety checks, which tick it, refuse it, or argue with the evidence and wait for your y.

Model: `auto` picks the best fit you have installed (`qwen2.5:3b` → `qwen2.5:7b` → `llama3.1:8b`; all free). Get the recommended one with `ollama pull qwen2.5:3b`, or choose your own with `linis config set ollama_model <name>`.

## Apps that use your space

`linis apps` lists your installed apps by the space they really use: the program folder **plus** their cache/data folders in AppData and ProgramData (read-only, measured on disk), with when each was last active and a tip (e.g. "most of CapCut's size is your own projects, not cache"). `linis apps show <name>` shows where an app keeps its data.

`linis apps uninstall <name>` (or in the chat: *"delete CapCut"*) shows the plan and lets you choose:

1. **Remove the app and all its data**
2. **Remove the app but keep your own work** (Linis finds folders like `User Data\Projects`, Drafts, Saves and shows their size first; for CapCut that's usually most of the space)
3. **Only clear its cache** (Cache, GPUCache, logs…; the app stays; `--cache-only`)

Then it starts the app's **own official uninstaller** (you click through it), waits until Windows confirms it's gone, re-measures what's left, and moves the leftovers to the **Recycle Bin** after your **y**. Nothing that's running, nothing another app uses, no publisher folder and no code project is ever touched. Anything too big for the Recycle Bin would be permanent, so it needs the typed word `delete`.

Space only comes back when items leave the Recycle Bin, so Linis then offers to permanently delete **only its own items** from the bin (typed `delete`, never the whole bin). Kept them? Later: *"empty CapCut leftovers"* or `linis bin empty --linis-only`. Uninstalling can't be undone with `linis undo`; leftovers can, while they're in the bin.

**Force remove.** If an app's own uninstaller won't start, fails, or leaves the app still listed, Linis offers **Force remove** (desktop app, `linis apps uninstall <name> --force`, or say *"force remove CapCut"*). It never offers it first. It:
- moves the program folder, the app's data and its shortcuts to the Recycle Bin, and keeps your own work (Projects, Saves…);
- saves a backup of Windows' uninstall entry, then removes the entry;
- records everything as one batch, so `linis undo` puts the files back and restores the entry.

Apps in Program Files need the normal Windows admin prompt. Declining it changes nothing.

**Programming tools** (Python, VS Code, Node.js, Git) can be removed only after you type the app's exact name, because your code projects may stop working. **Windows parts, drivers and shared runtimes** are never removed, not even by force.

### The chat does it, or tells you why not

Ask in plain words (English or Tagalog: *"burahin mo capcut"*): *"delete CapCut"*, *"clear Discord cache"*, *"clear temp files"* (opens Windows' Storage Sense), *"scan"*, *"clean"*, *"undo"*, *"empty CapCut leftovers"*. Anything that changes something waits for your answer in the terminal. If Linis can't do something ("move my photos to D:"), it says why and offers what it can do; say *"why"* for the reason, *"yes"* to accept the offer.

## Screenshot Analyzer

```powershell
.\.venv\Scripts\python -m pip install -e ".[screens]"
ollama pull qwen2.5vl:3b      # free local vision model (~3.2 GB); optional, text-only without it
linis screens                 # analyze new screenshots, then a summary by tag
```

Linis reads each screenshot's text with Windows' own **offline** text recognition and asks a **local** vision model what it shows. Each screenshot gets a short caption and tags: chat, receipt, school, code, meme, document… Nothing is uploaded. It's also in the desktop app (**Screenshots** page) and the chat ("analyze my screenshots", "find my GCash screenshot").

It only **suggests**:
- blank screenshots;
- near-copies: same picture and same text, and the newest copy stays;
- memes, games or social posts older than 30 days.

**Receipts, school work, IDs, code, errors, documents and anything personal are never suggested.** Like all personal files, screenshots are never ticked automatically: you tick them yourself, then the normal Clean → Recycle Bin → Undo flow applies. Screenshots from the last 14 days are analyzed but not suggested yet.

The text read from your screenshots can be private. It stays in Linis's local database, is never shown in lists, and `linis screens forget` erases it.

## Watch your Downloads

`linis watch` keeps an eye on Downloads **only while that window is open**. For background watching, use the opt-in tray (*Start with Windows*, above). When a download finishes it tells you if it can go: an installer for an app you already have, an exact duplicate, a zip you already extracted, a download stuck half-way, or "you just installed X, its installer can go". It never deletes; `--mark` ticks the proven ones for `linis review` / `linis clean`. `--once` checks once and exits. Ctrl+C stops it.

## Where is my disk space going?

`linis storage` measures the whole drive and explains the big items in plain words: Temp files, app caches, game data, Windows, installed apps. It is **read-only** (sizes and dates only, no file contents are read) and shows space really used on disk, so sparse files such as Google Play Games' disk image aren't over-counted. The first run takes about 2 minutes; the report is saved and reused for a day (`--refresh` measures again). Look inside any folder with `linis storage --in <folder>`: every subfolder and file with its size, a one-line summary of what's inside (file types, how old, a peek at documents) and whether Linis can clean it (`--all` lists everything).

Linis does not clean the rest of AppData (apps keep settings there). For Temp and developer caches, see below.

## Temporary files and developer caches (v1.1)

Programs leave installers, update copies and unpacked files in Temp and never clean up. **You choose what, when and how**; Linis gives defaults and only blocks what is truly unsafe.

```powershell
linis temp                         # read-only: what is old, what is new, what is in use, biggest sources
linis temp --days 30               # or --all-not-in-use
linis temp clean                   # asks y/N, then deletes permanently (they are throw-away files)
linis temp clean --recycle --exclude "C:\Users\me\AppData\Local\Temp\keep"
linis temp --set older_days=3      # destination=recycle, windows=true, auto=weekly
linis temp never add <folder>      # never touch this folder
linis caches                       # npm, pnpm, yarn, pip, NuGet, Gradle, Docker, Ollama, Hugging Face
linis caches clear npm             # runs `npm cache clean --force` after your y
linis caches clear ollama llama3.1:8b
```

In the desktop app it's the top of the **Clean** page: pick the age and destination, scan, untick what you want to keep, then **Delete N GB**.

- Old means nothing inside changed or arrived after the cutoff (7 days by default). A folder with some new files is split: only its old parts are offered.
- Anything in use is skipped: a program running from the folder, a folder named like a running program, a file a program has open. Locked files are left and reported.
- Links and junctions are never followed. Every item is checked again right before it is deleted. Linis's own data is never touched.
- Permanent is the default because Temp files are throw-away and the Recycle Bin (27 GB here) frees no space until emptied. Choose the Recycle Bin if you prefer; Linis asks before deleting anything that doesn't fit.
- `C:\Windows\Temp` only if you turn it on (Windows asks for admin). Weekly auto-clean is off by default; when on, it is one Task Scheduler task (`\Linis\Temp clean`) using your saved settings, and turning it off removes it.
- Caches are cleared only by the tool's own command, shown before you say yes. Docker's images and volumes only if you tick them. Docker Desktop's disk file doesn't shrink by itself: use Docker Desktop > Troubleshoot > Clean / Purge data.

## Big hidden files (v1.2)

Some of the biggest files on C: are Windows' own: the hibernation file (about 10 GB here), WSL and Docker disk images that grow but never shrink, and old update components. Linis never deletes them; it runs **Windows' own command** for each after your yes, with the normal admin prompt.

```powershell
linis system                         # read-only: sizes, what each is, what you can do
linis system hibernate off           # or reduced (keeps Fast Startup) / on (the undo)
linis system compact ubuntu --trim   # compact a WSL disk (WSL/Docker must be stopped)
linis system compact docker-data     # clear Docker in `linis caches` first
linis system update-cleanup          # DISM /StartComponentCleanup (never /ResetBase)
linis system restore-points          # measure only
```

- Each confirm shows the exact command, what you give up and how to undo it. Turning hibernation off also turns off Fast Startup, and if your battery runs out during sleep, unsaved work is lost.
- Compacting and DISM can't be stopped once started: Linis keeps the laptop awake, never kills them on a timeout, and refuses to start on battery below 30%. Don't start Docker or WSL until it finishes.
- The page file is explained but never changed.

In the app it's the **Big hidden files** card on the Clean page.

## Speed (v1.2.1)

Folder sizes use what Windows' folder listing already returns, the developer tools are asked side by side, and the app answers read-only pages in parallel while changes still run one at a time. The Overview and the Clean page show the last measured sizes at once and re-measure in the background. The chat answers greetings without the AI, shows replies as they're written, and loads the model when you open it. `python -m linis.devtools.bench` times the slow spots without changing anything.

"auto" now picks `qwen2.5:3b` first: it fits a 6 GB GPU completely and scored the same as `qwen2.5:7b` on `linis.devtools.eval_chat`. You can still choose a bigger model in the settings.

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
