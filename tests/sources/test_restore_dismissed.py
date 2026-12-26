from __future__ import annotations

import asyncio
import json
import os
import socket
from pathlib import Path
from typing import Any

import pytest

from deckmate.sources import dismissed
from deckmate.sources.agents import codex
from deckmate.state import Agent, AgentState, AttentionReason
from deckmate.tracker.tracker import Tracker, board_snapshot
from hooks.codex import record_event

from ..conftest import FakeSource, dismiss_codex, make_session


def test_the_board_counts_the_hidden_sessions() -> None:
    board = board_snapshot((make_session("a", dismissed=True), make_session("b")))

    assert board["dismissed"] == 1


def test_restore_removes_marks_and_nothing_else(tmp_path: Path) -> None:
    dismissed.restore(tmp_path / "never")
    for name in ("a", "b", ".DS_Store"):
        (tmp_path / name).touch()

    dismissed.restore(tmp_path)

    assert [path.name for path in tmp_path.iterdir()] == [".DS_Store"]


def test_a_front_end_hides_a_session_and_brings_it_back(
    tmp_path: Path, socket_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TERM_PROGRAM", "Apple_Terminal")
    monkeypatch.setattr(codex._metadata, "get", lambda _: {})
    record_event({"session_id": "chat", "hook_event_name": "Stop", "cwd": "/x/y"}, tmp_path)

    def dismiss(
        agent: Agent,
        session_id: str,
        state: AgentState,
        reason: AttentionReason | None,
        changed_at: float | None,
    ) -> bool:
        return dismiss_codex(session_id, state, reason, tmp_path, changed_at)

    async def scenario() -> list[tuple[int, int]]:
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        path = socket_root / "t.sock"
        listener.bind(os.fspath(path))
        listener.listen()
        stop = asyncio.Event()
        source = FakeSource(
            list_sessions=lambda: codex.list_sessions(tmp_path),
            WATCH_DIRS=(tmp_path, tmp_path / "dismissed"),
            dismiss=dismiss,
            restore=lambda: dismissed.restore(codex.marks_dir(tmp_path)),
        )
        tracker = asyncio.create_task(
            Tracker(source, debounce_seconds=0.01).serve(
                stop, listener=listener, idle_exit_seconds=30, max_unread_bytes=65536
            )
        )
        reader, writer = await asyncio.open_unix_connection(path)
        writer.write(b"lease\n")

        async def board() -> dict[str, Any]:
            line = await asyncio.wait_for(reader.readline(), 10)
            decoded: dict[str, Any] = json.loads(line)
            return decoded

        boards = [await board()]
        (entry,) = boards[0]["sessions"]
        writer.write(f"dismiss {entry['id']} {entry['changed_at']!r}\n".encode())
        boards.append(await board())
        writer.write(b"restore now\n")
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(reader.readline(), 0.5)
        writer.write(b"restore\n")
        boards.append(await board())
        writer.close()
        stop.set()
        await tracker
        listener.close()
        return [(len(b["sessions"]), b["dismissed"]) for b in boards]

    assert asyncio.run(scenario()) == [(1, 0), (0, 1), (1, 0)]
