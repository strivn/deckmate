# /// script
# requires-python = ">=3.12"
# dependencies = ["pillow>=13", "numpy", "scipy"]
# [tool.uv]
# exclude-newer = "2026-12-10T00:00:00Z"
# ///
"""Worked example: Bolt's four loops from two masters, every frame drawn in code.

    uv run --locked recipe.py --workspace ~/deckmate-characters/Bolt --name Bolt

Reads ``<workspace>/masters/working.png`` and ``idle.png``; bakes ``<name>-working``,
``<name>-idle``, ``<name>-question`` and ``<name>-permission`` into the characters folder and
writes GIF previews to ``<workspace>/previews``. Copy it next to your brief and change the motion.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import bake
import sprite_ops
from PIL import Image, ImageDraw

PX = sprite_ops.PX
ASK_FRAMES = 42
SMALL = 170
BIG = 0.5


def blinking(figure: Image.Image) -> Image.Image:
    try:
        return sprite_ops.blink(figure)
    except ValueError:
        return figure


def working(master: Image.Image) -> list[Image.Image]:
    closed = blinking(master)
    return [sprite_ops.shift(closed if i == 7 else master, PX * (i // 3 % 2)) for i in range(12)]


def letter(glyph: str) -> Image.Image:
    cells = {
        (x, y)
        for y, row in enumerate(sprite_ops.GLYPHS[glyph])
        for x, cell in enumerate(row)
        if cell == "#"
    }
    image = Image.new("RGBA", (7 * PX, 9 * PX))
    sprite_ops.outlined(ImageDraw.Draw(image), cells, PX, PX, (225, 235, 255, 255))
    return image


def idle(master: Image.Image) -> list[Image.Image]:
    _, y0, x1, _ = master.getbbox() or (0, 0, sprite_ops.CANVAS, sprite_ops.CANVAS)
    start = (min(x1, sprite_ops.CANVAS - 80), max(y0 + 60, 80))
    path = (start, (start[0] + 40, max(start[1] - 220, 60)))
    z = letter("z")
    out = []
    for i in range(28):
        frame = sprite_ops.shift(master, PX * (i // 7 % 2))
        frame.alpha_composite(sprite_ops.drift(z, 70, path, i / 28))
        out.append(frame)
    return out


def asking(master: Image.Image, glyph: str, ink: tuple[int, int, int, int]) -> list[Image.Image]:
    symbol = sprite_ops.bubble(glyph, ink=ink)
    _, y0, x1, _ = master.getbbox() or (0, 0, sprite_ops.CANVAS, sprite_ops.CANVAS)
    small_h = symbol.height * SMALL / symbol.width
    small = (min(x1, sprite_ops.CANVAS - SMALL / 2), max(y0, small_h / 2))
    big = (sprite_ops.CANVAS / 2, sprite_ops.CANVAS / 2)
    closed = blinking(master)
    out = []
    for i, mix in enumerate(sprite_ops.pop_mix(ASK_FRAMES)):
        frame = Image.new("RGBA", master.size)
        frame.alpha_composite(closed if i == 4 else master)
        travel = min(1.0, mix)
        centre = (small[0] + (big[0] - small[0]) * travel, small[1] + (big[1] - small[1]) * travel)
        if mix == 0:
            centre = (centre[0], centre[1] - PX * (i // 4 % 2))
        width = SMALL + (BIG * sprite_ops.CANVAS - SMALL) * mix
        frame.alpha_composite(sprite_ops.place(symbol, width, centre))
        out.append(frame)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--characters-dir", type=Path, default=bake.DEFAULT_CHARACTERS_DIR)
    parser.add_argument("--box", type=int, default=800, help="figure size on the 1024 canvas")
    args = parser.parse_args(argv)
    masters = args.workspace / "masters"
    work = sprite_ops.fit(Image.open(masters / "working.png", formats=["PNG"]), args.box)
    rest = sprite_ops.fit(Image.open(masters / "idle.png", formats=["PNG"]), args.box)
    loops = {
        "working": working(work),
        "idle": idle(rest),
        "question": asking(work, "?", (200, 30, 30, 255)),
        "permission": asking(work, "!", (210, 140, 20, 255)),
    }
    for loop, frames in loops.items():
        stem = f"{args.name}-{loop}"
        bake.export_pose(frames, args.name, stem, args.characters_dir, args.workspace / "previews")
        print(f"baked {stem}: {len(frames)} frames")
    return 0


if __name__ == "__main__":
    sys.exit(main())
