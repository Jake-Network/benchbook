"""Render docs/assets/social-preview.png, the GitHub social preview (1280x640). No numbers on it: the image is
uploaded once by hand (Settings > General > Social preview) and outlives the measurements.

    uv run --no-project --with pillow python scripts/social_preview.py
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parents[1] / "docs" / "assets" / "social-preview.png"
URL = "github.com/Jake-Network/benchbook"
FONTS = "/usr/share/fonts/truetype/dejavu/"  # Debian's fonts-dejavu-core
W, H = 1280, 640
BG, FG, DIM, TEAL, RED = (30, 30, 46), (205, 214, 244), (147, 153, 178), (148, 226, 213), (243, 139, 168)


def main() -> None:
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    sans_b = ImageFont.truetype(FONTS + "DejaVuSans-Bold.ttf", 64)
    sans = ImageFont.truetype(FONTS + "DejaVuSans.ttf", 28)
    mono = ImageFont.truetype(FONTS + "DejaVuSansMono.ttf", 24)
    mono_b = ImageFont.truetype(FONTS + "DejaVuSansMono-Bold.ttf", 34)
    x = 80
    d.text((x, 64), "benchbook", font=mono_b, fill=TEAL)
    d.text((W - x - d.textlength(URL, font=mono), 70), URL, font=mono, fill=DIM)
    y = 140
    d.text((x, y), "Don't take a coding agent's", font=sans_b, fill=FG)
    y += 82
    d.text((x, y), "DONE", font=sans_b, fill=RED)
    d.text((x + d.textlength("DONE ", font=sans_b), y), "on its word.", font=sans_b, fill=FG)
    y += 100
    d.text((x, y), "Re-runs your tests on the commit a coding subagent", font=sans, fill=DIM)
    d.text((x, y + 40), "reports as done, and tells your lead agent the verdict.", font=sans, fill=DIM)
    bx, by = x, y + 110
    d.rounded_rectangle([bx, by, W - x, by + 132], radius=14, fill=(24, 24, 37), outline=(69, 71, 90), width=2)
    rows = [[("subagent> ", DIM), ("DONE 6c2fe28", FG)],
            [("benchbook> re-run unit: ", DIM), ("fail  ", RED), ("tests/test_calc.py::test_mul_zero", FG)],
            [("pieces    0 verified, ", DIM), ("1 rerun mismatch", RED)]]
    for i, row in enumerate(rows):
        cx = bx + 24
        for text, colour in row:
            d.text((cx, by + 20 + 36 * i), text, font=mono, fill=colour)
            cx += d.textlength(text, font=mono)
    im.save(OUT, optimize=True)
    print(OUT, im.size)


if __name__ == "__main__":
    main()
