from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from deckmate import identity
from deckmate.sources.session import CODEX_ID_PREFIX
from deckmate.state import Agent, Status

if TYPE_CHECKING:
    from collections.abc import Mapping

STYLE_PATH = Path(__file__).parents[3] / "shared" / "style.json"
USER_STYLE_PATH = identity.USER_CHARACTERS_DIR / "style.json"

logger = logging.getLogger(__name__)

_HEX_COLOUR = re.compile(r"#[0-9A-Fa-f]{6}")


def agent_of(session_id: str) -> Agent:
    return Agent.CODEX if session_id.startswith(CODEX_ID_PREFIX) else Agent.CLAUDE


class StyleError(ValueError):
    pass


@dataclass(frozen=True)
class Style:
    characters: Mapping[Agent, str]
    poses: Mapping[Agent, Mapping[Status, str]]
    deck_colours: Mapping[Status, tuple[int, int, int]]
    marquee_gap: int


def _read(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text())
    if not isinstance(raw, dict):
        raise StyleError(f"{path}: expected a JSON object, got {type(raw).__name__}")
    return raw


def _parse(path: Path, raw: dict[str, Any]) -> Style:
    names = raw.get("characters")
    if not isinstance(names, dict):
        raise StyleError(f"{path}: characters must be an object keyed by agent")
    characters = {a: _character_name(path, a, names.get(a.value)) for a in Agent}
    poses = _section(path, raw.get("poses"), "poses")
    colours = raw.get("colours")
    deck = _section(
        path, colours.get("deck") if isinstance(colours, dict) else None, "colours.deck"
    )
    gap = raw.get("marquee_gap")
    if isinstance(gap, bool) or not isinstance(gap, int) or gap < 0:
        raise StyleError(f"{path}: marquee_gap must be a non-negative integer, got {gap!r}")
    return Style(
        characters=MappingProxyType(characters),
        poses=MappingProxyType(
            {a: _character_poses(path, name, poses.get(name)) for a, name in characters.items()}
        ),
        deck_colours=MappingProxyType({s: _colour(path, s, deck.get(s.value)) for s in Status}),
        marquee_gap=gap,
    )


@lru_cache
def resolve_style(bundled: Path, user: Path) -> Style:
    raw = _read(bundled)
    base = _parse(bundled, raw)
    try:
        override = _read(user)
        merged = dict(raw)
        for key in ("characters", "poses"):
            value = override.get(key, {})
            if not isinstance(value, dict):
                raise StyleError(f"{user}: {key} must be an object")
            merged[key] = {**raw.get(key, {}), **value}
        return _parse(user, merged)
    except FileNotFoundError:
        return base
    except (OSError, ValueError, RecursionError) as exc:
        logger.warning("Not using your style file %s (%s); using the bundled style", user, exc)
        return base


def current_style() -> Style:
    return resolve_style(STYLE_PATH, USER_STYLE_PATH)


def _section(path: Path, value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise StyleError(f"{path}: {name} must be an object keyed by status")
    return value


def _character_name(path: Path, agent: Agent, value: Any) -> str:
    if not isinstance(value, str) or not value or "/" in value or value.startswith("."):
        raise StyleError(
            f"{path}: characters.{agent.value} must be one folder name, got {value!r}"
        )
    return value


def _character_poses(path: Path, character: str, value: Any) -> Mapping[Status, str]:
    name = f"poses.{character}"
    by_status = _section(path, value, name)
    return MappingProxyType({s: _pose(path, name, s, by_status.get(s.value)) for s in Status})


def _pose(path: Path, name: str, status: Status, value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise StyleError(f"{path}: {name} has no pose for status {status.value!r}")
    return value


def _colour(path: Path, status: Status, value: Any) -> tuple[int, int, int]:
    if not isinstance(value, str) or not _HEX_COLOUR.fullmatch(value):
        raise StyleError(
            f"{path}: colours.deck for status {status.value!r} must be #RRGGBB, got {value!r}"
        )
    return (int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16))
