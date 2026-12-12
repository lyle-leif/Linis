"""The ``linis`` command's front door: ``--version`` answers without loading the whole program."""

from __future__ import annotations

import sys


def run() -> None:
    if sys.argv[1:] == ["--version"]:
        from linis import __version__

        print(f"Linis {__version__}")
        return
    from linis.cli.main import run as main

    main()


if __name__ == "__main__":
    run()
