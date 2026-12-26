from pathlib import Path

import pytest
from StreamDeck.ImageHelpers import PILHelper

from deckmate.deck import pages, render
from deckmate.deck.home import HOME_LAYOUT
from deckmate.deck.keys import State
from deckmate.deck.pages import render_claude, render_home
from deckmate.state import Status, Surface

from ..conftest import BROKEN_PICTURES, FakeMini, make_entry, on_keys


@pytest.fixture(autouse=True)
def _clear_deck_caches() -> None:
    pages.render_home.cache_clear()
    pages._empty_tile.cache_clear()


def test_render_claude_has_six_nonempty_keys(deck: FakeMini) -> None:
    sessions = (
        make_entry(
            "s1",
            surface=Surface.APP,
            label_id="1",
            status=Status.WORKING,
            active_at=2.0,
        ),
        make_entry(
            "s2",
            surface=Surface.CLI,
            label_id="2",
            status=Status.PERMISSION,
            active_at=1.0,
        ),
    )
    out = render_claude(deck, State(keys=on_keys(*sessions)))
    assert set(out) == set(range(6))
    assert all(out[k] for k in out)


def test_render_claude_keys_subset_renders_only_those(deck: FakeMini) -> None:
    sessions = (
        make_entry(
            "s1",
            surface=Surface.APP,
            label_id="1",
            status=Status.WORKING,
            active_at=2.0,
        ),
        make_entry(
            "s2",
            surface=Surface.CLI,
            label_id="2",
            status=Status.WORKING,
            active_at=1.0,
        ),
    )
    full = render_claude(deck, State(keys=on_keys(*sessions)))
    subset = render_claude(deck, State(keys=on_keys(*sessions)), keys=frozenset({0}))
    assert set(subset) == {0}
    assert subset[0] == full[0]


def test_a_long_name_scrolls_from_the_frame_at_which_it_came(deck: FakeMini) -> None:
    board = State(keys=on_keys(make_entry("s1", label_id="W" * 40, status=Status.WORKING)))
    assert render_claude(deck, board, 84, {0: 84}) == render_claude(deck, board, 0)
    assert render_claude(deck, board, 84, {0: 0}) != render_claude(deck, board, 0)


def test_the_play_pause_key_shows_its_symbol(deck: FakeMini) -> None:
    symbol = render.play_pause_key(deck, bg=render.TILE_BG, fg=render.TILE_FG)
    assert render_home(deck)[1] == PILHelper.to_native_key_format(deck, symbol)


@pytest.mark.parametrize("name", BROKEN_PICTURES)
def test_home_renders_a_fallback_when_an_icon_is_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    icons = tmp_path / "icons"
    icons.mkdir()
    for spec in HOME_LAYOUT.values():
        if spec.icon:
            (icons / f"{spec.icon}.png").write_bytes(BROKEN_PICTURES[name])
    monkeypatch.setattr(pages, "_ICON_DIR", icons)
    pages.render_home.cache_clear()

    page = render_home(FakeMini())

    assert set(page) == set(range(6))
    assert page[0] == pages._text_tile_bytes(FakeMini(), "Music")
