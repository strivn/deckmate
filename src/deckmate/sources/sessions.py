from __future__ import annotations

import logging
from pathlib import Path

from deckmate.sources import dismissed
from deckmate.sources.agents import AgentSource, claude, codex
from deckmate.sources.session import AgentSession
from deckmate.state import Agent, AgentState, AttentionReason

logger = logging.getLogger(__name__)

_SOURCES: tuple[AgentSource, ...] = (claude, codex)

WATCH_DIRS: tuple[Path, ...] = tuple(d for s in _SOURCES for d in s.WATCH_DIRS)


def list_sessions() -> tuple[AgentSession, ...]:
    merged: list[AgentSession] = []
    for source in _SOURCES:
        try:
            merged.extend(source.list_sessions())
        except OSError:
            logger.warning("agent source %s failed; skipping", source.AGENT.value)
    merged.sort(key=lambda s: s.last_active, reverse=True)
    return tuple(merged)


def recheck_seconds() -> float | None:
    delays = [delay for source in _SOURCES if (delay := source.recheck_seconds()) is not None]
    return min(delays, default=None)


def dismiss(
    agent: Agent,
    session_id: str,
    state: AgentState,
    reason: AttentionReason | None,
    expected_changed_at: float | None = None,
) -> bool:
    source = next((source for source in _SOURCES if agent == source.AGENT), None)
    if source is None:
        logger.warning("no agent source for %s; cannot dismiss %s", agent.value, session_id)
        return False
    try:
        return dismissed.dismiss(source.dismissal(session_id), state, reason, expected_changed_at)
    except OSError:
        logger.warning("agent source %s failed to dismiss %s", agent.value, session_id)
        return False


def restore() -> None:
    for source in _SOURCES:
        dismissed.restore(source.marks_dir())
