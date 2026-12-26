from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pathlib import Path

    from deckmate.sources.dismissed import Dismissal
    from deckmate.sources.session import AgentSession
    from deckmate.state import Agent


# A module in this folder is an adapter: it has these names at module level.
class AgentSource(Protocol):
    AGENT: Agent

    WATCH_DIRS: tuple[Path, ...]

    def list_sessions(self) -> tuple[AgentSession, ...]: ...

    def recheck_seconds(self) -> float | None: ...

    def marks_dir(self) -> Path: ...

    def dismissal(self, session_id: str) -> Dismissal: ...
