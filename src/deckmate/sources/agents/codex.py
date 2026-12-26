from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from deckmate.identity import STATE_ROOT
from deckmate.sources import dismissed
from deckmate.sources.agents.codex_titles import MetadataCache
from deckmate.sources.editor import window_folder
from deckmate.sources.hook_state import parse_hook_state
from deckmate.sources.parsing import finite_float, nonempty_str, pid_alive, process_start
from deckmate.sources.project import OTHERS, repository
from deckmate.sources.safe_read import STATE_MAX_BYTES, parse_json_object, read_regular
from deckmate.sources.session import CODEX_ID_PREFIX, AgentSession
from deckmate.sources.subagents import shown_state, subagent_files
from deckmate.sources.terminal import terminal_tty
from deckmate.state import Agent, AgentState, AttentionReason, Surface

AGENT: Agent = Agent.CODEX
STATE_DIR = STATE_ROOT / "codex"
_DISMISSED = "dismissed"
_SUBAGENTS = "subagents"


def marks_dir(state_dir: Path = STATE_DIR) -> Path:
    return state_dir / _DISMISSED


WATCH_DIRS: tuple[Path, ...] = (STATE_DIR, STATE_DIR / _SUBAGENTS, marks_dir(STATE_DIR))
_metadata = MetadataCache()

_SHOWN_KEYS = ("state", "reason", "ts", "ask", "kind", "mode")


_CLOCK_SLACK_SECONDS = 60.0


def _is_reused(pid: int, last_hook: float) -> bool:
    started = process_start(pid)
    return bool(last_hook) and started is not None and started > last_hook + _CLOCK_SLACK_SECONDS


def _with_subagents(data: dict[str, Any], folder: Path, session_id: str) -> dict[str, Any]:
    states = [data]
    for path in subagent_files(folder, session_id):
        raw = read_regular(path, STATE_MAX_BYTES)
        state = parse_json_object(raw) if raw is not None else None
        if state is not None:
            states.append(state)
    shown = (
        shown_state(
            states,
            waits=lambda s: (s.get("state"), s.get("reason")) == ("attention", "permission"),
            changed_at=lambda s: finite_float(s.get("ts")),
        )
        or data
    )
    kept = {key: value for key, value in data.items() if key not in _SHOWN_KEYS}
    return kept | {key: shown[key] for key in _SHOWN_KEYS if key in shown}


def _hooked_sessions(state_dir: Path) -> list[AgentSession]:
    sessions: list[AgentSession] = []
    for path in state_dir.glob("*.json"):
        raw = read_regular(path, STATE_MAX_BYTES)
        data = parse_json_object(raw) if raw is not None else None
        if data is None:
            continue
        try:
            sid = data["session_id"]
            if not isinstance(sid, str) or sid != path.stem:
                continue
            pid = data.get("pid", 0)
            if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
                continue
            if not pid_alive(pid) or _is_reused(pid, finite_float(data.get("ts"))):
                continue
            data = _with_subagents(data, state_dir / _SUBAGENTS, sid)
            reason = data.get("reason")
            hook = parse_hook_state(
                data,
                AgentState(data.get("state", "idle")),
                AttentionReason(reason) if reason else None,
            )
            started = finite_float(data.get("started_at"))
            folder = nonempty_str(data.get("cwd"))
            repo = repository(folder) if folder else OTHERS
            sessions.append(
                AgentSession(
                    agent=AGENT,
                    session_id=f"{CODEX_ID_PREFIX}{sid}",
                    pid=pid,
                    surface=Surface.CLI if data.get("terminal") else Surface.APP,
                    repository=repo,
                    project=repo.name if repo.folder else Path(folder or "").name,
                    label_id=sid[-4:],
                    state=hook.state,
                    reason=hook.reason,
                    last_active=finite_float(hook.changed_at * 1000),
                    changed_at=hook.changed_at,
                    started_at=started,
                    terminal=hook.terminal,
                    iterm_session_id=hook.iterm_session_id,
                    terminal_app=hook.terminal_app,
                    folder=window_folder(hook.terminal_app, folder)
                    if hook.terminal == "vscode" and folder
                    else None,
                    tty=terminal_tty(pid, started) if hook.terminal == "Apple_Terminal" else None,
                    ask=hook.ask,
                    ask_kind=hook.ask_kind,
                    ask_mode=hook.ask_mode,
                    dismissed=dismissed.is_dismissed(marks_dir(state_dir), sid),
                )
            )
        except (ValueError, TypeError, KeyError, OverflowError):
            continue
    return sessions


def list_sessions(state_dir: Path = STATE_DIR) -> tuple[AgentSession, ...]:
    sessions = _hooked_sessions(state_dir)
    metadata = _metadata.get(
        tuple(session.session_id.removeprefix(CODEX_ID_PREFIX) for session in sessions)
    )
    visible: list[AgentSession] = []
    for session in sessions:
        thread = metadata.get(session.session_id.removeprefix(CODEX_ID_PREFIX))
        if session.surface is Surface.APP and (thread is None or thread.ephemeral):
            continue
        visible.append(
            replace(session, project=None, label_id=thread.name)
            if thread is not None and thread.name is not None
            else session
        )
    return tuple(sorted(visible, key=lambda session: session.last_active, reverse=True))


def recheck_seconds(state_dir: Path = STATE_DIR) -> float | None:
    if _metadata.looking_up:
        return 0.2
    return 5.0 if next(state_dir.glob("*.json"), None) is not None else None


def dismissal(session_id: str, state_dir: Path = STATE_DIR) -> dismissed.Dismissal:
    def read_shown() -> dismissed.Shown | None:
        found = next((s for s in _hooked_sessions(state_dir) if s.session_id == session_id), None)
        return None if found is None else (found.state, found.reason, found.changed_at)

    sid = session_id.removeprefix(CODEX_ID_PREFIX)
    return dismissed.Dismissal(marks_dir(state_dir), sid, read_shown)
