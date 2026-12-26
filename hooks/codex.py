from __future__ import annotations

import json
import os
import shlex
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

try:
    from deckmate import identity
    from deckmate.sources.safe_read import STATE_MAX_BYTES, parse_json_object, read_regular
    from deckmate.sources.session import ASK_MAX_CHARS, SESSION_ID
    from deckmate.sources.subagents import subagent_files
except ImportError:
    # A failing hook blocks the tool call in Codex.
    if __name__ == "__main__":
        sys.exit(0)
    raise

STATE_DIR = identity.STATE_ROOT / "codex"
EVENTS = {
    "SessionStart": ("idle", None),
    "UserPromptSubmit": ("working", None),
    "PreToolUse": ("working", None),
    "PostToolUse": ("working", None),
    "PermissionRequest": ("attention", "permission"),
    "Stop": ("attention", "done"),
    "Interrupt": ("idle", None),
}
HOOKED_EVENTS = (*EVENTS, "SubagentStop", "SessionEnd")

QUESTION_TOOL = "request_user_input"

ROLLOUT_SCAN_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class RolloutTurn:
    plans: bool
    proposes: bool


def rollout_turn(transcript_path: object) -> RolloutTurn:
    if not isinstance(transcript_path, str) or not transcript_path:
        return RolloutTurn(plans=False, proposes=False)
    proposes = False
    try:
        with open(transcript_path, "rb") as rollout:
            end = rollout.seek(0, os.SEEK_END)
            start = end
            partial = b""
            while start > 0 and end - start < ROLLOUT_SCAN_BYTES:
                step = min(_CHUNK, start)
                start -= step
                rollout.seek(start)
                lines = (rollout.read(step) + partial).split(b"\n")
                partial = lines.pop(0) if start > 0 else b""
                for line in reversed(lines):
                    mode = _turn_mode(line)
                    if mode is not None:
                        return RolloutTurn(plans=mode == "plan", proposes=proposes)
                    proposes = proposes or _line_proposes(line)
    except OSError:
        pass
    return RolloutTurn(plans=False, proposes=False)


_CHUNK = 64 * 1024


def _turn_mode(line: bytes) -> str | None:
    # Parsing is about 12 times slower, so skip lines that cannot match.
    if b'"turn_context"' not in line:
        return None
    try:
        item = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(item, dict) or item.get("type") != "turn_context":
        return None
    payload = item.get("payload")
    collaboration = payload.get("collaboration_mode") if isinstance(payload, dict) else None
    mode = collaboration.get("mode") if isinstance(collaboration, dict) else None
    return mode if isinstance(mode, str) else ""


def _line_proposes(line: bytes) -> bool:
    if b"<proposed_plan>" not in line and b'"Plan"' not in line:
        return False
    try:
        item = json.loads(line)
    except (ValueError, RecursionError):
        return False
    payload = item.get("payload") if isinstance(item, dict) else None
    if not isinstance(payload, dict):
        return False
    if item.get("type") == "event_msg" and payload.get("type") == "item_completed":
        done = payload.get("item")
        return isinstance(done, dict) and done.get("type") == "Plan"
    if item.get("type") != "response_item" or payload.get("type") != "message":
        return False
    if payload.get("role") != "assistant" or not isinstance(payload.get("content"), list):
        return False
    texts = [
        part.get("text")
        for part in payload["content"]
        if isinstance(part, dict) and part.get("type") == "output_text"
    ]
    return any(proposes_plan(text) for text in texts)


def proposes_plan(message: object) -> bool:
    if not isinstance(message, str):
        return False
    return any(line.strip() == "<proposed_plan>" for line in message.splitlines())


def attention_look(event: str, payload: dict[str, Any], planning: bool) -> dict[str, str] | None:
    if event == "PermissionRequest":
        return {"kind": "permission", "mode": "planning" if planning else "doing"}
    if event == "PreToolUse" and payload.get("tool_name") == QUESTION_TOOL:
        return {"kind": "question", "mode": "planning"}
    return None


class _Resolved(NamedTuple):
    state: str
    reason: str | None
    look: dict[str, str] | None
    proposal: bool


def _resolve_look(event: str, payload: dict[str, Any]) -> _Resolved:
    state, reason = EVENTS[event]
    # Codex reports permission_mode "default" even in /plan.
    reads_rollout = state == "working" or event in ("PermissionRequest", "Stop")
    turn = (
        rollout_turn(payload.get("transcript_path"))
        if reads_rollout
        else RolloutTurn(plans=False, proposes=False)
    )
    planning = (state == "working" or event == "PermissionRequest") and (
        payload.get("permission_mode") == "plan" or turn.plans
    )
    look = attention_look(event, payload, planning)
    proposal = (
        event == "Stop"
        and turn.plans
        and (proposes_plan(payload.get("last_assistant_message")) or turn.proposes)
    )
    if proposal:
        look = {"kind": "permission", "mode": "planning"}
    if look is not None:
        state, reason = "attention", "permission"
    if state == "working" and planning:
        state = "planning"
    return _Resolved(state, reason, look, proposal)


