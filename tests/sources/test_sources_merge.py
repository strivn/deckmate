from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from deckmate.deck.keys import KeyOrder
from deckmate.sources import dismissed, sessions
from deckmate.sources.agents import claude, codex
from deckmate.sources.agents.codex_titles import ThreadMetadata
from deckmate.sources.safe_read import STATE_MAX_BYTES
from deckmate.sources.session import AgentSession
from deckmate.state import Agent, AgentState, Surface
from deckmate.tracker.board import parse_board_line
from deckmate.tracker.tracker import board_line, board_snapshot
from hooks.codex import record_event

from ..conftest import make_session


def _source(agent: Agent, *found: AgentSession, dirs: tuple[Path, ...] = ()) -> Any:
    return SimpleNamespace(AGENT=agent, WATCH_DIRS=dirs, list_sessions=lambda: found)


def _failing_source(agent: Agent, dirs: tuple[Path, ...] = ()) -> Any:
    def boom() -> tuple[AgentSession, ...]:
        raise OSError("registry unreadable")

    return SimpleNamespace(AGENT=agent, WATCH_DIRS=dirs, list_sessions=boom)


def test_merges_and_sorts_by_recency(monkeypatch: pytest.MonkeyPatch) -> None:
    older = make_session("claude-old", last_active=1.0)
    newer = make_session("codex-new", agent=Agent.CODEX, last_active=9.0)
    monkeypatch.setattr(
        sessions,
        "_SOURCES",
        (_source(Agent.CLAUDE, older), _source(Agent.CODEX, newer)),
    )
    out = sessions.list_sessions()
    assert [s.session_id for s in out] == ["codex-new", "claude-old"]


def test_one_failing_source_does_not_kill_the_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    survivor = make_session("alive")
    monkeypatch.setattr(
        sessions,
        "_SOURCES",
        (_failing_source(Agent.CODEX), _source(Agent.CLAUDE, survivor)),
    )
    out = sessions.list_sessions()
    assert [s.session_id for s in out] == ["alive"]


def test_every_source_failing_returns_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        sessions, "_SOURCES", (_failing_source(Agent.CLAUDE), _failing_source(Agent.CODEX))
    )
    assert sessions.list_sessions() == ()


def test_watch_dirs_unions_all_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = Path("/tmp/a"), Path("/tmp/b")
    monkeypatch.setattr(
        sessions,
        "_SOURCES",
        (_source(Agent.CLAUDE, dirs=(a,)), _source(Agent.CODEX, dirs=(b,))),
    )
    union = tuple(d for s in sessions._SOURCES for d in s.WATCH_DIRS)
    assert union == (a, b)


def test_a_dismiss_reaches_its_agents_source_and_a_restore_reaches_every_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def source(agent: Agent) -> Any:
        marks = tmp_path / agent.value
        working = (AgentState.WORKING, None, 1.0)
        return SimpleNamespace(
            AGENT=agent,
            marks_dir=lambda: marks,
            dismissal=lambda sid: dismissed.Dismissal(marks, sid, lambda: working),
        )

    monkeypatch.setattr(sessions, "_SOURCES", (source(Agent.CLAUDE), source(Agent.CODEX)))

    assert sessions.dismiss(Agent.CODEX, "b", AgentState.WORKING, None)
    assert not (tmp_path / Agent.CLAUDE.value).exists()
    assert sessions.dismiss(Agent.CLAUDE, "a", AgentState.WORKING, None)

    sessions.restore()

    assert [list((tmp_path / agent.value).iterdir()) for agent in Agent] == [[], []]


def test_a_dismiss_without_a_working_source_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    def unreadable(_session_id: str) -> dismissed.Dismissal:
        raise OSError("registry unreadable")

    broken = SimpleNamespace(AGENT=Agent.CLAUDE, dismissal=unreadable)
    monkeypatch.setattr(sessions, "_SOURCES", (broken,))

    assert sessions.dismiss(Agent.CLAUDE, "a", AgentState.WORKING, None) is False
    assert sessions.dismiss(Agent.CODEX, "b", AgentState.WORKING, None) is False


