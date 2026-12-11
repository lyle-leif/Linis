"""Label files by what they are: installer, archive, document, image, ...

Labels come from the extension plus a few name/location hints. No file is
opened here.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from .config import Context, is_within

ARCHIVE = {".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".zst", ".iso", ".cab"}
DOCUMENT = {
    ".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".odt", ".ods", ".odp",
    ".txt", ".md", ".rtf", ".csv", ".epub", ".pages", ".key", ".numbers",
}
IMAGE = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".heif", ".svg", ".tif", ".tiff",
         ".ico", ".raw", ".cr2", ".nef", ".arw", ".dng", ".psd", ".avif"}
VIDEO = {".mp4", ".mkv", ".mov", ".avi", ".wmv", ".webm", ".flv", ".m4v", ".3gp", ".mpg", ".mpeg", ".ts"}
AUDIO = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma"}
CODE = {".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".c", ".cpp", ".h", ".hpp", ".cs", ".go", ".rs",
        ".rb", ".php", ".html", ".css", ".scss", ".json", ".yaml", ".yml", ".toml", ".ipynb", ".sql",
        ".sh", ".ps1", ".bat", ".kt", ".swift", ".dart", ".lua", ".ino", ".vue", ".svelte"}
INSTALLER_ALWAYS = {".msi", ".msix", ".msixbundle", ".appx", ".appxbundle"}
PARTIAL = {".crdownload", ".part", ".partial", ".download", ".opdownload", ".!ut", ".tmp", ".temp"}

_INSTALLER_HINT = re.compile(r"(setup|install|installer|x64|x86|amd64|arm64|win64|win32|\bv?\d+\.\d+)", re.I)
_SCREENSHOT_HINT = re.compile(r"^(screenshot|screen shot|screen_shot|capture|snip|scrn|screen recording)", re.I)

LABELS = ("installer", "archive", "document", "image", "screenshot", "video", "audio",
          "code", "junk", "program", "other")


def label(name: str, path: str | Path, ctx: Context) -> str:
    ext = os.path.splitext(name)[1].lower()
    lower = name.lower()
    if ext in PARTIAL or lower == "thumbs.db" or lower.startswith("~$") or ext == ".dmp":
        return "junk"
    if ext in INSTALLER_ALWAYS:
        return "installer"
    if ext == ".exe":
        downloads = ctx.folders.get("Downloads")
        directly_in_downloads = downloads is not None and os.path.normcase(str(Path(path).parent)) == os.path.normcase(str(downloads))
        if directly_in_downloads or (_INSTALLER_HINT.search(name) and not saved_webpage(path)):
            return "installer"
        return "program"
    if ext in ARCHIVE:
        return "archive"
    if ext in IMAGE:
        shots = ctx.folders.get("Screenshots")
        if _SCREENSHOT_HINT.match(name) or (shots is not None and is_within(Path(path), shots)):
            return "screenshot"
        return "image"
    if ext in VIDEO:
        return "video"
    if ext in AUDIO:
        return "audio"
    if ext in DOCUMENT:
        return "document"
    if ext in CODE:
        return "code"
    return "other"


PERSONAL = {"document", "image", "screenshot", "video", "audio"}


def folder_rank(path: str | Path, ctx: Context) -> int:
    """Lower = better place to KEEP a copy (Documents/Pictures/Videos > Desktop > other > Downloads)."""
    p = Path(path)
    for name, rank in (("Documents", 0), ("Pictures", 0), ("Videos", 0), ("Desktop", 1), ("Downloads", 3)):
        f = ctx.folders.get(name)
        if f is not None and is_within(p, f):
            return rank
    return 2


_PAGE_EXTS = (".html", ".htm", ".mhtml", ".xhtml")


def webpage_folder(path: str | Path) -> Path | None:
    """The ``Page_files`` folder this file sits in (a "Save page as" resources folder), if any."""
    for parent in list(Path(path).parents)[:6]:
        low = parent.name.lower()
        if any(low.endswith(suf) and len(low) > len(suf) for suf in ("_files", ".files")):
            return parent
    return None


def saved_webpage(path: str | Path) -> Path | None:
    """If this file belongs to a page saved with "Save page as" (``Page_files/...`` next to
    ``Page.html``), return that page. Those files look like junk (``*.js.download``) or
    duplicates, but deleting them breaks the saved page."""
    folder = webpage_folder(path)
    while folder is not None:
        stem = folder.name[: -len("_files")]
        for ext in _PAGE_EXTS:
            page = folder.parent / (stem + ext)
            if page.is_file():
                return page
        folder = webpage_folder(folder)  # nested _files folders
    return None


# --------------------------------------------------------------------------- #
# Programming files: never removable by Linis (hard block in safety.check_path)
# --------------------------------------------------------------------------- #
PROGRAMMING_EXT = CODE | {
    ".mjs", ".cjs", ".gradle", ".cmake", ".sln", ".csproj", ".vcxproj", ".fsproj", ".puml", ".proto",
    ".graphql", ".r", ".jl", ".scala", ".ex", ".exs", ".hs", ".pl", ".asm", ".s", ".cc", ".cxx", ".hh",
    ".vb", ".fs", ".m", ".mm", ".tf", ".ipynb", ".vsix", ".whl", ".jar", ".gem", ".nupkg", ".lock",
    ".cfg", ".ini", ".conf", ".xml", ".gitignore", ".editorconfig", ".dockerfile", ".ejs", ".pug", ".sass",
    ".less", ".wasm", ".sqlite", ".sqlite3", ".db3", ".bak", ".tsv",
}
PROGRAMMING_NAMES = {
    "dockerfile", "makefile", "cmakelists.txt", "package.json", "package-lock.json", "yarn.lock",
    "pnpm-lock.yaml", "requirements.txt", "pyproject.toml", "poetry.lock", "gemfile", "procfile",
    "tsconfig.json", "composer.json", "cargo.toml", "cargo.lock", "go.mod", "go.sum",
}
# Developer tools: their setup files / downloads (SDKs, IDEs, runtimes, databases, CLIs).
_DEV_TOOLS = (
    r"python|py|node|nodejs|npm|yarn|pnpm|bun|deno|git|github|gh|gitlab|jdk|openjdk|java|jre|kotlin|gradle|"
    r"maven|scala|dotnet|dotnet-sdk|netframework|vscode|visualstudio|vs_community|vs_enterprise|vs_buildtools|"
    r"pycharm|intellij|idea|webstorm|clion|goland|rider|rubymine|phpstorm|datagrip|androidstudio|android|"
    r"flutter|dart|xcode|eclipse|netbeans|sublime_text|sublimetext|notepad\+\+|npp|atom|cursor|zed|vim|neovim|"
    r"docker|podman|kubectl|minikube|helm|terraform|ansible|vagrant|virtualbox|vmware|wsl|ubuntu|postgresql|"
    r"postgres|mysql|mariadb|mongodb|mongosh|redis|sqlite|dbeaver|pgadmin|heidisql|tableplus|xampp|wamp|laragon|"
    r"mamp|msys2|mingw|cygwin|cmake|ninja|llvm|clang|gcc|rustup|rust|cargo|golang|go1|ruby|rubyinstaller|php|"
    r"perl|lua|julia|rstudio|r-\d|anaconda|miniconda|conda|jupyter|arduino|platformio|esptool|stm32cube|"
    r"keil|mplab|postman|insomnia|ngrok|fiddler|wireshark|filezilla|putty|winscp|openssh|ollama|lmstudio|"
    r"cuda|cudnn|nvidia[_-]?sdk|vulkan|unity|unityhub|unreal|godot|powershell|pwsh|windowsterminal|antigravity|"
    r"windsurf|t3-code|t3code|copilot|aider"
)
# Names run together ("VSCodeUserSetup", "GitHubDesktopSetup"): match these at the START of the name.
_DEV_PREFIX_RE = re.compile(
    r"^(vscode|visualstudio|vs_community|vs_buildtools|github|gitlab|pycharm|intellij|webstorm|clion|goland|"
    r"androidstudio|android-studio|postgresql|mongodb|dotnet|openjdk|nodejs|docker|sublimetext|notepadplusplus|"
    r"platformio|arduino|anaconda|miniconda|rustup|unityhub|postman|powershell|cmake)", re.I)
_DEV_TOOL_RE = re.compile(r"(?<![a-z0-9])(" + _DEV_TOOLS + r")(?![a-z])", re.I)
_SETUP_EXT = {".exe", ".msi", ".msix", ".msixbundle", ".appx", ".appxbundle", ".zip", ".7z", ".tar", ".gz",
              ".tgz", ".xz", ".dmg", ".pkg", ".deb", ".rpm", ".iso", ".vsix", ".whl", ".jar"}


def programming_reason(name: str, path: str | Path = "") -> str | None:
    """Why this file counts as a programming file (or None). Pure name check: nothing is opened."""
    lower = name.lower()
    ext = os.path.splitext(lower)[1]
    if path and webpage_folder(path) is not None:
        return None  # parts of a saved web page are not your code
    if lower in PROGRAMMING_NAMES or ext in PROGRAMMING_EXT:
        return "programming file (source code, config or project data)"
    if ext in _SETUP_EXT and (_DEV_PREFIX_RE.match(lower) or _DEV_TOOL_RE.search(lower.replace("_", "-") if "sublime" not in lower else lower)):
        return "developer tool or SDK (editor, runtime, compiler, database, CLI ...)"
    return None
