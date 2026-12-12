"""Write build/version_info.txt (the Windows version resource) from linis.__version__."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from linis import __version__  # noqa: E402

nums = [int(x) for x in __version__.split(".")[:3]] + [0]
t = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={tuple(nums)}, prodvers={tuple(nums)}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Lyle Daniel Esguerra'),
      StringStruct('FileDescription', 'Linis - safe, local laptop cleaner'),
      StringStruct('FileVersion', '{__version__}'),
      StringStruct('ProductName', 'Linis'),
      StringStruct('ProductVersion', '{__version__}'),
      StringStruct('LegalCopyright', 'Lyle Daniel Esguerra')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
out = ROOT / "build" / "version_info.txt"
out.parent.mkdir(exist_ok=True)
out.write_text(t, encoding="utf-8")
print(__version__)
