"""Draw Linis's icon (an original mark: a walis tingting broom on a white tile) -> linis/gui/assets/linis.ico.

The same broom as the in-app logo (index.html's .brand-mark svg), in black on white.

    python packaging/make_icon.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "linis" / "gui" / "assets" / "linis.ico"
TILE = (242, 242, 242, 255)      # the logo tile in the black and white theme
INK = (0, 0, 0, 255)
S = 1024                          # drawn large, then scaled down smoothly
PAD = 32
MARK = (S - 2 * PAD) * 21 / 36    # the svg is 21px on a 36px tile
K = MARK / 24                     # svg units -> pixels
O = (S - MARK) / 2


def _pt(x: float, y: float, rot: float = 0) -> tuple[float, float]:
    """An svg point (24x24 box), turned rot degrees about its centre, in pixels."""
    if rot:
        a = math.radians(rot)
        dx, dy = x - 12, y - 12
        x, y = 12 + dx * math.cos(a) - dy * math.sin(a), 12 + dx * math.sin(a) + dy * math.cos(a)
    return O + x * K, O + y * K


def _line(d: ImageDraw.ImageDraw, p: tuple, q: tuple, w: float, rot: float = 0) -> None:
    """A stroke with round caps, like stroke-linecap="round"."""
    a, b, r = _pt(*p, rot), _pt(*q, rot), w * K / 2
    d.line((a, b), fill=INK, width=round(w * K))
    for x, y in (a, b):
        d.ellipse((x - r, y - r, x + r, y + r), fill=INK)


def draw() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((PAD, PAD, S - PAD, S - PAD), radius=320, fill=TILE,
                        outline=(205, 205, 205, 255), width=10)
    rot = 18
    for p, q in [((12, .8), (12, 4.8)), ((10.2, 1.6), (11, 4.8)), ((13.8, 1.6), (13, 4.8))]:
        _line(d, p, q, 2, rot)                                 # the tied top
    corners = [(9.4, 4.6), (14.6, 4.6), (14.6, 8.4), (9.4, 8.4)]
    d.polygon([_pt(x, y, rot) for x, y in corners], fill=INK)  # the binding
    for p, q in [((10.3, 9), (4.2, 21.6)), ((11.1, 9), (7.9, 22.6)), ((12, 9), (12, 23)),
                 ((12.9, 9), (16.1, 22.6)), ((13.7, 9), (19.8, 21.6))]:
        _line(d, p, q, 1.9, rot)                               # the fanned sticks
    for cx, cy, r, w in [(4.6, 4.5, 2.1, 2), (21, 10.6, 1.4, 1.7)]:
        _line(d, (cx, cy - r), (cx, cy + r), w)                # sparkles
        _line(d, (cx - r, cy), (cx + r, cy), w)
    return img


def main() -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    big = draw()
    sizes = [(16, 16), (20, 20), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    big.resize((256, 256), Image.LANCZOS).save(OUT, sizes=sizes)
    big.resize((256, 256), Image.LANCZOS).save(OUT.with_suffix(".png"))
    print(OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
