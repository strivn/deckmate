from __future__ import annotations

import re
from dataclasses import dataclass, field

from deckmate.sources.project import OTHERS, Repository
from deckmate.state import Agent, AgentState, AskKind, AskMode, AttentionReason, Surface

# No "/", ".." or leading dot may reach a state file name.
SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")

CODEX_ID_PREFIX = "codex-"

ASK_MAX_CHARS = 120

NAME_MAX_CHARS = 80


@dataclass(frozen=True)
class AgentSession:
    agent: Agent
    session_id: str
    pid: int
    surface: Surface
    label_id: str
    state: AgentState
    last_active: float
    reason: AttentionReason | None = None
    terminal: str | None = None
    iterm_session_id: str | None = None
    terminal_app: str | None = None
    folder: str | None = None
    tty: str | None = None
    changed_at: float = field(default=0.0, compare=False)
    host_session_id: str | None = None
    started_at: float = 0.0
    said: str | None = None
    ask: str | None = None
    ask_kind: AskKind | None = None
    ask_mode: AskMode | None = None
    repository: Repository = OTHERS
    project: str | None = None
    parent: str | None = None
    dismissed: bool = False
