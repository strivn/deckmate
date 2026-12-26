from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path


def subagent_files(folder: Path, session_id: str) -> list[Path]:
    return list(folder.glob(f"{session_id}.*.json"))


def shown_state[T](
    states: Iterable[T], *, waits: Callable[[T], bool], changed_at: Callable[[T], float]
) -> T | None:
    known = list(states)
    return max([s for s in known if waits(s)] or known, key=changed_at, default=None)
