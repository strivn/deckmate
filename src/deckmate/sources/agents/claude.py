from __future__ import annotations

import logging
import re
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, NamedTuple

from deckmate.identity import SESSIONS_DIR
from deckmate.sources import dismissed
from deckmate.sources.editor import window_folder
from deckmate.sources.hook_state import HookState, parse_hook_state
from deckmate.sources.parsing import enum_value, finite_float, nonempty_str, pid_alive
from deckmate.sources.project import Repository, repository
from deckmate.sources.safe_read import (
    RECORD_MAX_BYTES,
    STATE_MAX_BYTES,
    parse_json_object,
    read_regular,
)
from deckmate.sources.session import SESSION_ID, AgentSession
from deckmate.sources.subagents import shown_state, subagent_files
from deckmate.sources.terminal import terminal_tty
from deckmate.state import Agent, AgentState, AttentionReason, Surface

logger = logging.getLogger(__name__)

REGISTRY_DIR = Path.home() / ".claude" / "sessions"
STATE_DIR = SESSIONS_DIR
PROJECTS_DIR = Path.home() / ".claude" / "projects"
RECORDS_DIR = Path.home() / "Library" / "Application Support" / "Claude" / "claude-code-sessions"


def _said_dir(state_dir: Path) -> Path:
    return state_dir.parent / "said"


def _subagents_dir(state_dir: Path) -> Path:
    return state_dir.parent / "subagents"


def marks_dir(state_dir: Path = STATE_DIR) -> Path:
    return state_dir.parent / "dismissed"


SAID_DIR = _said_dir(STATE_DIR)

AGENT: Agent = Agent.CLAUDE
WATCH_DIRS: tuple[Path, ...] = (
    REGISTRY_DIR,
    STATE_DIR,
    _subagents_dir(STATE_DIR),
    SAID_DIR,
    marks_dir(STATE_DIR),
)

_RENAME_CACHE: dict[str, str] = {}
_UNLISTED_NAMES = 16

_SPAWNED_FROM_CACHE: dict[tuple[Path, str], str | None] = {}
_SPAWNED_FROM_CACHE_MAX = 256

_RENAME_FLAG_GRACE_SECONDS = 30.0

_RENAME_RECHECK_SECONDS = 1.0

_AGENT_NAME_MARKER = b'"agent-name"'

_TAIL_BYTES = 256 * 1024
_EXCLUDED_ENTRYPOINTS = frozenset({"sdk-cli"})
_APP_ENTRYPOINTS = frozenset({"claude-desktop"})


def _project_slug(cwd: str) -> str:
    return "".join(c if c.isascii() and c.isalnum() else "-" for c in cwd)


def _last_agent_name(path: Path) -> str:
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            fh.seek(max(0, size - _TAIL_BYTES))
            blob = fh.read(_TAIL_BYTES)
    except OSError:
        logger.warning("transcript %s unreadable; keeping the registry name", path)
        return ""

    if size > _TAIL_BYTES:
        blob = blob.partition(b"\n")[2]

    end = len(blob)
    while (hit := blob.rfind(_AGENT_NAME_MARKER, 0, end)) != -1:
        line_start = blob.rfind(b"\n", 0, hit) + 1
        line_end = blob.find(b"\n", hit)
        if line_end == -1:
            line_end = len(blob)
        name = _agent_name_of(blob[line_start:line_end])
        if name:
            return name
        end = line_start
    return ""


def _agent_name_of(raw: bytes) -> str:
    event = parse_json_object(raw)
    if event is None or event.get("type") != "agent-name":
        return ""
    name = event.get("agentName")
    return name.strip() if isinstance(name, str) else ""


def _renamed_label(projects_dir: Path, state_dir: Path, cwd: str, session_id: str) -> str | None:
    flag = _rename_flags_dir(state_dir) / session_id
    flagged = flag.exists()
    if flagged:
        _RENAME_CACHE.pop(session_id, None)

    cached = _RENAME_CACHE.get(session_id)
    if cached is not None:
        return cached or None

    path = projects_dir / _project_slug(cwd) / f"{session_id}.jsonl"
    label = _last_agent_name(path)

    # The event may not be written yet, so keep the flag and cache no miss.
    if flagged and not label and _is_fresh(flag):
        return None

    _clear_rename_flag(flag)

    # Cache by session, not mtime: the transcript grows on every message.
    _RENAME_CACHE[session_id] = label
    return label or None


