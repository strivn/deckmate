from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from deckmate.sources.session import SESSION_ID
from deckmate.state import AgentState, AttentionReason

logger = logging.getLogger(__name__)

Shown = tuple[AgentState, AttentionReason | None, float]


@dataclass(frozen=True)
class Dismissal:
    marks: Path
    session_id: str
    read_shown: Callable[[], Shown | None]


def is_dismissed(marks: Path, session_id: str) -> bool:
    return (marks / session_id).exists()


def dismiss(
    target: Dismissal,
    state: AgentState,
    reason: AttentionReason | None,
    expected_changed_at: float | None = None,
) -> bool:
    marks, session_id = target.marks, target.session_id

    def unchanged() -> bool:
        shown = target.read_shown()
        return (
            shown is not None
            and shown[:2] == (state, reason)
            and (
                state is not AgentState.ATTENTION
                or expected_changed_at is None
                or shown[2] == expected_changed_at
            )
        )

    if not SESSION_ID.fullmatch(session_id):
        logger.warning("Refusing to dismiss malformed session id %r", session_id)
        return False
    if not unchanged():
        logger.info("Not dismissing %s: it is no longer %s/%s", session_id, state, reason)
        return False
    mark = marks / session_id
    try:
        marks.mkdir(mode=0o700, exist_ok=True)
        mark.touch(mode=0o600)
        # A hook that wrote before the mark could not remove it, so look once more.
        if unchanged():
            logger.info("Dismissed %s", session_id)
            return True
        mark.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("Could not dismiss %s: %s", session_id, exc)
    return False


def restore(marks: Path) -> None:
    try:
        found = [mark for mark in marks.iterdir() if SESSION_ID.fullmatch(mark.name)]
        for mark in found:
            mark.unlink(missing_ok=True)
    except FileNotFoundError:
        return
    except OSError as exc:
        logger.warning("Could not restore the dismissed sessions: %s", exc)
