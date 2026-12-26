import threading
from subprocess import CompletedProcess, TimeoutExpired
from typing import Any
from unittest.mock import patch

import pytest

import deckmate.tracker.board
from deckmate.deck import actions
from deckmate.deck.actions import dispatch
from deckmate.deck.keys import State
from deckmate.state import Mode, Surface
from deckmate.tracker.board import BoardEntry

from ..conftest import FakeClock, make_entry, on_keys

_WINDOW = actions._DOUBLE_PRESS_SECONDS
_BEYOND = _WINDOW * 2


@pytest.fixture(autouse=True)
def _quiet_double_press() -> None:
    actions._LAST_PRESS.clear()
    actions._PENDING_OPEN.clear()


def _ok(argv: list[str]) -> CompletedProcess[str]:
    return CompletedProcess(argv, returncode=0, stdout="", stderr="")


_CLAUDE_LINK = "claude://code/continue?session=local_ab12"
_ITERM_LINK = "iterm2:reveal?sessionid=6F3C-AA"


def _linked(sid: str, surface: Surface = Surface.APP, **fields: object) -> BoardEntry:
    url = _CLAUDE_LINK if surface is Surface.APP else _ITERM_LINK
    return make_entry(sid, surface=surface, open=deckmate.tracker.board.OpenUrl(url), **fields)


class _Dismissed:
    def __init__(self) -> None:
        self.entries: list[BoardEntry] = []

    def __call__(self, entry: BoardEntry) -> None:
        self.entries.append(entry)


def test_claude_board_press_empty_slot_is_inert(clock: FakeClock) -> None:
    board = State(mode=Mode.CLAUDE, keys=on_keys(make_entry("a1", surface=Surface.APP)))
    with patch("deckmate.deck.actions.subprocess.run") as run:
        dispatch(board, 5, clock=clock)
        clock.advance(_WINDOW)
        run.assert_not_called()


@pytest.mark.parametrize(
    "error",
    [
        CompletedProcess(["open"], 1, "", "no handler"),
        FileNotFoundError("open"),
        TimeoutExpired("open", 10.0),
    ],
    ids=["exit-1", "missing-binary", "timeout"],
)
def test_a_failed_open_does_not_stop_the_next_press(clock: FakeClock, error: object) -> None:
    board = State(mode=Mode.CLAUDE, keys=on_keys(_linked("a1")))
    effect: dict[str, Any] = (
        {"return_value": error} if isinstance(error, CompletedProcess) else {"side_effect": error}
    )
    with patch("deckmate.deck.actions.subprocess.run", **effect) as run:
        dispatch(board, 0, clock=clock)
        clock.advance(_BEYOND)
        dispatch(board, 0, clock=clock)
        clock.advance(_WINDOW)
        assert run.call_count == 2


def test_a_third_press_after_a_dismiss_starts_a_new_pair(clock: FakeClock) -> None:
    entry = _linked("a1", changed_at=100.0)
    board = State(mode=Mode.CLAUDE, keys=on_keys(entry))
    dismissed = _Dismissed()
    with patch("deckmate.deck.actions.subprocess.run", return_value=_ok(["open"])) as run:
        for _ in range(3):
            dispatch(board, 0, dismiss=dismissed, clock=clock)
        clock.advance(_WINDOW)
        assert dismissed.entries == [entry]
        run.assert_called_once()
        assert run.call_args.args[0] == ["open", _CLAUDE_LINK]


def test_a_fourth_press_completes_the_new_pair(clock: FakeClock) -> None:
    entry = _linked("a1", changed_at=100.0)
    board = State(mode=Mode.CLAUDE, keys=on_keys(entry))
    dismissed = _Dismissed()
    with patch("deckmate.deck.actions.subprocess.run") as run:
        for _ in range(4):
            dispatch(board, 0, dismiss=dismissed, clock=clock)
        clock.advance(_WINDOW)
        assert dismissed.entries == [entry, entry]
        run.assert_not_called()


def test_double_press_without_a_dismiss_does_nothing(clock: FakeClock) -> None:
    board = State(mode=Mode.CLAUDE, keys=on_keys(_linked("a1")))
    with patch("deckmate.deck.actions.subprocess.run") as run:
        dispatch(board, 0, clock=clock)
        dispatch(board, 0, clock=clock)
        clock.advance(_WINDOW)
        run.assert_not_called()


def test_two_slow_presses_open_twice_and_dismiss_nothing(clock: FakeClock) -> None:
    board = State(mode=Mode.CLAUDE, keys=on_keys(_linked("a1")))
    dismissed = _Dismissed()
    with patch("deckmate.deck.actions.subprocess.run", return_value=_ok(["open"])) as run:
        dispatch(board, 0, dismiss=dismissed, clock=clock)
        clock.advance(_BEYOND)
        dispatch(board, 0, dismiss=dismissed, clock=clock)
        clock.advance(_BEYOND)
        assert dismissed.entries == []
        assert run.call_count == 2