def test_what_a_waiting_session_asks_reaches_the_board_from_either_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry, claude_state, codex_state = tmp_path / "reg", tmp_path / "claude", tmp_path / "codex"
    for folder in (registry, claude_state):
        folder.mkdir()
    (registry / "1.json").write_text(
        json.dumps({"pid": os.getpid(), "sessionId": "asks", "entrypoint": "cli", "cwd": "/x/p"})
    )
    asks = {"state": "attention", "reason": "permission", "kind": "question", "mode": "planning"}
    (claude_state / "asks.json").write_text(json.dumps(asks | {"ts": 1}))
    record_event(
        {"session_id": "asks", "hook_event_name": "PreToolUse", "tool_name": "request_user_input"},
        codex_state,
    )
    monkeypatch.setattr(
        codex._metadata, "get", lambda ids: {sid: ThreadMetadata(None, False) for sid in ids}
    )
    found = claude.list_sessions(registry, claude_state, tmp_path / "none", tmp_path / "none")

    board = board_snapshot((*found, *codex.list_sessions(codex_state)))

    assert [entry["status"] for entry in board["sessions"]] == ["plan-question"] * 2


def test_second_agent_flows_through_to_the_board(monkeypatch: pytest.MonkeyPatch) -> None:
    codex = make_session("cx", agent=Agent.CODEX, surface=Surface.CLI)
    monkeypatch.setattr(sessions, "_SOURCES", (_source(Agent.CODEX, codex),))
    out = sessions.list_sessions()
    assert out[0].agent is Agent.CODEX
    entries = parse_board_line(board_line(board_snapshot(out)))
    assert entries is not None
    placed = [entry for entry in KeyOrder().update(entries) if entry is not None]
    assert [entry.session_id for entry in placed] == ["cx"]


def test_listing_survives_one_bad_file_among_good_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry, claude_state, codex_state = tmp_path / "reg", tmp_path / "claude", tmp_path / "codex"
    for folder in (registry, claude_state, codex_state):
        folder.mkdir()
    for pid, sid in [(os.getpid(), "good-claude"), (os.getppid(), "bad-claude")]:
        (registry / f"{pid}.json").write_text(
            json.dumps({"pid": pid, "sessionId": sid, "entrypoint": "cli", "cwd": "/x/p"})
        )
    (claude_state / "good-claude.json").write_text(json.dumps({"state": "working", "ts": 1}))
    (claude_state / "bad-claude.json").write_bytes(b"[" * STATE_MAX_BYTES)
    record_event({"session_id": "good-codex", "hook_event_name": "Stop"}, codex_state)
    (codex_state / "bad-codex.json").write_bytes(b"[" * STATE_MAX_BYTES)
    monkeypatch.setattr(
        codex._metadata, "get", lambda ids: {sid: ThreadMetadata(None, False) for sid in ids}
    )
    projects = tmp_path / "no-projects"
    monkeypatch.setattr(
        sessions,
        "_SOURCES",
        (
            SimpleNamespace(
                AGENT=Agent.CLAUDE,
                WATCH_DIRS=(),
                list_sessions=lambda: claude.list_sessions(
                    registry_dir=registry, state_dir=claude_state, projects_dir=projects
                ),
            ),
            SimpleNamespace(
                AGENT=Agent.CODEX,
                WATCH_DIRS=(),
                list_sessions=lambda: codex.list_sessions(codex_state),
            ),
        ),
    )

    listed = {s.session_id: s.state for s in sessions.list_sessions()}

    assert listed == {
        "good-claude": AgentState.WORKING,
        "bad-claude": AgentState.IDLE,
        "codex-good-codex": AgentState.ATTENTION,
    }
