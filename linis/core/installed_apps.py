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
    "offline", "online", "web", "exe", "msi", "the", "and", "for", "app", "desktop", "portable", "lts",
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


@dataclass(frozen=True)
class AppMatch:
    app: str
    via: str  # filename | origin


def _words(text: str) -> list[str]:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)  # DiscordSetup -> Discord Setup
    return [w for w in re.split(r"[^a-z0-9]+", text.lower()) if w]


def app_words(app: str) -> set[str]:
    return set(_words(app))


def key_phrase(filename: str) -> str | None:
    """The part of an installer's name that says which app it is."""
    stem = os.path.splitext(filename)[0]
    raw = re.sub(r"[^a-z0-9]", "", stem.lower())
    # Long aliases may match as a prefix (VSCodeUserSetup...). Short ones only as a
    # whole first word — otherwise "obs" would match "obsidian".
    for alias, phrase in ALIASES.items():
        if len(alias) >= 5 and raw.startswith(alias):
            return phrase
    words = [w for w in _words(stem) if w not in NOISE and not w.isdigit() and not re.fullmatch(r"v?\d+[a-z]?", w)]
    if not words:
        return None
    first = words[0]
    if first in ALIASES:
        return ALIASES[first]
    return first if len(first) >= 3 else None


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
        target = phrase.split()
        for app in apps:
            words = app_words(app)
            if all(w in words for w in target):
                return AppMatch(app, "filename")
    if origin:
        host_words = set(re.split(r"[.\-]", origin))
        for app in apps:
            for w in _words(app):
                if len(w) >= 5 and w not in NOISE and any(h.startswith(w) for h in host_words):
                    return AppMatch(app, "origin")
    return None
