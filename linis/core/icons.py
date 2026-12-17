"""The real icons of apps and folders, for the window.

Windows already knows them: an app's uninstall entry names its icon
(``DisplayIcon``), and every folder has its shell icon (Downloads shows the
arrow). Linis asks Windows for that picture on this laptop and keeps a small
PNG copy in ``~/.linis/icons``. Nothing is downloaded or uploaded, nothing is
bundled, and the source file is only read.

Everything here is best effort: any failure returns ``None`` and the window
shows its own glyph instead. In sandbox mode only paths inside the sandbox are
ever handed to Windows.
"""

from __future__ import annotations

import hashlib
import os
import re
import struct
import threading
import zlib
from pathlib import Path

from .config import Context

APP_SIZE = 48          # app icons, px
DIR_NAME = "icons"
_failed: set[str] = set()          # sources that gave no icon in this process: don't ask again
_lock = threading.Lock()


def icons_dir(ctx: Context) -> Path:
    return ctx.data_dir / DIR_NAME


# --------------------------------------------------------------------------- #
# Where an app's icon is
# --------------------------------------------------------------------------- #
def parse_display_icon(value: str) -> tuple[str, int] | None:
    """``"C:\\x\\app.exe",0`` or ``%ProgramFiles%\\x.ico`` -> (path, index). None if unusable."""
    v = str(value or "").strip()
    if not v:
        return None
    index = 0
    m = re.match(r'^(.*?),\s*(-?\d+)\s*$', v)
    if m and not v.endswith('"'):
        v, index = m.group(1), int(m.group(2))
    v = os.path.expandvars(v.strip().strip('"').strip())
    if not v or not os.path.isabs(v):
        return None
    return v, index


def _best_exe(folder: str, name: str) -> str | None:
    """The app's main program in its install folder: a name match first, else the biggest .exe."""
    try:
        exes = [e for e in os.scandir(folder) if e.is_file() and e.name.lower().endswith(".exe")]
    except OSError:
        return None
    exes = [e for e in exes if not re.search(r"unins|setup|update|crash|helper|report", e.name, re.I)]
    if not exes:
        return None
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if len(w) > 2]
    named = [e for e in exes if any(w in e.name.lower() for w in words)]
    pick = named or exes
    try:
        return max(pick, key=lambda e: e.stat().st_size).path
    except OSError:
        return None


def display_icon_from_registry(reg_key: str) -> str:
    """The DisplayIcon value of an uninstall entry (``HKLM\\...\\Uninstall\\X``), read only. "" if none.

    Used for apps lists saved before Linis kept the icon."""
    if os.name != "nt" or not reg_key:
        return ""
    import winreg
    hive_name, _, sub = str(reg_key).partition("\\")
    hive = {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKEY_LOCAL_MACHINE": winreg.HKEY_LOCAL_MACHINE,
            "HKCU": winreg.HKEY_CURRENT_USER, "HKEY_CURRENT_USER": winreg.HKEY_CURRENT_USER}.get(hive_name.upper())
    if hive is None or not sub:
        return ""
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(hive, sub, 0, winreg.KEY_READ | view) as k:
                return str(winreg.QueryValueEx(k, "DisplayIcon")[0] or "").strip()
        except OSError:
            continue
    return ""


def app_source(display_icon: str, install_location: str, name: str) -> tuple[str, int] | None:
    src = parse_display_icon(display_icon)
    if src and os.path.isfile(src[0]):
        return src
    if install_location and os.path.isdir(install_location):
        exe = _best_exe(install_location, name)
        if exe:
            return exe, 0
    return None


# --------------------------------------------------------------------------- #
# Cache
# --------------------------------------------------------------------------- #
def _allowed(ctx: Context, path: str) -> bool:
    if not ctx.sandbox:
        return True
    home = os.path.normcase(os.path.abspath(str(ctx.home))).rstrip("\\/") + os.sep
    return os.path.normcase(os.path.abspath(path)).startswith(home)


def _key(kind: str, path: str, index: int) -> str | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    raw = f"{kind}|{os.path.normcase(os.path.abspath(path))}|{index}|{st.st_mtime_ns}|{st.st_size}"
    return hashlib.sha1(raw.encode("utf-8", "surrogatepass")).hexdigest()


