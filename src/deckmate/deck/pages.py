from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import Image
from StreamDeck.ImageHelpers import PILHelper

from deckmate.deck import home, render
from deckmate.deck.character_keys import pose_bytes
from deckmate.deck.home import HomeKey
from deckmate.deck.keys import State
from deckmate.deck.render import TILE_BG, TILE_FG
from deckmate.deck.style import agent_of

if TYPE_CHECKING:
    from collections.abc import Mapping

    from StreamDeck.Devices.StreamDeck import StreamDeck


log = logging.getLogger(__name__)

_ICON_DIM = 0.7

_ICON_DIR = Path(__file__).resolve().parents[3] / "assets" / "icons"

# Cache on the deck, not id(deck): CPython reuses ids across a reconnect.
_DECK_CACHE_SLOTS = 4


def _key_image(deck: StreamDeck, spec: HomeKey) -> Image.Image:
    icon_path = _ICON_DIR / f"{spec.icon}.png" if spec.icon else None
    if icon_path is not None and icon_path.is_file():
        try:
            return render.icon_key(deck, icon_path, bg=TILE_BG, dim=_ICON_DIM)
        except render.PICTURE_ERRORS as exc:
            log.warning("Icon %s unreadable (%s); using the text tile.", icon_path, exc)
    if spec.media is not None:
        return render.play_pause_key(deck, bg=TILE_BG, fg=TILE_FG)
    return render.text_key(deck, spec.label, bg=TILE_BG, fg=TILE_FG)


def _render_key(deck: StreamDeck, spec: HomeKey) -> bytes:
    native: bytes = PILHelper.to_native_key_format(deck, _key_image(deck, spec))
    return native


@lru_cache(maxsize=_DECK_CACHE_SLOTS)
def _empty_tile(deck: StreamDeck) -> bytes:
    return _text_tile_bytes(deck, "·")


def _text_tile_bytes(deck: StreamDeck, label: str) -> bytes:
    image = render.text_key(deck, label, bg=TILE_BG, fg=TILE_FG)
    native: bytes = PILHelper.to_native_key_format(deck, image)
    return native


@lru_cache(maxsize=_DECK_CACHE_SLOTS)
def render_home(deck: StreamDeck) -> dict[int, bytes]:
    return render_blank(deck) | {
        key: _render_key(deck, spec) for key, spec in home.layout().items()
    }


@lru_cache(maxsize=_DECK_CACHE_SLOTS)
def render_blank(deck: StreamDeck) -> dict[int, bytes]:
    black: bytes = PILHelper.to_native_key_format(deck, PILHelper.create_key_image(deck, "black"))
    return dict.fromkeys(range(deck.key_count()), black)


@lru_cache(maxsize=_DECK_CACHE_SLOTS)
def render_offline(deck: StreamDeck) -> dict[int, bytes]:
    return render_blank(deck) | {0: _text_tile_bytes(deck, "not connected")}


def render_claude(
    deck: StreamDeck,
    state: State,
    frame: int = 0,
    named_at: Mapping[int, int] | None = None,
    keys: frozenset[int] | None = None,
) -> dict[int, bytes]:
    out: dict[int, bytes] = {}
    for key, sess in enumerate(state.keys):
        if keys is not None and key not in keys:
            continue
        if sess is None:
            out[key] = _empty_tile(deck)
            continue
        out[key] = pose_bytes(
            deck,
            sess.status,
            agent=agent_of(sess.session_id),
            label=sess.label_id,
            frame=frame,
            name_frame=frame - (named_at or {}).get(key, 0),
        )
    return out


def animated_claude_keys(state: State) -> frozenset[int]:
    return frozenset(key for key, sess in enumerate(state.keys) if sess is not None)
