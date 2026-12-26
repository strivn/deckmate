from __future__ import annotations

import json
import urllib.parse
from dataclasses import dataclass, replace
from typing import Any

from deckmate.sources.terminal import TERMINAL_TTY
from deckmate.state import Status, Surface
from deckmate.tracker.lease import finite_number

BOARD_VERSION = 4


@dataclass(frozen=True)
class OpenUrl:
    url: str


@dataclass(frozen=True)
class OpenApp:
    bundle_id: str
    folder: str | None = None
    tty: str | None = None


OpenTarget = OpenUrl | OpenApp


@dataclass(frozen=True)
class BoardEntry:
    session_id: str
    label_id: str
    surface: Surface
    status: Status
    changed_at: float | None
    active_at: float | None
    open: OpenTarget | None


def parse_board_line(line: bytes) -> tuple[BoardEntry, ...] | None:
    try:
        board = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(board, dict) or not _is_version(board.get("version")):
        return None
    sessions = board.get("sessions")
    if not isinstance(sessions, list):
        return None
    return tuple(entry for raw in sessions if (entry := _entry(raw)) is not None)


def _is_version(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value == BOARD_VERSION


def _entry(raw: Any) -> BoardEntry | None:
    if not isinstance(raw, dict):
        return None
    session_id, label = raw.get("id"), raw.get("label")
    if not isinstance(session_id, str) or not isinstance(label, str):
        return None
    try:
        surface = Surface(raw.get("surface"))
    except ValueError:
        return None
    try:
        status = Status(raw.get("status"))
    except ValueError:
        status = Status.IDLE
    return BoardEntry(
        session_id=session_id,
        label_id=" ".join(label.split()),
        surface=surface,
        status=status,
        changed_at=finite_number(raw.get("changed_at")),
        active_at=finite_number(raw.get("active_at")),
        open=_placed(_open_target(raw.get("open")), raw.get("place")),
    )


def _open_target(value: Any) -> OpenTarget | None:
    if not isinstance(value, dict) or len(value) != 1:
        return None
    [(key, target)] = value.items()
    if not isinstance(target, str) or not target:
        return None
    if key == "url":
        return OpenUrl(target) if urllib.parse.urlsplit(target).scheme else None
    if key == "app":
        return OpenApp(target)
    return None


def _placed(target: OpenTarget | None, place: Any) -> OpenTarget | None:
    if not isinstance(target, OpenApp) or not isinstance(place, dict):
        return target
    folder, tty = place.get("folder"), place.get("tty")
    # Absolute, so `open` never reads it as an option.
    if isinstance(folder, str) and folder.startswith("/") and "\0" not in folder:
        return replace(target, folder=folder)
    if isinstance(tty, str) and TERMINAL_TTY.fullmatch(tty):
        return replace(target, tty=tty)
    return target
