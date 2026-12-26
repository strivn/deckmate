from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from deckmate.sources.parsing import bundle_id, enum_value, finite_float, nonempty_str
from deckmate.sources.session import ASK_MAX_CHARS
from deckmate.state import AgentState, AskKind, AskMode, AttentionReason


@dataclass(frozen=True)
class HookState:
    state: AgentState
    reason: AttentionReason | None = None
    terminal: str | None = None
    iterm_session_id: str | None = None
    changed_at: float = 0.0
    ask: str | None = None
    ask_kind: AskKind | None = None
    ask_mode: AskMode | None = None
    terminal_app: str | None = None


def parse_hook_state(
    data: dict[str, Any], state: AgentState, reason: AttentionReason | None
) -> HookState:
    ask = nonempty_str(data.get("ask"))
    return HookState(
        state=state,
        reason=reason,
        terminal=nonempty_str(data.get("terminal")),
        iterm_session_id=nonempty_str(data.get("iterm_session_id")),
        changed_at=finite_float(data.get("ts")),
        ask=ask[:ASK_MAX_CHARS] if ask else None,
        ask_kind=enum_value(AskKind, data.get("kind")),
        ask_mode=enum_value(AskMode, data.get("mode")),
        terminal_app=bundle_id(data.get("terminal_app")),
    )
