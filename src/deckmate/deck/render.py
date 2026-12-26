from __future__ import annotations

import math
from functools import lru_cache
from typing import TYPE_CHECKING

from PIL import Image, ImageDraw, ImageEnhance, ImageFont
from StreamDeck.ImageHelpers import PILHelper

from deckmate.deck.style import current_style

if TYPE_CHECKING:
    from pathlib import Path

    from StreamDeck.Devices.StreamDeck import StreamDeck

TILE_BG: tuple[int, int, int] = (0, 0, 0)
TILE_FG: tuple[int, int, int] = (200, 200, 200)

RING_WIDTH = 2
RING_RADIUS = 16
RING_SCALE = 0.95

_FONT_PATH = "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"
_FONT_SIZE = 10


def _load_font(path: str) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        return ImageFont.truetype(path, _FONT_SIZE)
    except OSError:
        return ImageFont.load_default()


_FONT = _load_font(_FONT_PATH)

_MEASURE_DRAW = ImageDraw.Draw(Image.new("RGB", (1, 1)))


@lru_cache(maxsize=12)
def _text_width(text: str) -> int:
    return int(_MEASURE_DRAW.textlength(text, font=_FONT))


def text_key(
    deck: StreamDeck,
    label: str,
    *,
    bg: tuple[int, int, int],
    fg: tuple[int, int, int],
) -> Image.Image:
    image: Image.Image = PILHelper.create_key_image(deck, background=bg)
    draw = ImageDraw.Draw(image)
    left, top, right, bottom = draw.textbbox((0, 0), label, font=_FONT)
    x = (image.width - (right - left)) // 2
    y = (image.height - (bottom - top)) // 2
    draw.text((x, y), label, font=_FONT, fill=fg)
    return image


def play_pause_key(
    deck: StreamDeck, *, bg: tuple[int, int, int], fg: tuple[int, int, int]
) -> Image.Image:
    image: Image.Image = PILHelper.create_key_image(deck, background=bg)
    large = Image.new("L", (image.width * 4, image.height * 4))
    draw = ImageDraw.Draw(large)
    x, y = large.width / 100, large.height / 100
    draw.polygon([(26 * x, 34 * y), (26 * x, 66 * y), (50 * x, 50 * y)], fill=255)
    for left in (56, 68):
        draw.rectangle([left * x, 34 * y, (left + 6) * x, 66 * y], fill=255)
    image.paste(fg, (0, 0), large.resize(image.size, Image.Resampling.LANCZOS))
    return image


PICTURE_ERRORS = (OSError, SyntaxError, ValueError, IndexError, Image.DecompressionBombError)
_MAX_SIDE = 2048


def read_png(path: Path) -> Image.Image:
    with Image.open(path, formats=("PNG",)) as opened:
        if max(opened.size) > _MAX_SIDE:
            raise ValueError(f"{opened.width} by {opened.height} pixels is too large")
        return opened.convert("RGBA")


def icon_key(
    deck: StreamDeck,
    icon_path: Path,
    *,
    bg: tuple[int, int, int] = (0, 0, 0),
    margins: tuple[int, int, int, int] = (6, 6, 6, 6),
    dim: float = 1.0,
) -> Image.Image:
    icon = read_png(icon_path)
    if dim != 1.0:
        icon = ImageEnhance.Brightness(icon).enhance(dim)
    image: Image.Image = PILHelper.create_scaled_key_image(
        deck, icon, margins=margins, background=bg
    )
    return image


_LINE_HEIGHT = int(_MEASURE_DRAW.textbbox((0, 0), "Ag", font=_FONT)[3])

_SCROLL_PX_PER_FRAME = 1.25
SCROLL_REST_FRAMES = 40

_CAPTION_PAD = 2


def caption_width(size: tuple[int, int]) -> int:
    return size[0] - 2 * (ring_inset(size) + _CAPTION_PAD)


def caption_scrolls(text: str, width: int) -> bool:
    return _text_width(text) > width


def caption_below(
    img: Image.Image,
    text: str,
    *,
    fg: tuple[int, int, int] = TILE_FG,
    frame: int = 0,
    gap: int | None = None,
) -> Image.Image:
    out = img.convert("RGB")
    inset = ring_inset(out.size)
    y = out.height - 1 - _LINE_HEIGHT - inset - 1
    left = inset + _CAPTION_PAD
    width = caption_width(out.size)
    text_w = _text_width(text)

    if text_w <= width:
        draw = ImageDraw.Draw(out)
        draw.text((left + (width - text_w) // 2, y), text, font=_FONT, fill=fg)
        return out.convert(img.mode)

    period = text_w + (current_style().marquee_gap if gap is None else gap)
    moving = frame % (SCROLL_REST_FRAMES + math.ceil(period / _SCROLL_PX_PER_FRAME))
    offset = int(max(moving - SCROLL_REST_FRAMES, 0) * _SCROLL_PX_PER_FRAME)
    strip = _marquee_strip(text, period, _LINE_HEIGHT + 2, fg)
    out.paste(strip.crop((offset, 0, offset + width, strip.height)), (left, y))
    return out.convert(img.mode)


@lru_cache(maxsize=6)
def _marquee_strip(text: str, period: int, height: int, fg: tuple[int, int, int]) -> Image.Image:
    strip = Image.new("RGB", (period * 2, height), TILE_BG)
    draw = ImageDraw.Draw(strip)
    draw.text((0, 0), text, font=_FONT, fill=fg)
    draw.text((period, 0), text, font=_FONT, fill=fg)
    return strip


def ring_inset(size: tuple[int, int]) -> int:
    gutter = round(size[0] * (1 - RING_SCALE) / 2)
    return gutter + RING_WIDTH


def _ring_box(size: tuple[int, int]) -> tuple[int, int, int, int]:
    gutter = round(size[0] * (1 - RING_SCALE) / 2)
    return (gutter, gutter, size[0] - 1 - gutter, size[1] - 1 - gutter)


def apply_ring(
    img: Image.Image,
    color: tuple[int, int, int],
    *,
    width: int = RING_WIDTH,
    radius: int = RING_RADIUS,
) -> Image.Image:
    out = img.convert("RGB")
    frame, mask = _ring_frame(out.size, color, width, radius)
    out.paste(frame, (0, 0), mask)
    return out


@lru_cache(maxsize=16)
def _ring_frame(
    size: tuple[int, int], color: tuple[int, int, int], width: int, radius: int
) -> tuple[Image.Image, Image.Image]:
    x0, y0, x1, y1 = _ring_box(size)
    frame, mask = Image.new("RGB", size, TILE_BG), Image.new("L", size, 255)
    ImageDraw.Draw(mask).rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=0)
    for i in range(width):
        box = [x0 + i, y0 + i, x1 - i, y1 - i]
        ring = max(1, radius - i)
        ImageDraw.Draw(frame).rounded_rectangle(box, radius=ring, outline=color)
        ImageDraw.Draw(mask).rounded_rectangle(box, radius=ring, outline=255)
    return frame, mask