def _first_question(inputs: object) -> str:
    questions = inputs.get("questions") if isinstance(inputs, dict) else None
    first = questions[0] if isinstance(questions, list) and questions else None
    text = first.get("question") if isinstance(first, dict) else None
    return text if isinstance(text, str) else ""


def _request_text(payload: dict[str, Any]) -> str:
    tool = payload.get("tool_name", "Tool")
    inputs = payload.get("tool_input")
    if tool == QUESTION_TOOL:
        return _first_question(inputs)
    fields = inputs if isinstance(inputs, dict) else {}
    command = fields.get("command")
    if isinstance(command, list):
        command = shlex.join(map(str, command))
    command, reason = (
        " ".join(value.split()) if isinstance(value, str) else ""
        for value in (command, fields.get("description"))
    )
    detail = command or reason
    if not detail:
        return str(tool)
    text = f"{tool}: {detail}"
    both = f"{text} ({reason})"
    return both if command and reason and len(both) <= ASK_MAX_CHARS else text


def _build_record(
    sid: str, payload: dict[str, Any], previous: dict[str, Any], resolved: _Resolved
) -> dict[str, Any]:
    now = time.time()
    data: dict[str, Any] = {
        "session_id": sid,
        "cwd": payload.get("cwd") or previous.get("cwd") or "",
        "state": resolved.state,
        "reason": resolved.reason,
        "ts": now,
        "started_at": previous.get("started_at", now),
        "pid": os.getppid(),
        "terminal": os.environ.get("TERM_PROGRAM"),
        "iterm_session_id": os.environ.get("ITERM_SESSION_ID"),
        "terminal_app": os.environ.get("__CFBundleIdentifier"),  # noqa: SIM112
    }
    if resolved.look is not None:
        data.update(resolved.look)
    if resolved.reason == "permission":
        text = "Implement this plan?" if resolved.proposal else _request_text(payload)
        ask = " ".join(text.split())
        if len(ask) > ASK_MAX_CHARS:
            ask = ask[: ASK_MAX_CHARS - 1] + "…"
        if ask:
            data["ask"] = ask
    return data


def _write_record(state_dir: Path, path: Path, sid: str, data: dict[str, Any]) -> None:
    for folder in (state_dir, path.parent):
        folder.mkdir(exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{sid}-")
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(data, stream)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _forget_subagents(folder: Path, sid: str) -> None:
    for path in subagent_files(folder, sid):
        path.unlink(missing_ok=True)


def record_event(payload: dict[str, Any], state_dir: Path = STATE_DIR) -> None:
    sid, event = payload.get("session_id"), payload.get("hook_event_name")
    if not isinstance(sid, str) or not SESSION_ID.fullmatch(sid):
        return
    if not isinstance(event, str) or event not in HOOKED_EVENTS:
        return
    agent = payload.get("agent_id")
    if not isinstance(agent, str) or not SESSION_ID.fullmatch(agent):
        agent = None
    subagents = state_dir / "subagents"
    folder = subagents if agent else state_dir
    path = folder / (f"{sid}.{agent}.json" if agent else f"{sid}.json")
    if event == "SubagentStop":
        if agent:
            path.unlink(missing_ok=True)
        return
    mark = state_dir / "dismissed" / sid
    if event == "SessionEnd":
        path.unlink(missing_ok=True)
        _forget_subagents(subagents, sid)
        mark.unlink(missing_ok=True)
        return
    raw = read_regular(path, STATE_MAX_BYTES)
    previous = (parse_json_object(raw) if raw is not None else None) or {}
    if event == "SessionStart" and payload.get("source") == "compact" and previous:
        return
    resolved = _resolve_look(event, payload)
    data = _build_record(sid, payload, previous, resolved)
    _write_record(state_dir, path, sid, data)
    if not agent and event in ("SessionStart", "UserPromptSubmit", "Interrupt"):
        _forget_subagents(subagents, sid)
    # Remove the dismiss mark last, or a dismiss can miss this prompt or request.
    if event == "UserPromptSubmit" or resolved.reason == "permission":
        mark.unlink(missing_ok=True)


def main() -> None:
    try:
        payload = parse_json_object(sys.stdin.buffer.read())
        if payload is not None:
            record_event(payload)
    except (OSError, ValueError, TypeError):
        return


if __name__ == "__main__":
    main()
