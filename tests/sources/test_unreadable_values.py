from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from deckmate.deck import style
from deckmate.sources.agents import claude, codex
from deckmate.tracker.tracker import board_line, board_snapshot

from ..conftest import write_transcript

NESTED = "[" * 100_000 + "]" * 100_000


@pytest.fixture
def folders(tmp_path: Path) -> tuple[Path, Path, Path]:
    registry, state, projects = tmp_path / "reg", tmp_path / "state", tmp_path / "projects"
    for folder in (registry, state, projects):
        folder.mkdir()
    _register(registry, updatedAt=200)
    (state / "chat.json").write_text('{"state": "idle", "ts": 100}')
    return registry, state, projects


def _register(registry: Path, **times: object) -> None:
    entry = {"pid": os.getpid(), "sessionId": "chat", "entrypoint": "cli", "cwd": "/x/deckmate"}
    text = json.dumps(entry | {"name": "deckmate-7c", "nameSource": "derived"} | times)
    (registry / "1.json").write_text(text)


def test_a_line_nested_too_deep_costs_no_name(folders: tuple[Path, Path, Path]) -> None:
    write_transcript(
        folders[2], "/x/deckmate", "chat", {"type": "agent-name", "agentName": "mine"}
    )
    transcript = next(folders[2].glob("*/chat.jsonl"))
    with transcript.open("a") as lines:
        lines.write('{"agent-name": ' + NESTED + "}\n")

    (session,) = claude.list_sessions(*folders)

    assert session.label_id == "mine"


@pytest.mark.parametrize("bad", [float("inf"), float("nan"), 10**400, "soon", [1], True])
def test_a_bad_time_falls_back_to_the_start_time(
    folders: tuple[Path, Path, Path], bad: object
) -> None:
    _register(folders[0], updatedAt=bad, startedAt=5000)

    (entry,) = board_snapshot(claude.list_sessions(*folders))["sessions"]

    assert entry["active_at"] == 5.0


def test_a_huge_codex_time_leaves_the_board_valid_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(codex._metadata, "get", lambda _: {})
    state = {"session_id": "chat", "pid": os.getpid(), "state": "idle", "terminal": "x"}
    (tmp_path / "chat.json").write_text(json.dumps(state | {"ts": 1e308}))

    line = board_line(board_snapshot(codex.list_sessions(tmp_path)))

    assert b"Infinity" not in line
    assert json.loads(line)["sessions"][0]["active_at"] is None


@pytest.mark.parametrize("key", ["ts", "started_at"])
@pytest.mark.parametrize("bad", [float("inf"), 10**400, "soon", None])
def test_a_bad_codex_time_costs_only_that_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str, bad: object
) -> None:
    monkeypatch.setattr(codex._metadata, "get", lambda _: {})
    state = {"session_id": "chat", "pid": os.getpid(), "state": "idle", "terminal": "x"}
    (tmp_path / "chat.json").write_text(json.dumps(state | {key: bad}))

    (entry,) = board_snapshot(codex.list_sessions(tmp_path))["sessions"]

    assert (entry["id"], entry["started_at"]) == ("codex-chat", None)


def test_a_style_file_nested_too_deep_is_not_used(tmp_path: Path) -> None:
    user = tmp_path / "style.json"
    user.write_text(NESTED)

    bundled = style.resolve_style(style.STYLE_PATH, tmp_path / "no-user-style.json")
    assert style.resolve_style(style.STYLE_PATH, user) == bundled