def _cached(ctx: Context, kind: str, path: str, index: int, make) -> str | None:
    if os.name != "nt" or not path or not _allowed(ctx, path):
        return None
    key = _key(kind, path, index)
    if key is None or key in _failed:
        return None
    out = icons_dir(ctx) / f"{key}.png"
    if out.is_file():
        return str(out)
    try:
        png = make(path, index)
    except Exception:  # noqa: BLE001 - any Windows hiccup: no icon
        png = None
    if not png or not png.startswith(b"\x89PNG\r\n\x1a\n"):
        with _lock:
            _failed.add(key)
        return None
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(f".{threading.get_ident()}.tmp")
        tmp.write_bytes(png)
        os.replace(tmp, out)
    except OSError:
        return None
    return str(out)


def app_icon(ctx: Context, path: str, index: int = 0) -> str | None:
    """PNG path of the icon inside an .exe/.dll/.ico, or None."""
    return _cached(ctx, "app", path, index, _extract_file_icon)


def folder_icon(ctx: Context, path: str) -> str | None:
    """PNG path of a folder's (or file's) shell icon, as Explorer shows it, or None."""
    return _cached(ctx, "shell", path, 0, lambda p, _i: _extract_shell_icon(p))


# --------------------------------------------------------------------------- #
# PNG writer (no Pillow needed)
# --------------------------------------------------------------------------- #
def png_bytes(width: int, height: int, rgba: bytes) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    rows = b"".join(b"\x00" + rgba[y * width * 4:(y + 1) * width * 4] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


# --------------------------------------------------------------------------- #
# Windows: HICON -> RGBA
# --------------------------------------------------------------------------- #
_win = None


def _api():
    global _win
    if _win is not None:
        return _win
    import ctypes
    from ctypes import wintypes as w

    class ICONINFO(ctypes.Structure):
        _fields_ = [("fIcon", w.BOOL), ("xHotspot", w.DWORD), ("yHotspot", w.DWORD),
                    ("hbmMask", w.HBITMAP), ("hbmColor", w.HBITMAP)]

    class BITMAP(ctypes.Structure):
        _fields_ = [("bmType", w.LONG), ("bmWidth", w.LONG), ("bmHeight", w.LONG), ("bmWidthBytes", w.LONG),
                    ("bmPlanes", w.WORD), ("bmBitsPixel", w.WORD), ("bmBits", w.LPVOID)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG), ("biPlanes", w.WORD),
                    ("biBitCount", w.WORD), ("biCompression", w.DWORD), ("biSizeImage", w.DWORD),
                    ("biXPelsPerMeter", w.LONG), ("biYPelsPerMeter", w.LONG), ("biClrUsed", w.DWORD),
                    ("biClrImportant", w.DWORD)]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", w.DWORD * 3)]

    class SHFILEINFOW(ctypes.Structure):
        _fields_ = [("hIcon", w.HICON), ("iIcon", ctypes.c_int), ("dwAttributes", w.DWORD),
                    ("szDisplayName", w.WCHAR * 260), ("szTypeName", w.WCHAR * 80)]

    user32, gdi32, shell32, ole32 = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.shell32, ctypes.windll.ole32
    user32.PrivateExtractIconsW.argtypes = [w.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                            ctypes.POINTER(w.HICON), ctypes.POINTER(w.UINT), w.UINT, w.UINT]
    user32.PrivateExtractIconsW.restype = w.UINT
    user32.DestroyIcon.argtypes = [w.HICON]
    user32.GetIconInfo.argtypes = [w.HICON, ctypes.POINTER(ICONINFO)]
    user32.GetDC.argtypes = [w.HWND]
    user32.GetDC.restype = w.HDC
    user32.ReleaseDC.argtypes = [w.HWND, w.HDC]
    gdi32.GetObjectW.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID]
    gdi32.GetDIBits.argtypes = [w.HDC, w.HBITMAP, w.UINT, w.UINT, w.LPVOID, ctypes.POINTER(BITMAPINFO), w.UINT]
    gdi32.DeleteObject.argtypes = [w.HGDIOBJ]
    shell32.SHDefExtractIconW.argtypes = [w.LPCWSTR, ctypes.c_int, w.UINT, ctypes.POINTER(w.HICON),
                                          ctypes.POINTER(w.HICON), w.UINT]
    shell32.SHDefExtractIconW.restype = ctypes.c_long
    shell32.SHGetFileInfoW.argtypes = [w.LPCWSTR, w.DWORD, ctypes.POINTER(SHFILEINFOW), w.UINT, w.UINT]
    shell32.SHGetFileInfoW.restype = ctypes.c_size_t
    ole32.CoInitializeEx.argtypes = [w.LPVOID, w.DWORD]
    _win = dict(ct=ctypes, w=w, ICONINFO=ICONINFO, BITMAP=BITMAP, BITMAPINFO=BITMAPINFO, SHFILEINFOW=SHFILEINFOW,
                user32=user32, gdi32=gdi32, shell32=shell32, ole32=ole32)
    return _win


