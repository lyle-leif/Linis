"""Draw Linis's icon (an original mark: a green sparkle on black) -> linis/gui/assets/linis.ico.

    python packaging/make_icon.py
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "linis" / "gui" / "assets" / "linis.ico"
GREEN = (61, 220, 132, 255)      # --accent in app.css
S = 1024                          # drawn large, then scaled down smoothly


def sparkle(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float, w: float, fill) -> None:  # w = exponent p
    """A four-point star: long thin points, curved-in sides."""
    pts = []
    import math
    for i in range(256):
        a = i / 256 * 2 * math.pi
        c, s = math.cos(a), math.sin(a)
        # superellipse |x|^p + |y|^p = 1 with p < 1: curved-in sides, sharp points
        rr = r * (abs(c) ** w + abs(s) ** w) ** (-1 / w)
        pts.append((cx + rr * c, cy + rr * s))
    d.polygon(pts, fill=fill)


def draw() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((32, 32, S - 32, S - 32), radius=220, fill=(10, 10, 10, 255),
                        outline=(40, 40, 40, 255), width=12)
    sparkle(d, S * 0.46, S * 0.54, S * 0.36, 0.55, GREEN)
    sparkle(d, S * 0.74, S * 0.27, S * 0.14, 0.6, GREEN)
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