def _rename_flags_dir(state_dir: Path) -> Path:
    return state_dir.parent / "renamed"


_SAID_MAX_BYTES = 4096


def _read_said(state_dir: Path, session_id: str) -> str | None:
    raw = read_regular(_said_dir(state_dir) / session_id, _SAID_MAX_BYTES)
    if raw is None:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return nonempty_str(text)


def recheck_seconds(state_dir: Path = STATE_DIR) -> float | None:
    try:
        flags = list(_rename_flags_dir(state_dir).iterdir())
    except OSError:
        return None
    return _RENAME_RECHECK_SECONDS if any(map(_is_fresh, flags)) else None


def _is_fresh(flag: Path) -> bool:
    try:
        age = time.time() - flag.stat().st_mtime
    except OSError:
        return False
    return age < _RENAME_FLAG_GRACE_SECONDS


def _clear_rename_flag(flag: Path) -> None:
    try:
        flag.unlink()
    except FileNotFoundError:
        return
    except OSError:
        logger.warning("rename flag %s could not be removed; re-reading the name", flag)


def _read_hook_state(state_dir: Path, session_id: str) -> HookState | None:
    paths = [
        state_dir / f"{session_id}.json",
        *subagent_files(_subagents_dir(state_dir), session_id),
    ]
    return shown_state(
        (hook for path in paths if (hook := _read_hook_file(path)) is not None),
        waits=lambda hook: (
            hook.state is AgentState.ATTENTION
            and hook.reason in (None, AttentionReason.PERMISSION)
        ),
        changed_at=lambda hook: hook.changed_at,
    )


def _read_hook_file(path: Path) -> HookState | None:
    raw = read_regular(path, STATE_MAX_BYTES)
    if raw is None:
        return None
    data = parse_json_object(raw) or {}
    try:
        state = AgentState(data["state"])
    except (ValueError, KeyError, TypeError):
        return HookState(AgentState.IDLE)
    return parse_hook_state(data, state, enum_value(AttentionReason, data.get("reason")))


_HOST_SESSION_ID = re.compile(r"local_[A-Za-z0-9-]{1,64}")


def _host_session_id(data: dict[str, Any]) -> str | None:
    value = data.get("hostSessionId")
    if isinstance(value, str) and _HOST_SESSION_ID.fullmatch(value):
        return value
    return None


class _Registry(NamedTuple):
    pid: int
    sid: str
    entrypoint: str
    cwd: str
    name: str
    name_source: object


def _read_registry(data: dict[str, Any]) -> _Registry | None:
    try:
        raw_pid = data["pid"]
        pid = int(raw_pid)
        sid = data["sessionId"]
        entrypoint = data["entrypoint"]
        cwd = data["cwd"]
        name = data.get("name", "")
        name_source = data.get("nameSource")
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if isinstance(raw_pid, bool):
        return None
    # The id names a state file, so only a safe shape may reach the path.
    if not isinstance(sid, str) or not SESSION_ID.fullmatch(sid):
        return None
    # os.kill(0, 0) signals the process group, so pid 0 would never die.
    if pid <= 0:
        return None
    if not isinstance(entrypoint, str) or not entrypoint:
        return None
    if not isinstance(cwd, str) or not cwd:
        return None
    if not isinstance(name, str):
        name = ""
    if entrypoint in _EXCLUDED_ENTRYPOINTS or not pid_alive(pid):
        return None
    return _Registry(pid, sid, entrypoint, cwd, name, name_source)


def _last_active(data: dict[str, Any]) -> float:
    return finite_float(data.get("updatedAt")) or finite_float(data.get("startedAt"))


def _session_label(
    registry: _Registry, repo: Repository, state_dir: Path, projects_dir: Path
) -> tuple[str | None, str]:
    if registry.name_source != "derived":
        return None, registry.name
    recalled = _renamed_label(projects_dir, state_dir, registry.cwd, registry.sid)
    if recalled is not None:
        return None, recalled
    _, dash, suffix = registry.name.rpartition("-")
    if not dash:
        return None, registry.name
    return repo.name if repo.folder else Path(registry.cwd).name, suffix


