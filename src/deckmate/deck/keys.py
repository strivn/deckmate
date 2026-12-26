from __future__ import annotations

from dataclasses import dataclass

from deckmate.state import KEY_COUNT, Mode, Status
from deckmate.tracker.board import BoardEntry


@dataclass(frozen=True)
class State:
    mode: Mode = Mode.BLANK
    version: int = 0
    keys: tuple[BoardEntry | None, ...] = (None,) * KEY_COUNT


_ASKING = 3
_RANKS = {
    Status.IDLE: 0,
    Status.DONE: 0,
    Status.WORKING: 1,
    Status.PLANNING: 1,
    Status.ERROR: 2,
    Status.QUESTION: _ASKING,
    Status.PERMISSION: _ASKING,
    Status.PLAN_QUESTION: _ASKING,
    Status.PLAN_PERMISSION: _ASKING,
}


def _rank(entry: BoardEntry) -> int:
    return _RANKS[entry.status]


def _worth(entry: BoardEntry) -> tuple[int, float]:
    since = entry.changed_at if _rank(entry) == _ASKING else entry.active_at
    return (_rank(entry), since or 0.0)


class KeyOrder:
    def __init__(self) -> None:
        self._keys: list[BoardEntry | None] = [None] * KEY_COUNT
        self._board: dict[str, BoardEntry] = {}

    def update(self, entries: tuple[BoardEntry, ...]) -> tuple[BoardEntry | None, ...]:
        before, self._board = self._board, {entry.session_id: entry for entry in entries}
        entries = tuple(self._board.values())
        self._keys = [self._board.get(old.session_id) if old else None for old in self._keys]
        self._seat(entries, before)
        asked = [entry for entry in entries if _asks_anew(entry, before.get(entry.session_id))]
        for entry in sorted(asked, key=_worth):
            self._move_to_front(entry)
        return tuple(self._keys)

    def _seat(self, entries: tuple[BoardEntry, ...], before: dict[str, BoardEntry]) -> None:
        without = sorted((e for e in entries if e not in self._keys), key=_worth, reverse=True)
        free = [key for key, shown in enumerate(self._keys) if shown is None]
        seated = without[: len(free)]
        for key, entry in zip(free, (e for e in entries if e in seated), strict=False):
            self._keys[key] = entry
        for entry in without[len(free) :]:
            key, shown = min(
                ((k, e) for k, e in enumerate(self._keys) if e is not None),
                key=lambda pair: _worth(pair[1]),
            )
            if _replaces(entry, shown, before.get(entry.session_id)):
                self._keys[key] = entry

    def _move_to_front(self, entry: BoardEntry) -> None:
        if entry not in self._keys:
            return
        self._keys[self._keys.index(entry)] = None
        free = self._keys.index(None)
        self._keys[: free + 1] = [entry, *self._keys[:free]]


def _asks_anew(entry: BoardEntry, earlier: BoardEntry | None) -> bool:
    if _rank(entry) != _ASKING:
        return False
    return (
        earlier is None
        or _rank(earlier) != _ASKING
        or (earlier.changed_at or 0.0) < (entry.changed_at or 0.0)
    )


def _replaces(entry: BoardEntry, shown: BoardEntry, earlier: BoardEntry | None) -> bool:
    if _rank(entry) == _ASKING or earlier is None:
        return _worth(entry) > _worth(shown)
    return _rank(earlier) < _rank(entry) and _rank(shown) < _rank(entry)
