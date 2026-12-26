from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from functools import cache
from typing import Any

from deckmate import identity
from deckmate.sources.safe_read import STATE_MAX_BYTES, parse_json_object, read_regular
from deckmate.state import KEY_COUNT

log = logging.getLogger("deckmate")


@dataclass(frozen=True)
class HomeKey:
    label: str
    icon: str | None = None
    app: str | None = None
    media: str | None = None


HOME_LAYOUT: dict[int, HomeKey] = {
    0: HomeKey(label="Music", icon="music", app="Music"),
    1: HomeKey(label="Play/Pause", media="Music"),
    2: HomeKey(label="Safari", icon="safari", app="Safari"),
    3: HomeKey(label="Finder", icon="finder", app="Finder"),
    4: HomeKey(label="Terminal", icon="terminal", app="Terminal"),
    5: HomeKey(label="Claude", icon="claude", app="Claude"),
}
_ICONS = {spec.app: spec.icon for spec in HOME_LAYOUT.values()}


@cache
def layout() -> dict[int, HomeKey]:
    path = identity.HOME_LAYOUT_PATH
    if not os.path.lexists(path):
        return HOME_LAYOUT
    try:
        raw = read_regular(path, STATE_MAX_BYTES, only_mine=True)
        if raw is None:
            raise ValueError(
                "it must be a small regular file, and only you may own and write it and its folder"
            )
        keys = parse_json_object(raw)
        if keys is None:
            raise ValueError("it is not a JSON object")
        return dict(_home_key(number, value) for number, value in keys.items())
    except ValueError as exc:
        log.error("Using the default Home layout, not %s: %s", path, exc)
        return HOME_LAYOUT


def _home_key(number: str, value: Any) -> tuple[int, HomeKey]:
    if number not in {str(key + 1) for key in range(KEY_COUNT)}:
        raise ValueError(f"key {number!r} is not a number from 1 to {KEY_COUNT}")
    if not isinstance(value, dict) or set(value) not in ({"app"}, {"app", "label"}, {"media"}):
        raise ValueError(f'key {number} needs "app", with or without "label", or "media"')
    for text in value.values():
        if not isinstance(text, str) or not text.isprintable() or not text or set(text) & {*'"\\'}:
            raise ValueError(f"key {number}: {text!r} is not a plain name")
    if "media" in value:
        return int(number) - 1, HomeKey(label=value["media"], media=value["media"])
    app: str = value["app"]
    return int(number) - 1, HomeKey(
        label=value.get("label", app),
        icon=None if "label" in value else _ICONS.get(app),
        app=app,
    )
