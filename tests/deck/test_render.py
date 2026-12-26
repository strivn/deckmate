import math
from pathlib import Path

import pytest
from PIL import Image, ImageFont

from deckmate.deck import main, render
from deckmate.deck.render import (
    SCROLL_REST_FRAMES,
    caption_below,
    caption_scrolls,
    caption_width,
    icon_key,
    ring_inset,
    text_key,
)

from ..conftest import FakeMini


def test_text_key_returns_native_sized_image(deck: FakeMini) -> None:
    img = text_key(deck, "Music", bg=(20, 20, 20), fg=(255, 255, 255))
    assert isinstance(img, Image.Image)
    assert img.size == deck.key_image_format()["size"]


def test_icon_key_returns_native_sized_image(deck: FakeMini, tmp_path: Path) -> None:
    icon_path = tmp_path / "icon.png"
    Image.new("RGBA", (256, 256), (0, 120, 200, 255)).save(icon_path)
    img = icon_key(deck, icon_path)
    assert isinstance(img, Image.Image)
    assert img.size == deck.key_image_format()["size"]


def test_caption_below_draws_in_bottom_band() -> None:
    base = Image.new("RGB", (80, 80), (0, 0, 0))
    out = caption_below(base, "deckmate")
    assert isinstance(out, Image.Image)
    assert out.size == (80, 80)
    assert out.getpixel((0, 0)) == (0, 0, 0)
    bottom = out.crop((0, 66, 80, 80)).getbbox()
    assert bottom is not None
    assert base.getpixel((0, 0)) == (0, 0, 0)


def test_caption_below_long_name_scrolls_without_error() -> None:
    base = Image.new("RGB", (80, 80), (0, 0, 0))
    long_name = "a-really-long-session-name-that-overflows"
    f0 = caption_below(base, long_name, frame=0)
    f5 = caption_below(base, long_name, frame=SCROLL_REST_FRAMES + 5)
    assert f0.size == (80, 80)
    assert f0.tobytes() != f5.tobytes()


def test_short_name_does_not_scroll() -> None:
    base = Image.new("RGB", (80, 80), (0, 0, 0))
    f0 = caption_below(base, "8a", frame=0)
    f5 = caption_below(base, "8a", frame=SCROLL_REST_FRAMES + 5)
    assert f0.tobytes() == f5.tobytes()


def test_caption_gate_agrees_with_what_caption_below_draws(deck: FakeMini) -> None:
    size: tuple[int, int] = deck.key_image_format()["size"]
    width = caption_width(size)

    label = ""
    while not caption_scrolls(label, width):
        label += "W"

    base = Image.new("RGB", size, (0, 0, 0))
    scrolling_a = caption_below(base, label, frame=0)
    scrolling_b = caption_below(base, label, frame=SCROLL_REST_FRAMES + 8)
    assert scrolling_a.tobytes() != scrolling_b.tobytes(), (
        "gate says this label scrolls, but caption_below draws it static"
    )

    static = label[:-1]
    assert not caption_scrolls(static, width)
    static_a = caption_below(base, static, frame=0)
    static_b = caption_below(base, static, frame=SCROLL_REST_FRAMES + 8)
    assert static_a.tobytes() == static_b.tobytes(), (
        "gate says this label is static, but caption_below marquees it"
    )


@pytest.mark.parametrize("name", ["deckmate", "a-really-long-session-name"])
def test_a_caption_stays_inside_the_ring(name: str) -> None:
    size = (80, 80)
    box = caption_below(Image.new("RGB", size), name).getbbox()
    assert box is not None
    left, _, right, bottom = box
    inset = ring_inset(size)
    assert inset <= left and right <= size[0] - inset and bottom <= size[1] - inset


def test_play_pause_is_a_triangle_and_two_bars(deck: FakeMini) -> None:
    key = render.play_pause_key(deck, bg=(0, 0, 0), fg=(200, 200, 200)).convert("L")

    def bright(x: int, y: int) -> bool:
        value = key.getpixel((x, y))
        assert isinstance(value, int)
        return value > 100

    def runs(row: int) -> int:
        lit = [bright(x, row) for x in range(key.width)]
        return sum(now and not before for before, now in zip([False, *lit], lit, strict=False))

    middle, above = key.height // 2, key.height * 38 // 100
    assert (runs(middle), runs(above), runs(5)) == (3, 3, 0)
    widths = [[bright(x, row) for x in range(key.width)] for row in (middle, above)]
    assert sum(widths[0][:42]) > sum(widths[1][:42])
    assert sum(widths[0][42:]) == sum(widths[1][42:])


@pytest.mark.parametrize("name", ["Café", "Señor", "Žluť", "Привет", "Ελλάδα", "日本語", "한국어"])
def test_every_letter_of_a_name_is_drawn(name: str) -> None:
    def drawn(text: str) -> bytes:
        return caption_below(Image.new("RGB", (80, 80)), text).tobytes()

    missing = drawn("\U0010fffe")
    assert all(drawn(letter) != missing for letter in name)


@pytest.mark.parametrize("name", ["deckmate", "refactor-tracker", "8a", "api_v2 (fix)"])
def test_a_plain_name_keeps_the_size_it_had(name: str) -> None:
    before = ImageFont.load_default().getlength(name)
    assert render._text_width(name) == pytest.approx(before, rel=0.05, abs=1)


def test_a_mac_without_the_font_still_draws_names() -> None:
    assert render._load_font("/no/such/font.ttf").getlength("deckmate") > 0


def test_a_long_name_rests_eight_seconds_at_its_start_before_each_scroll() -> None:
    base = Image.new("RGB", (80, 80))
    text = "a-really-long-session-name"
    scroll = math.ceil((render._text_width(text) + 12) / 1.25)
    rest = round(8 / main._ANIMATION_INTERVAL)
    shown = [
        caption_below(base, text, frame=frame, gap=12).tobytes()
        for frame in range(2 * (rest + scroll) + 1)
    ]
    for start in (0, rest + scroll):
        assert set(shown[start : start + rest + 1]) == {shown[0]}
        assert shown[0] not in shown[start + rest + 1 : start + rest + scroll]
