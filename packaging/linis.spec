# PyInstaller spec: one folder, two programs sharing one _internal\ folder.
#   Linis.exe  - the desktop app (no console). Also: --tray, --force-helper <job>.
#   linis.exe  - the terminal command (same as `linis` from the project).
# Build with packaging\build.ps1.
# Windows file names are case-insensitive, so the CLI is named linis-cli.exe on disk
# and the installer puts a `bin\linis.cmd` shim on PATH (a folder without Linis.exe in it).

import os
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
ICON = os.path.join(ROOT, "linis", "gui", "assets", "linis.ico")
VERSION_FILE = os.path.join(ROOT, "build", "version_info.txt")

datas = [
    (os.path.join(ROOT, "linis", "gui", "web"), os.path.join("linis", "gui", "web")),
    (os.path.join(ROOT, "linis", "gui", "assets"), os.path.join("linis", "gui", "assets")),
    (os.path.join(ROOT, "linis", "gui", "API.md"), os.path.join("linis", "gui")),
]
datas += collect_data_files("webview")

hidden = (
    collect_submodules("linis")
    + collect_submodules("winrt")
    + collect_submodules("webview.platforms")
    + ["pystray._win32", "clr_loader", "pythonnet", "send2trash", "pypdf", "docx", "PIL.Image",
       "questionary", "rich", "typer"]
)

a = Analysis(
    [os.path.join(SPECPATH, "entry_app.py"), os.path.join(SPECPATH, "entry_cli.py")],
    pathex=[ROOT],
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "pytest", "matplotlib", "numpy.tests"],
    noarchive=False,
)
pyz = PYZ(a.pure)

# a.scripts = PyInstaller's own startup scripts + our two entry scripts; each exe gets the startup
# scripts plus only its own entry.
boot = [s for s in a.scripts if s[0] not in ("entry_app", "entry_cli")]
only = lambda name: boot + [s for s in a.scripts if s[0] == name]
app_exe = EXE(
    pyz, only("entry_app"), [],
    exclude_binaries=True, name="Linis", icon=ICON, console=False,
    version=VERSION_FILE, upx=False,
)
cli_exe = EXE(
    pyz, only("entry_cli"), [],
    exclude_binaries=True, name="linis-cli", icon=ICON, console=True,
    version=VERSION_FILE, upx=False,
)
coll = COLLECT(app_exe, cli_exe, a.binaries, a.datas, name="Linis", upx=False)
