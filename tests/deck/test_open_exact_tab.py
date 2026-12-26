from __future__ import annotations

import json
import os
import pty
import signal
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from subprocess import CompletedProcess
from typing import Any
from unittest.mock import patch

import pytest

from deckmate.deck import actions
from deckmate.deck.actions import dispatch
from deckmate.deck.keys import State
from deckmate.sources.agents import claude, codex
from deckmate.sources.editor import window_folder
from deckmate.sources.session import AgentSession
from deckmate.sources.terminal import terminal_tty
from deckmate.state import Mode, Surface
from deckmate.tracker import board
from deckmate.tracker.board import parse_board_line
from deckmate.tracker.tracker import board_line, board_snapshot

from ..conftest import FakeClock, make_session, on_keys

_TERMINAL: dict[str, Any] = {"terminal": "Apple_Terminal", "terminal_app": "com.apple.Terminal"}
_CURSOR: dict[str, Any] = {"terminal": "vscode", "terminal_app": "com.todesktop.230313mzl4w4u92"}


@pytest.fixture(autouse=True)
def _no_earlier_press() -> None:
    actions._LAST_PRESS.clear()
    actions._PENDING_OPEN.clear()


def _commands(session: AgentSession, clock: FakeClock) -> list[list[str]]:
    entries = parse_board_line(board_line(board_snapshot((session,))))
    assert entries is not None
    with patch(
        "deckmate.deck.actions.subprocess.run", return_value=CompletedProcess([], 0, "", "")
    ) as run:
        dispatch(State(mode=Mode.CLAUDE, keys=on_keys(*entries)), 0, clock=clock)
        clock.advance(actions._DOUBLE_PRESS_SECONDS)
    return [call.args[0] for call in run.call_args_list]


def test_an_editor_opens_its_windows_folder(clock: FakeClock, tmp_path: Path) -> None:
    session = make_session("s1", folder=str(tmp_path), **_CURSOR)
    assert _commands(session, clock) == [["open", "-b", _CURSOR["terminal_app"], str(tmp_path)]]


def test_an_editor_opens_alone_when_the_folder_is_gone(clock: FakeClock, tmp_path: Path) -> None:
    session = make_session("s1", folder=str(tmp_path / "gone"), **_CURSOR)
    assert _commands(session, clock) == [["open", "-b", _CURSOR["terminal_app"]]]


def test_terminal_opens_before_its_tab_is_selected(clock: FakeClock) -> None:
    session = make_session("s1", tty="/dev/ttys003", **_TERMINAL)
    first, second = _commands(session, clock)
    assert first == ["open", "-b", "com.apple.Terminal"]
    assert [second[0], Path(second[1]).name, *second[2:]] == [
        "osascript",
        "select_terminal_tab.applescript",
        "/dev/ttys003",
    ]
    assert Path(second[1]).is_file()


def test_a_desktop_session_names_no_place() -> None:
    session = make_session(
        "s1", surface=Surface.APP, folder="/tmp", tty="/dev/ttys003", terminal="vscode"
    )
    assert board_snapshot((session,))["sessions"][0]["place"] is None


@pytest.mark.parametrize(
    "place",
    [
        {"folder": "-a"},
        {"folder": "/tmp\0"},
        {"folder": 1},
        {"tty": "/dev/ttys003 x"},
        {"tty": "/dev/disk0"},
        "/tmp",
        None,
    ],
)
def test_an_unusable_place_still_opens_the_app(place: object) -> None:
    app = board.OpenApp("com.apple.Terminal")
    assert board._placed(app, place) == app


def test_a_place_never_changes_a_link() -> None:
    link = board.OpenUrl("claude://x")
    assert board._placed(link, {"folder": "/tmp"}) == link


@pytest.fixture
def terminal_child() -> Iterator[tuple[int, str]]:
    pid, master = pty.fork()
    if pid == 0:
        os.write(1, os.ttyname(0).encode() + b"\n")
        time.sleep(30)
        os._exit(0)
    device = os.read(master, 100).decode().strip()
    yield pid, device
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)
    os.close(master)


def test_the_tty_of_a_process_is_read(terminal_child: tuple[int, str]) -> None:
    pid, device = terminal_child
    assert terminal_tty(pid, 1.0) == device
    assert terminal_tty(2**22, 1.0) is None