def _parse_entry(path: Path, state_dir: Path, projects_dir: Path) -> AgentSession | None:
    raw = read_regular(path, STATE_MAX_BYTES)
    data = parse_json_object(raw) if raw is not None else None
    if data is None:
        return None
    registry = _read_registry(data)
    if registry is None:
        return None
    sid, cwd = registry.sid, registry.cwd
    hook = _read_hook_state(state_dir, sid)
    if hook is None:
        return None
    started_at = finite_float(data.get("startedAt")) / 1000.0
    repo = repository(cwd)
    project, label = _session_label(registry, repo, state_dir, projects_dir)
    return AgentSession(
        agent=Agent.CLAUDE,
        session_id=sid,
        pid=registry.pid,
        surface=Surface.APP if registry.entrypoint in _APP_ENTRYPOINTS else Surface.CLI,
        repository=repo,
        project=project,
        label_id=label,
        state=hook.state,
        last_active=_last_active(data),
        reason=hook.reason,
        terminal=hook.terminal,
        iterm_session_id=hook.iterm_session_id,
        terminal_app=hook.terminal_app,
        folder=window_folder(hook.terminal_app, cwd) if hook.terminal == "vscode" else None,
        tty=terminal_tty(registry.pid, started_at) if hook.terminal == "Apple_Terminal" else None,
        changed_at=hook.changed_at,
        host_session_id=_host_session_id(data),
        started_at=started_at,
        said=_read_said(state_dir, sid),
        ask=hook.ask,
        ask_kind=hook.ask_kind,
        ask_mode=hook.ask_mode,
        dismissed=dismissed.is_dismissed(marks_dir(state_dir), sid),
    )


def dismissal(session_id: str, state_dir: Path = STATE_DIR) -> dismissed.Dismissal:
    def read_shown() -> dismissed.Shown | None:
        hook = _read_hook_state(state_dir, session_id)
        return None if hook is None else (hook.state, hook.reason, hook.changed_at)

    return dismissed.Dismissal(marks_dir(state_dir), session_id, read_shown)


def _spawned_from(records_dir: Path, host_session_id: str) -> str | None:
    key = (records_dir, host_session_id)
    if key in _SPAWNED_FROM_CACHE:
        return _SPAWNED_FROM_CACHE[key]
    try:
        path = next(records_dir.glob(f"*/*/{host_session_id}.json"), None)
    except OSError:
        return None
    if path is None:
        return None
    raw = read_regular(path, RECORD_MAX_BYTES)
    if raw is None:
        return None
    record = parse_json_object(raw)
    spawned = record.get("spawnedFrom") if isinstance(record, dict) else None
    spawner = spawned.get("sessionId") if isinstance(spawned, dict) else None
    parent = spawner if isinstance(spawner, str) and _HOST_SESSION_ID.fullmatch(spawner) else None
    while len(_SPAWNED_FROM_CACHE) >= _SPAWNED_FROM_CACHE_MAX:
        _SPAWNED_FROM_CACHE.pop(next(iter(_SPAWNED_FROM_CACHE)))
    _SPAWNED_FROM_CACHE[key] = parent
    return parent


def _oldest_open_ancestor(
    records_dir: Path, host_session_id: str, open_sessions: dict[str, str]
) -> str | None:
    oldest: str | None = None
    seen = {host_session_id}
    current = _spawned_from(records_dir, host_session_id)
    while current is not None:
        if current in seen:
            return None
        seen.add(current)
        if current in open_sessions:
            oldest = open_sessions[current]
        current = _spawned_from(records_dir, current)
    return oldest


def list_sessions(
    registry_dir: Path = REGISTRY_DIR,
    state_dir: Path = STATE_DIR,
    projects_dir: Path = PROJECTS_DIR,
    records_dir: Path = RECORDS_DIR,
) -> tuple[AgentSession, ...]:
    try:
        files = list(registry_dir.glob("*.json"))
    except OSError:
        return ()
    infos = [info for f in files if (info := _parse_entry(f, state_dir, projects_dir)) is not None]
    listed = {s.session_id for s in infos}
    for sid in [sid for sid in _RENAME_CACHE if sid not in listed][:-_UNLISTED_NAMES]:
        del _RENAME_CACHE[sid]
    open_sessions = {
        s.host_session_id: s.session_id for s in infos if s.host_session_id and not s.dismissed
    }
    infos = [
        replace(s, parent=_oldest_open_ancestor(records_dir, s.host_session_id, open_sessions))
        if s.host_session_id
        else s
        for s in infos
    ]
    infos.sort(key=lambda s: s.last_active, reverse=True)
    return tuple(infos)
