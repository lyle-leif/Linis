"""Create a fake home folder for trying Linis safely.

Usage:
    python scripts/make_sandbox.py [DIR]

DIR defaults to %USERPROFILE%\\LinisSandbox. It must be OUTSIDE any git repo
(including this one), otherwise Linis would correctly protect every file in it.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from linis.devtools.sandbox import build_sandbox  # noqa: E402


def main() -> None:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / "LinisSandbox"
    home = build_sandbox(target)
    print(f"Sandbox created at: {home}")
    print(f'Try:  linis --sandbox "{home}" info')


if __name__ == "__main__":
    main()
