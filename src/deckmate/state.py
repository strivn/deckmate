from __future__ import annotations

import enum

KEY_COUNT = 6


class Mode(enum.Enum):
    BLANK = "blank"
    HOME = "home"
    CLAUDE = "claude"
    OFFLINE = "offline"


class Agent(enum.Enum):
    CLAUDE = "claude"
    CODEX = "codex"


class Surface(enum.Enum):
    APP = "app"
    CLI = "cli"


class AgentState(enum.Enum):
    WORKING = "working"
    PLANNING = "planning"
    ATTENTION = "attention"
    IDLE = "idle"


class AttentionReason(enum.Enum):
    PERMISSION = "permission"
    DONE = "done"
    ERROR = "error"


class AskKind(enum.Enum):
    QUESTION = "question"
    PERMISSION = "permission"


class AskMode(enum.Enum):
    PLANNING = "planning"
    DOING = "doing"


class Status(enum.Enum):
    WORKING = "working"
    PLANNING = "planning"
    QUESTION = "question"
    PERMISSION = "permission"
    PLAN_QUESTION = "plan-question"
    PLAN_PERMISSION = "plan-permission"
    DONE = "done"
    ERROR = "error"
    IDLE = "idle"