def _bits(a, hdc, hbm, width: int, height: int) -> bytes | None:
    ct = a["ct"]
    bmi = a["BITMAPINFO"]()
    bmi.bmiHeader.biSize = ct.sizeof(bmi.bmiHeader)
    bmi.bmiHeader.biWidth, bmi.bmiHeader.biHeight = width, -height    # top-down rows
    bmi.bmiHeader.biPlanes, bmi.bmiHeader.biBitCount = 1, 32
    buf = ct.create_string_buffer(width * height * 4)
    if a["gdi32"].GetDIBits(hdc, hbm, 0, height, buf, ct.byref(bmi), 0) != height:
        return None
    return buf.raw


def _hicon_png(hicon) -> bytes | None:
    a = _api()
    ct = a["ct"]
    info = a["ICONINFO"]()
    if not a["user32"].GetIconInfo(hicon, ct.byref(info)):
        return None
    try:
        if not info.hbmColor:
            return None                      # a black-and-white cursor-style icon: not worth showing
        bm = a["BITMAP"]()
        if not a["gdi32"].GetObjectW(info.hbmColor, ct.sizeof(bm), ct.byref(bm)):
            return None
        width, height = bm.bmWidth, abs(bm.bmHeight)
        if not (0 < width <= 256 and 0 < height <= 256):
            return None
        hdc = a["user32"].GetDC(None)
        try:
            color = _bits(a, hdc, info.hbmColor, width, height)
            mask = _bits(a, hdc, info.hbmMask, width, height) if info.hbmMask else None
        finally:
            a["user32"].ReleaseDC(None, hdc)
        if color is None:
            return None
        px = bytearray(color)
        has_alpha = any(px[i] for i in range(3, len(px), 4))
        for i in range(0, len(px), 4):
            b, g, r, al = px[i], px[i + 1], px[i + 2], px[i + 3]
            if not has_alpha:                # old icons: transparency is in the mask (white = see-through)
                al = 0 if (mask and mask[i]) else 255
            px[i], px[i + 1], px[i + 2], px[i + 3] = r, g, b, al
        if not any(px[i] for i in range(3, len(px), 4)):
            return None                      # fully transparent: nothing to show
        return png_bytes(width, height, bytes(px))
    finally:
        if info.hbmColor:
            a["gdi32"].DeleteObject(info.hbmColor)
        if info.hbmMask:
            a["gdi32"].DeleteObject(info.hbmMask)


def _extract_file_icon(path: str, index: int) -> bytes | None:
    a = _api()
    ct, w = a["ct"], a["w"]
    h = w.HICON()
    got = a["user32"].PrivateExtractIconsW(path, index, APP_SIZE, APP_SIZE, ct.byref(h), None, 1, 0)
    if not got or got == 0xFFFFFFFF or not h:
        large, small = w.HICON(), w.HICON()
        if a["shell32"].SHDefExtractIconW(path, index, 0, ct.byref(large), ct.byref(small),
                                          (16 << 16) | APP_SIZE) != 0 or not large:
            return None
        if small:
            a["user32"].DestroyIcon(small)
        h = large
    try:
        return _hicon_png(h)
    finally:
        a["user32"].DestroyIcon(h)


def _extract_shell_icon(path: str) -> bytes | None:
    a = _api()
    ct = a["ct"]
    a["ole32"].CoInitializeEx(None, 2)       # the shell wants COM on this thread; harmless if already on
    info = a["SHFILEINFOW"]()
    SHGFI_ICON, SHGFI_LARGEICON = 0x100, 0x0
    if not a["shell32"].SHGetFileInfoW(path, 0, ct.byref(info), ct.sizeof(info), SHGFI_ICON | SHGFI_LARGEICON):
        return None
    if not info.hIcon:
        return None
    try:
        return _hicon_png(info.hIcon)
    finally:
        a["user32"].DestroyIcon(info.hIcon)