def test_double_press_on_different_keys_is_two_single_presses(clock: FakeClock) -> None:
    board = State(mode=Mode.CLAUDE, keys=on_keys(_linked("a1"), _linked("c1", Surface.CLI)))
    dismissed = _Dismissed()
    with patch("deckmate.deck.actions.subprocess.run", return_value=_ok(["open"])) as run:
        dispatch(board, 0, dismiss=dismissed, clock=clock)
        dispatch(board, 1, dismiss=dismissed, clock=clock)
        clock.advance(_WINDOW)
        assert dismissed.entries == []
        assert sorted(call.args[0] for call in run.call_args_list) == [
            ["open", _CLAUDE_LINK],
            ["open", _ITERM_LINK],
        ]


def test_single_press_opens_only_after_the_double_press_window(clock: FakeClock) -> None:
    board = State(mode=Mode.CLAUDE, keys=on_keys(_linked("a1")))
    with patch("deckmate.deck.actions.subprocess.run", return_value=_ok(["open"])) as run:
        dispatch(board, 0, dismiss=_Dismissed(), clock=clock)
        clock.advance(_WINDOW - 0.01)
        run.assert_not_called()
        clock.advance(0.01)
        run.assert_called_once()
        assert run.call_args.args[0] == ["open", _CLAUDE_LINK]


def test_dispatch_home_launchers_run_open(clock: FakeClock) -> None:
    expected = {
        0: ["open", "-a", "Music"],
        2: ["open", "-a", "Safari"],
        3: ["open", "-a", "Finder"],
        4: ["open", "-a", "Terminal"],
        5: ["open", "-a", "Claude"],
    }
    home = State(mode=Mode.HOME)
    for key, argv in expected.items():
        with patch("deckmate.deck.actions.subprocess.run", return_value=_ok(argv)) as run:
            dispatch(home, key, clock=clock)
            clock.advance(0.0)
            run.assert_called_once()
            assert run.call_args.args[0] == argv


def test_media_key_runs_playpause(clock: FakeClock) -> None:
    with patch("deckmate.deck.actions.subprocess.run", return_value=_ok(["osascript"])) as run:
        dispatch(State(mode=Mode.HOME), 1, clock=clock)
        clock.advance(0.0)
        run.assert_called_once()
        assert "playpause" in " ".join(run.call_args.args[0])


@pytest.mark.parametrize(
    ("stderr", "named"),
    [
        ("execution error: Not authorized to send Apple events to Music. (-1743)", True),
        ("execution error: Music got an error: Application isn't running. (-600)", False),
    ],
)
def test_a_refused_permission_names_the_setting_in_the_log(
    caplog: pytest.LogCaptureFixture, clock: FakeClock, stderr: str, named: bool
) -> None:
    failed = CompletedProcess(["osascript"], 1, "", stderr)
    with patch("deckmate.deck.actions.subprocess.run", return_value=failed):
        dispatch(State(mode=Mode.HOME), 1, clock=clock)
        clock.advance(0.0)
    assert stderr in caplog.text
    assert ("Privacy & Security > Automation" in caplog.text) is named


@pytest.mark.parametrize("key", [0, 1], ids=["launch", "media"])
@pytest.mark.parametrize(
    "error",
    [
        CompletedProcess(["open"], 1, "", "No app"),
        FileNotFoundError("open"),
        TimeoutExpired("open", 10.0),
    ],
    ids=["exit-1", "missing-binary", "timeout"],
)
def test_a_failed_home_press_does_not_stop_the_next_press(
    clock: FakeClock, key: int, error: object
) -> None:
    effect: dict[str, Any] = (
        {"return_value": error} if isinstance(error, CompletedProcess) else {"side_effect": error}
    )
    with patch("deckmate.deck.actions.subprocess.run", **effect) as run:
        dispatch(State(mode=Mode.HOME), key, clock=clock)
        clock.advance(0.0)
        dispatch(State(mode=Mode.HOME), key, clock=clock)
        clock.advance(0.0)
        assert run.call_count == 2


def test_an_app_that_opens_slowly_blocks_no_other_key() -> None:
    second_ran, first_done = threading.Event(), threading.Event()
    overlapped: list[bool] = []

    def run(argv: list[str], **_kwargs: object) -> CompletedProcess[str]:
        if argv == ["open", "-a", "Music"]:
            overlapped.append(second_ran.wait(1.0))
            first_done.set()
        else:
            second_ran.set()
        return _ok(argv)

    with patch("deckmate.deck.actions.subprocess.run", side_effect=run):
        dispatch(State(mode=Mode.HOME), 0)
        dispatch(State(mode=Mode.HOME), 2)
        assert first_done.wait(5.0)
    assert overlapped == [True]
