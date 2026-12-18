# Linis

*Linis* (Filipino for "clean") is a safe cleanup tool for Windows. It finds what you can remove, tells you why, and waits for your decision. It runs on your computer and uploads nothing.

## The app

The app shows what fills your drive, then lets you review before anything moves. Walis, the assistant, answers in a chat bubble on any page and asks yes or no before it does anything. It comes in a green or a black-and-white look.

![Linis desktop app: overview with what fills the drive, storage, apps, clean, screenshots, recycle bin, and the assistant asking yes or no](docs/showreel-app.gif)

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

The assistant and the Screenshot Analyzer are optional and need [Ollama](https://ollama.com/download). `linis doctor` shows what's missing. In the app, new screenshots in Pictures\Screenshots are found and analyzed by themselves, no scan needed (a switch on the Screenshots page turns it off). Linis only suggests; nothing is deleted or ticked.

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

<table>
<thead>
<tr><th align="left" width="450">Command</th><th align="left" width="550">What it does</th></tr>
</thead>
<tbody>
<tr><td><code>linis scan</code></td><td>Scan Downloads, Desktop, Documents, Pictures and Videos</td></tr>
<tr><td><code>linis status</code></td><td>Disk use, what can be cleaned, protected projects</td></tr>
<tr><td><code>linis files [--type installer] [--sort size]</code></td><td>Suggestions, each with an ID and a reason</td></tr>
<tr><td><code>linis show &lt;id&gt;</code></td><td>Everything about one file, with a preview</td></tr>
<tr><td><code>linis explain &lt;id&gt;</code></td><td>Ask the local AI what a file is for</td></tr>
<tr><td><code>linis dupes</code></td><td>Identical files</td></tr>
<tr><td><code>linis projects</code></td><td>Your protected code projects</td></tr>
<tr><td><code>linis storage [--in &lt;folder&gt;]</code></td><td>Where your disk space went</td></tr>
<tr><td><code>linis watch [--once]</code></td><td>Watch Downloads and say what can go</td></tr>
</tbody>
</table>

### Choose

<table>
<thead>
<tr><th align="left" width="450">Command</th><th align="left" width="550">What it does</th></tr>
</thead>
<tbody>
<tr><td><code>linis quick</code></td><td>Tick the high-confidence items and review them</td></tr>
<tr><td><code>linis browse [folder]</code></td><td>Full-screen file browser for ticking</td></tr>
<tr><td><code>linis review [--ai]</code></td><td>Checklist of everything ticked</td></tr>
<tr><td><code>linis mark &lt;id…&gt;</code> / <code>linis unmark &lt;id…&gt;</code></td><td>Tick or untick</td></tr>
<tr><td><code>linis keep &lt;id…&gt;</code> / <code>linis keep --pattern "*.psd"</code></td><td>Never suggest these again</td></tr>
</tbody>
</table>

### Act

<table>
<thead>
<tr><th align="left" width="450">Command</th><th align="left" width="550">What it does</th></tr>
</thead>
<tbody>
<tr><td><code>linis clean [--dry-run]</code></td><td>Move ticked files to the Recycle Bin</td></tr>
<tr><td><code>linis undo [batch]</code> / <code>linis history</code></td><td>Restore, and see past cleanups</td></tr>
<tr><td><code>linis move &lt;id&gt; &lt;folder&gt;</code></td><td>Move a file instead of cleaning it</td></tr>
<tr><td><code>linis bin</code></td><td>Uninstall leftovers still in the Recycle Bin</td></tr>
<tr><td><code>linis bin empty --linis-only</code></td><td>Permanently delete only what Linis put there</td></tr>
</tbody>
</table>

### Temporary files and developer caches

<table>
<thead>
<tr><th align="left" width="450">Command</th><th align="left" width="550">What it does</th></tr>
</thead>
<tbody>
<tr><td><code>linis temp [--days 30]</code></td><td>See what is old, new or in use</td></tr>
<tr><td><code>linis temp clean [--recycle]</code></td><td>Delete old temporary files</td></tr>
<tr><td><code>linis temp never add &lt;folder&gt;</code></td><td>Never touch this folder</td></tr>
<tr><td><code>linis temp --set auto=weekly</code></td><td>Clean Temp every week</td></tr>
<tr><td><code>linis caches</code></td><td>Sizes of npm, pnpm, yarn, pip, NuGet, Gradle, Docker, Ollama and Hugging Face caches</td></tr>
<tr><td><code>linis caches clear &lt;tool&gt;</code></td><td>Clear one with its own command</td></tr>
</tbody>
</table>

### Apps

<table>
<thead>
<tr><th align="left" width="450">Command</th><th align="left" width="550">What it does</th></tr>
</thead>
<tbody>
<tr><td><code>linis apps</code></td><td>Apps by the space they really use</td></tr>
<tr><td><code>linis apps show &lt;name&gt;</code></td><td>Where an app keeps its data</td></tr>
<tr><td><code>linis apps uninstall &lt;name&gt;</code></td><td>Run its uninstaller, then recycle the leftovers</td></tr>
<tr><td><code>linis apps uninstall &lt;name&gt; --cache-only</code></td><td>Only clear its cache</td></tr>
<tr><td><code>linis apps uninstall &lt;name&gt; --force</code></td><td>For when its own uninstaller fails</td></tr>
</tbody>
</table>

### Big Windows files

These use Windows' own commands, shown before you confirm.

<table>
<thead>
<tr><th align="left" width="450">Command</th><th align="left" width="550">What it does</th></tr>
</thead>
<tbody>
<tr><td><code>linis system</code></td><td>Sizes and what you can do</td></tr>
<tr><td><code>linis system hibernate off</code> / <code>reduced</code> / <code>on</code></td><td>Free or restore the hibernation file</td></tr>
<tr><td><code>linis system compact &lt;disk&gt;</code></td><td>Shrink a WSL or Docker disk</td></tr>
<tr><td><code>linis system wsl-shutdown</code></td><td>Stop WSL so its disk can be compacted</td></tr>
<tr><td><code>linis system update-cleanup</code> / <code>update-downloads</code></td><td>Windows Update leftovers</td></tr>
<tr><td><code>linis system delivery-cache</code></td><td>Delivery Optimization cache</td></tr>
<tr><td><code>linis system reserved off</code> / <code>on</code>, <code>restore-points</code></td><td>Reserved storage and restore points</td></tr>
</tbody>
</table>

### Screenshots and assistant (local AI)

<table>
<thead>
<tr><th align="left" width="450">Command</th><th align="left" width="550">What it does</th></tr>
</thead>
<tbody>
<tr><td><code>linis screens</code></td><td>Read and tag your screenshots; suggest only the safe ones</td></tr>
<tr><td><code>linis screens find &lt;words&gt;</code></td><td>Search them</td></tr>
<tr><td><code>linis screens forget</code></td><td>Erase what was read from them</td></tr>
<tr><td><code>linis chat</code></td><td>Ask about your files; type <code>exit</code> to leave</td></tr>
<tr><td><code>linis do "clean my downloads"</code></td><td>Give the assistant one job</td></tr>
</tbody>
</table>

The assistant can look, scan and tick, but it can't delete: you always confirm.

### Settings

<table>
<thead>
<tr><th align="left" width="450">Command</th><th align="left" width="550">What it does</th></tr>
</thead>
<tbody>
<tr><td><code>linis info</code> / <code>linis doctor</code></td><td>Where Linis keeps data; check the optional parts</td></tr>
<tr><td><code>linis config rules</code> / <code>set &lt;rule&gt; &lt;value&gt;</code></td><td>Cleanup rules</td></tr>
<tr><td><code>linis config folders list</code> / <code>add</code> / <code>remove</code> / <code>reset</code></td><td>Which folders are scanned</td></tr>
<tr><td><code>linis startup on</code> / <code>off</code> / <code>status</code></td><td>Start a notify-only tray icon with Windows (off by default)</td></tr>
</tbody>
</table>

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
