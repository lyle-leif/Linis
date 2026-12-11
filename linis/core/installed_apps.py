"""Which apps are installed? (Read-only registry access.) And: is this installer one of them?

Windows lists installed programs under the ``Uninstall`` registry keys. We
only read ``DisplayName``. In sandbox mode a fake list from the sandbox is
used instead, so tests are deterministic.
"""

from __future__ import annotations

import json
import os
import re
import winreg
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from .config import Context

_UNINSTALL = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"

# Words that say nothing about WHICH app an installer is for.
NOISE = {
    "setup", "install", "installer", "installation", "x64", "x86", "amd64", "arm64", "win64", "win32",
    "win", "windows", "64bit", "32bit", "bit", "user", "system", "full", "latest", "release", "stable",
    "offline", "online", "web", "exe", "msi", "the", "and", "for", "app", "portable", "lts", "browser", "build",
    "beta", "final", "en", "us", "update", "client", "x", "v",
}
# Filename spelling -> words found in the installed app's name.
ALIASES = {
    "vscode": "visual studio code",
    "vscodeuser": "visual studio code",
    "code": "visual studio code",
    "node": "node js",
    "nodejs": "node js",
    "chrome": "chrome",
    "googlechrome": "chrome",
    "msedge": "edge",
    "obs": "obs studio",
    "vlc": "vlc",
    "7z": "7 zip",
    "npp": "notepad",
    "jdk": "java",
}
# Publisher names that come before the product name in the installed list.
PUBLISHERS = {"microsoft", "google", "mozilla", "oracle", "adobe", "jetbrains"}
_BITNESS = {"32", "64", "86"}


@dataclass(frozen=True)
class AppMatch:
    app: str
    via: str  # filename | origin


def _words(text: str) -> list[str]:
    """Split a file name into words, also at case changes: DiscordSetup -> discord setup."""
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    text = re.sub(r"([A-Z])([A-Z][a-z])", r"\1 \2", text)  # OperaGXSetup -> Opera GX Setup
    return [w for w in re.split(r"[^a-z0-9]+", text.lower()) if w]


def app_words(app: str) -> list[str]:
    """Words of an installed app's name (no case-change split: 'GitHub CLI' -> github, cli)."""
    words = [w for w in re.split(r"[^a-z0-9]+", app.lower()) if w]
    while words and words[0] in PUBLISHERS:
        words = words[1:]
    return words


def major_version(words: list[str]) -> int | None:
    """First plausible version number (skips 32/64/86 and date-like numbers)."""
    for w in words:
        m = re.fullmatch(r"v?(\d{1,4})", w)
        if m and m.group(1) not in _BITNESS:
            return int(m.group(1))
    return None


def _is_name_word(w: str) -> bool:
    return (w not in NOISE and w[0].isalpha() and not re.search(r"\d{3,}", w)
            and not re.fullmatch(r"v\d+", w))


def key_phrase(filename: str) -> str | None:
    """The part of an installer's name that says which app it is (all leading name words)."""
    stem = os.path.splitext(filename)[0]
    raw = re.sub(r"[^a-z0-9]", "", stem.lower())
    # Long aliases may match as a prefix (VSCodeUserSetup...). Short ones only as a
    # whole word — otherwise "obs" would match "obsidian".
    for alias, phrase in ALIASES.items():
        if len(alias) >= 5 and raw.startswith(alias):
            return phrase
    words = _words(stem)
    while words and words[0] in NOISE:
        words = words[1:]
    name: list[str] = []
    for w in words:
        if not _is_name_word(w):
            break
        name.append(w)
    if not name:
        return None
    if len(name) == 1 and name[0] in ALIASES:
        return ALIASES[name[0]]
    phrase = " ".join(name)
    return phrase if len(phrase.replace(" ", "")) >= 3 else None


def _name_match(phrase: str, app: str) -> int | None:
    """If the app's name starts with the phrase (on word boundaries), return how many
    extra meaningful words the app name has (lower = closer match). Else None."""
    target = phrase.replace(" ", "")
    words = app_words(app)
    joined = ""
    for k, w in enumerate(words, 1):
        joined += w
        if joined == target:
            rest = words[k:]
            return sum(1 for r in rest if r not in NOISE and not r.isdigit() and r not in ("bit", "tm"))
        if len(joined) >= len(target):
            return None
    return None


def list_installed(ctx: Context) -> list[str]:
    if ctx.sandbox:
        f = ctx.home / ".sandbox_installed_apps.json"
        if f.is_file():
            return [a["name"] for a in json.loads(f.read_text())]
        return []
    names: set[str] = set()
    targets = [
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
        (winreg.HKEY_CURRENT_USER, 0),
    ]
    for hive, view in targets:
        try:
            with winreg.OpenKey(hive, _UNINSTALL, 0, winreg.KEY_READ | view) as root:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, i)) as k:
                            name = winreg.QueryValueEx(k, "DisplayName")[0]
                            if name:
                                names.add(str(name))
                    except OSError:
                        continue
        except OSError:
            continue
    return sorted(names)


def download_origin(path: str | Path) -> str | None:
    """Host the file was downloaded from (Windows' ``Zone.Identifier`` stream)."""
    try:
        with open(f"{path}:Zone.Identifier", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    for key in ("HostUrl", "ReferrerUrl"):
        m = re.search(rf"^{key}=(.+)$", text, re.M)
        if m:
            host = urlparse(m.group(1).strip()).hostname
            if host and host not in ("about", "localhost"):
                return host.lower()
    return None


def match_installer(filename: str, apps: list[str], origin: str | None = None) -> AppMatch | None:
    phrase = key_phrase(filename)
    if phrase:
        file_ver = major_version(_words(os.path.splitext(filename)[0]))
        best: tuple[int, int, str] | None = None
        for app in apps:
            extra = _name_match(phrase, app)
            if extra is None:
                continue
            app_ver = major_version(app_words(app))
            if file_ver is not None and app_ver is not None and file_ver != app_ver:
                continue  # jdk-26 is not "JDK 25"
            cand = (extra, len(app), app)
            if best is None or cand < best:
                best = cand
        if best:
            return AppMatch(best[2], "filename")
    if origin:
        host_words = set(re.split(r"[.\-]", origin))
        for app in apps:
            for w in app_words(app):
                if len(w) >= 5 and w not in NOISE and any(h.startswith(w) for h in host_words):
                    return AppMatch(app, "origin")
    return None
