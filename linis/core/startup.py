"""Start with Windows: one value under ``HKCU\\...\\CurrentVersion\\Run`` that opens the tray.

Off by default (PRD S18). The registry value itself is the only record: if it's there,
Linis starts with Windows; if not, it doesn't. Only Linis's own value is ever touched.
Sandbox mode never writes the real registry.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from typing import Protocol

from linis import runtime

from . import audit
from .config import Context

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "Linis"


class Reg(Protocol):
    def get(self) -> str | None: ...
    def set(self, command: str) -> None: ...
    def delete(self) -> None: ...


class WinReg:
    """The real ``HKCU\\...\\Run`` value ``Linis``."""

    def get(self) -> str | None:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                v, _ = winreg.QueryValueEx(k, VALUE)
                return str(v)
        except OSError:
            return None

    def set(self, command: str) -> None:
        import winreg

        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, VALUE, 0, winreg.REG_SZ, command)

    def delete(self) -> None:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, VALUE)
        except FileNotFoundError:
            pass


class MemReg:
    """In-memory stand-in (tests and sandbox)."""

    def __init__(self, value: str | None = None):
        self.value = value

    def get(self) -> str | None:
        return self.value

    def set(self, command: str) -> None:
        self.value = command

    def delete(self) -> None:
        self.value = None


_sandbox_reg: dict[str, MemReg] = {}


def _reg(ctx: Context, reg: Reg | None) -> Reg:
    if reg is not None:
        return reg
    if ctx.sandbox:
        return _sandbox_reg.setdefault(str(ctx.home), MemReg())
    return WinReg()


def command() -> str:
    """The Run value: the tray program, quoted, with ``--tray``."""
    return subprocess.list2cmdline(runtime.self_argv("--tray"))


@dataclass
class Status:
    enabled: bool
    command: str | None          # what's in the registry now
    current: bool                # it points at this copy of Linis
    can_enable: bool             # False when running from source with no pythonw
    note: str = ""


def status(ctx: Context, *, reg: Reg | None = None) -> Status:
    v = _reg(ctx, reg).get()
    want = command()
    note = "" if runtime.frozen() else "Running from the project folder: the entry will start this copy of Linis."
    return Status(enabled=v is not None, command=v, current=(v == want), can_enable=True, note=note)


def enable(ctx: Context, *, reg: Reg | None = None) -> Status:
    cmd = command()
    _reg(ctx, reg).set(cmd)
    audit.log(ctx, "startup_on", command=cmd, sandbox=bool(ctx.sandbox))
    return status(ctx, reg=reg)


def disable(ctx: Context, *, reg: Reg | None = None) -> Status:
    _reg(ctx, reg).delete()
    audit.log(ctx, "startup_off", sandbox=bool(ctx.sandbox))
    return status(ctx, reg=reg)


def set_enabled(ctx: Context, on: bool, *, reg: Reg | None = None) -> Status:
    return enable(ctx, reg=reg) if on else disable(ctx, reg=reg)
