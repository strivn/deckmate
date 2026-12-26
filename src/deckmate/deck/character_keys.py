from __future__ import annotations

import json
import logging
from functools import cache, lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from PIL import Image
from StreamDeck.ImageHelpers import PILHelper

from deckmate import identity
from deckmate.deck.render import (
    PICTURE_ERRORS,
    TILE_BG,
    TILE_FG,
    apply_ring,
    caption_below,
    caption_scrolls,
    caption_width,
    read_png,
    ring_inset,
    text_key,
)
from deckmate.deck.style import current_style
from deckmate.state import Agent, Status

if TYPE_CHECKING:
    from StreamDeck.Devices.StreamDeck import StreamDeck

logger = logging.getLogger(__name__)

_logged_missing: set[Path] = set()

_ASSETS_DIR = Path(__file__).parents[3] / "assets"
_USER_CHARACTERS_DIR = identity.USER_CHARACTERS_DIR

_CAPTION_RESERVE = 12
_FIGURE_SCALE = 0.85


_DEFAULT_FRAME_COUNT = 12


@cache
def frames_dir(character: str, *, user_dir: Path, bundled_dir: Path) -> Path:
    user = user_dir / character / "frames"
    return user if user.is_dir() else bundled_dir / character / "frames"


@cache
def _frame_counts(frames_dir: Path) -> dict[str, int]:
    try:
        raw = (frames_dir / "frames.json").read_text()
        data = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): int(v) for k, v in data.items() if isinstance(v, int) and v > 0}


class Pose(NamedTuple):
    character: str
    stem: str
    frames_dir: Path

    @property
    def frame_count(self) -> int:
        return _frame_counts(self.frames_dir).get(self.stem, _DEFAULT_FRAME_COUNT)

    def frame_path(self, frame: int) -> Path:
        return self.frames_dir / self.stem / f"frame_{frame % self.frame_count:02d}.png"


def _pose(agent: Agent, status: Status) -> Pose:
    style = current_style()
    character = style.characters[agent]
    root = frames_dir(character, user_dir=_USER_CHARACTERS_DIR, bundled_dir=_ASSETS_DIR)
    return Pose(character, style.poses[agent][status], root)


def _union(
    a: tuple[int, int, int, int], b: tuple[int, int, int, int]
) -> tuple[int, int, int, int]:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


@cache
def _pose_union_bbox(pose: Pose) -> tuple[int, int, int, int] | None:
    box: tuple[int, int, int, int] | None = None
    for frame in range(pose.frame_count):
        try:
            bbox = read_png(pose.frame_path(frame)).getbbox()
        except PICTURE_ERRORS:
            continue
        if bbox is None:
            continue
        box = bbox if box is None else _union(box, bbox)
    return box


def _fit_into(
    base: Image.Image,
    img: Image.Image,
    *,
    inset: int,
    bottom_reserve: int,
    crop: tuple[int, int, int, int] | None = None,
) -> None:
    size = base.size
    bbox = crop if crop is not None else img.getbbox()
    content = img.crop(bbox) if bbox else img
    target = (size[0] - 2 * inset, size[1] - 2 * inset - bottom_reserve)
    scale = min(target[0] / content.width, target[1] / content.height) * _FIGURE_SCALE
    scaled = content.resize(
        (max(1, round(content.width * scale)), max(1, round(content.height * scale))),
        Image.Resampling.LANCZOS,
    )
    x = (size[0] - scaled.width) // 2
    y = inset + (target[1] - scaled.height) // 2
    base.alpha_composite(scaled, (x, y))


_CACHE_MAXSIZE = 6 * 42


@lru_cache(maxsize=_CACHE_MAXSIZE)
def _figure(deck: StreamDeck, pose: Pose, status: Status, frame: int) -> Image.Image:
    size = deck.key_image_format()["size"]
    base = Image.new("RGBA", size, TILE_BG)
    crop: tuple[int, int, int, int] | None = None
    try:
        figure = read_png(pose.frame_path(frame))
    except PICTURE_ERRORS as exc:
        folder = pose.frames_dir / pose.stem
        if folder not in _logged_missing:
            _logged_missing.add(folder)
            logger.error(
                "character pose %s (%s): no usable frame in %s (%s); using text fallback",
                pose.stem,
                status.value,
                folder,
                exc,
            )
        figure = text_key(deck, pose.character, bg=TILE_BG, fg=TILE_FG).convert("RGBA")
    else:
        crop = _pose_union_bbox(pose)
    _fit_into(base, figure, inset=ring_inset(size), bottom_reserve=_CAPTION_RESERVE, crop=crop)
    return base.convert("RGB")


def _render_pose(
    deck: StreamDeck,
    agent: Agent,
    status: Status,
    label: str | None = None,
    frame: int = 0,
    name_frame: int = 0,
) -> Image.Image:
    style = current_style()
    pose = _pose(agent, status)
    img = _figure(deck, pose, status, frame % pose.frame_count)
    if label is not None:
        img = caption_below(img, label, frame=name_frame, gap=style.marquee_gap)
    return apply_ring(img, style.deck_colours[status])


@lru_cache(maxsize=_CACHE_MAXSIZE)
def _cached_bytes(
    agent: Agent,
    status: Status,
    pose: Pose,
    ring: tuple[int, int, int],
    gap: int,
    label: str | None,
    frame: int,
    deck: StreamDeck,
) -> bytes:
    return _key_bytes(deck, agent, status, label, frame, 0)


def _key_bytes(
    deck: StreamDeck,
    agent: Agent,
    status: Status,
    label: str | None,
    frame: int,
    name_frame: int,
) -> bytes:
    image = _render_pose(deck, agent, status, label, frame, name_frame)
    native: bytes = PILHelper.to_native_key_format(deck, image)
    return native


def pose_bytes(
    deck: StreamDeck,
    status: Status,
    *,
    agent: Agent,
    label: str | None = None,
    frame: int = 0,
    name_frame: int = 0,
) -> bytes:
    if label is not None and caption_scrolls(
        label, caption_width(deck.key_image_format()["size"])
    ):
        return _key_bytes(deck, agent, status, label, frame, name_frame)
    style = current_style()
    pose = _pose(agent, status)
    return _cached_bytes(
        agent,
        status,
        pose,
        style.deck_colours[status],
        style.marquee_gap,
        label,
        frame % pose.frame_count,
        deck,
    )


def cache_clear() -> None:
    _cached_bytes.cache_clear()
    _figure.cache_clear()
    frames_dir.cache_clear()
    _logged_missing.clear()