def test_the_tty_is_asked_again_when_ps_gave_no_answer() -> None:
    answers = [subprocess.TimeoutExpired("ps", 2), CompletedProcess([], 0, "ttys007\n", "")]
    with patch("deckmate.sources.terminal.subprocess.run", side_effect=answers) as run:
        found = [terminal_tty(2**22 + 1, 1.0) for _ in range(3)]
    assert found == [None, "/dev/ttys007", "/dev/ttys007"]
    assert run.call_count == 2


def _editor_state(home: Path, name: str, state: object) -> None:
    path = home / "Library/Application Support" / name / "User/globalStorage/storage.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(state if isinstance(state, str) else json.dumps(state))


def _windows(*uris: object) -> dict[str, Any]:
    return {"backupWorkspaces": {"folders": [{"folderUri": uri} for uri in uris]}}


@pytest.mark.parametrize(
    ("cwd", "folder"),
    [
        ("/x/my repo", "/x/my repo"),
        ("/x/my repo/src/a", "/x/my repo/src"),
        ("/x/my repo-2", None),
        ("/x", None),
        ("/y/cloned", None),
    ],
)
def test_the_window_that_holds_the_session_is_found(
    cwd: str, folder: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    uris = ("file:///x/my%20repo", "file:///x/my%20repo/src", "vscode-remote://host/y/cloned", 1)
    _editor_state(tmp_path, "Code", _windows(*uris))
    assert window_folder("com.microsoft.VSCode", cwd) == folder
    assert window_folder(None, cwd) == folder
    assert window_folder(_CURSOR["terminal_app"], cwd) is None
    assert window_folder("com.example.editor", cwd) is None


def test_a_newly_opened_window_is_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    _editor_state(tmp_path, "Cursor", _windows())
    assert window_folder(_CURSOR["terminal_app"], "/x/repo") is None
    _editor_state(tmp_path, "Cursor", _windows("file:///x/repo"))
    assert window_folder(_CURSOR["terminal_app"], "/x/repo") == "/x/repo"


@pytest.mark.parametrize(
    "state",
    [
        "no json",
        [],
        {},
        {"backupWorkspaces": 1},
        {"backupWorkspaces": {"folders": 1}},
        {"backupWorkspaces": {"folders": ["file:///x"]}},
        _windows("file:///x/\ud800"),
    ],
)
def test_an_editor_state_not_understood_names_no_folder(
    state: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    _editor_state(tmp_path, "Code", state)
    assert window_folder(None, "/x/\ud800/repo") is None


@pytest.mark.parametrize("terminal", ["Apple_Terminal", "vscode", "ghostty"])
@pytest.mark.parametrize("agent", ["claude", "codex"])
def test_both_readers_name_the_folder_and_the_tab(
    agent: str, terminal: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = {"claude": claude, "codex": codex}[agent]
    monkeypatch.setattr(source, "terminal_tty", lambda pid, _: f"tty of {pid}")
    monkeypatch.setattr(source, "window_folder", lambda app, cwd: f"{app} at {cwd}")
    state = {"state": "idle", "ts": time.time(), "terminal": terminal, "terminal_app": "a.b"}
    if agent == "claude":
        entry = {"pid": os.getpid(), "sessionId": "s1", "entrypoint": "cli", "cwd": "/x/repo"}
        (tmp_path / "registry").mkdir()
        (tmp_path / "registry" / "1.json").write_text(json.dumps(entry))
        (tmp_path / "s1.json").write_text(json.dumps(state))
        (session,) = claude.list_sessions(tmp_path / "registry", tmp_path, tmp_path / "none")
    else:
        monkeypatch.setattr(codex._metadata, "get", lambda _: {})
        record = state | {"session_id": "s1", "pid": os.getpid(), "cwd": "/x/repo"}
        (tmp_path / "s1.json").write_text(json.dumps(record))
        (session,) = codex.list_sessions(tmp_path)

    expected = {
        "Apple_Terminal": (None, f"tty of {os.getpid()}"),
        "vscode": ("a.b at /x/repo", None),
        "ghostty": (None, None),
    }
    assert (session.folder, session.tty) == expected[terminal]
