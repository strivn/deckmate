from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from deckmate.deck import deck_client
from deckmate.deck.deck_client import FIRST_BACKOFF_SECONDS, OUTAGE_SECONDS, TrackerClient
from deckmate.state import Surface
from deckmate.tracker.board import BoardEntry

from ..conftest import FakeClock, make_entry
from ..fake_tracker import (
    FakeTracker,
    board_of,
    desktop_session,
    eventually,
    sessions_ids,
    threads_besides_the_fake,
)

_REACT = 2.0


class Boards:
    def __init__(self) -> None:
        self.calls: list[tuple[BoardEntry, ...] | None] = []
        self._lock = threading.Lock()

    def __call__(self, entries: tuple[BoardEntry, ...] | None) -> None:
        with self._lock:
            self.calls.append(entries)

    def ids(self) -> list[list[str] | None]:
        with self._lock:
            return [None if board is None else sessions_ids(board) for board in self.calls]


@pytest.fixture
def path(socket_root: Path) -> Path:
    return socket_root / "tracker.sock"


@pytest.fixture
def trackers() -> Iterator[list[FakeTracker]]:
    started: list[FakeTracker] = []
    yield started
    for tracker in started:
        tracker.close()


@pytest.fixture
def clients() -> Iterator[list[TrackerClient]]:
    made: list[TrackerClient] = []
    yield made
    for client in made:
        client.stop()


def _tracker(trackers: list[FakeTracker], path: Path, board_on_lease: bytes | None) -> FakeTracker:
    tracker = FakeTracker(path, board_on_lease=board_on_lease).start()
    trackers.append(tracker)
    return tracker


def _client(
    clients: list[TrackerClient], path: Path, boards: Boards, clock: FakeClock
) -> TrackerClient:
    client = TrackerClient(path, on_board=boards, clock=clock)
    clients.append(client)
    client.start()
    return client


def _advance_once_waiting(clock: FakeClock, seconds: float) -> None:
    assert eventually(lambda: clock.parked() == 1, _REACT), "the client never waited"
    clock.advance(seconds)


def test_every_board_reaches_on_board_in_order(
    path: Path, trackers: list[FakeTracker], clients: list[TrackerClient], clock: FakeClock
) -> None:
    tracker = _tracker(trackers, path, board_of(desktop_session("A")))
    boards = Boards()
    _client(clients, path, boards, clock)
    assert eventually(lambda: boards.ids() == [["A"]], _REACT), boards.ids()
    tracker.send(board_of(desktop_session("B")))
    tracker.send(board_of())
    assert eventually(lambda: boards.ids() == [["A"], ["B"], []], _REACT), boards.ids()
    assert boards.calls[0] is not None
    entry = boards.calls[0][0]
    assert (entry.session_id, entry.surface, entry.changed_at) == ("A", Surface.APP, 100.0)


def test_wait_for_board_returns_true_once_the_first_board_arrives(
    path: Path, trackers: list[FakeTracker], clients: list[TrackerClient], clock: FakeClock
) -> None:
    _tracker(trackers, path, board_of(desktop_session("A")))
    client = _client(clients, path, Boards(), clock)
    assert client.wait_for_board(1.0) is True


def test_wait_for_board_gives_up_after_its_timeout(
    path: Path, trackers: list[FakeTracker], clients: list[TrackerClient], clock: FakeClock
) -> None:
    tracker = _tracker(trackers, path, None)
    client = _client(clients, path, Boards(), clock)
    assert eventually(lambda: tracker.lease_count() == 1, _REACT)
    result: list[bool] = []
    waiter = threading.Thread(target=lambda: result.append(client.wait_for_board(1.0)))
    waiter.start()
    _advance_once_waiting(clock, 0.99)
    assert eventually(lambda: clock.parked() == 1, _REACT) and result == []
    clock.advance(0.01)
    waiter.join(_REACT)
    assert result == [False]


def test_an_outage_is_reported_once(
    path: Path, trackers: list[FakeTracker], clients: list[TrackerClient], clock: FakeClock
) -> None:
    tracker = _tracker(trackers, path, board_of(desktop_session("A")))
    boards = Boards()
    _client(clients, path, boards, clock)
    assert eventually(lambda: boards.ids() == [["A"]], _REACT)
    tracker.close()
    _advance_once_waiting(clock, OUTAGE_SECONDS - 0.01)
    assert eventually(lambda: clock.parked() == 1, _REACT) and boards.ids() == [["A"]]
    clock.advance(0.01)
    assert eventually(lambda: boards.ids() == [["A"], None], _REACT), boards.ids()
    for _ in range(3):
        _advance_once_waiting(clock, deck_client.MAX_BACKOFF_SECONDS)
    assert boards.ids() == [["A"], None]


def test_no_tracker_ever_reached_is_reported_after_the_outage(
    path: Path, clients: list[TrackerClient], clock: FakeClock
) -> None:
    boards = Boards()
    _client(clients, path, boards, clock)
    _advance_once_waiting(clock, OUTAGE_SECONDS - 0.01)
    assert eventually(lambda: clock.parked() == 1, _REACT) and boards.ids() == []
    clock.advance(0.01)
    assert eventually(lambda: boards.ids() == [None], _REACT), boards.ids()
    for _ in range(3):
        _advance_once_waiting(clock, deck_client.MAX_BACKOFF_SECONDS)
    assert boards.ids() == [None], "reported more than once"


def test_a_second_outage_is_reported_again(
    path: Path, trackers: list[FakeTracker], clients: list[TrackerClient], clock: FakeClock
) -> None:
    first = _tracker(trackers, path, board_of(desktop_session("A")))
    boards = Boards()
    _client(clients, path, boards, clock)
    assert eventually(lambda: boards.ids() == [["A"]], _REACT)
    first.close()
    _advance_once_waiting(clock, OUTAGE_SECONDS)
    assert eventually(lambda: boards.ids() == [["A"], None], _REACT), boards.ids()
    second = _tracker(trackers, path, board_of(desktop_session("B")))
    _advance_once_waiting(clock, deck_client.MAX_BACKOFF_SECONDS)
    assert eventually(lambda: boards.ids() == [["A"], None, ["B"]], _REACT), boards.ids()
    second.close()
    _advance_once_waiting(clock, OUTAGE_SECONDS - 0.01)
    assert eventually(lambda: clock.parked() == 1, _REACT)
    assert boards.ids() == [["A"], None, ["B"]], "reported before the outage was up"
    clock.advance(0.01)
    assert eventually(lambda: boards.ids() == [["A"], None, ["B"], None], _REACT), boards.ids()


def test_the_backoff_resets_after_a_connection_that_brought_a_board(
    path: Path, trackers: list[FakeTracker], clients: list[TrackerClient], clock: FakeClock
) -> None:
    boards = Boards()
    _client(clients, path, boards, clock)
    for _ in range(8):
        _advance_once_waiting(clock, deck_client.MAX_BACKOFF_SECONDS)
    assert eventually(lambda: clock.parked() == 1, _REACT)
    first = _tracker(trackers, path, board_of(desktop_session("A")))
    _advance_once_waiting(clock, deck_client.MAX_BACKOFF_SECONDS)
    assert eventually(lambda: boards.ids()[-1:] == [["A"]], _REACT), boards.ids()
    first.close()
    second = _tracker(trackers, path, board_of(desktop_session("B")))
    _advance_once_waiting(clock, FIRST_BACKOFF_SECONDS)
    assert eventually(lambda: second.lease_count() == 1, _REACT), (
        "no reconnect after the first backoff: the backoff did not reset"
    )


@pytest.mark.parametrize(
    ("changed_at", "token"),
    [
        (1792040000.123456, repr(1792040000.123456)),
        (0.1 + 0.2, repr(0.1 + 0.2)),
        (None, "null"),
    ],
    ids=["epoch", "round-trip", "unknown"],
)
def test_dismiss_echoes_changed_at_exactly(
    path: Path,
    trackers: list[FakeTracker],
    clients: list[TrackerClient],
    clock: FakeClock,
    changed_at: float | None,
    token: str,
) -> None:
    tracker = _tracker(trackers, path, board_of())
    client = _client(clients, path, Boards(), clock)
    assert client.wait_for_board(1.0)
    client.dismiss(make_entry("A", surface=Surface.APP, changed_at=changed_at))
    expected = f"dismiss A {token}".encode()
    assert eventually(lambda: tracker.dismiss_lines() == [expected], _REACT), (
        tracker.dismiss_lines()
    )


@pytest.mark.parametrize(
    "session_id", ["A B", "A\tB", "A\nB", "x" * 250], ids=["space", "tab", "newline", "long"]
)
def test_a_dismiss_that_is_not_one_line_is_not_sent(
    path: Path,
    trackers: list[FakeTracker],
    clients: list[TrackerClient],
    clock: FakeClock,
    session_id: str,
) -> None:
    tracker = _tracker(trackers, path, board_of())
    client = _client(clients, path, Boards(), clock)
    assert client.wait_for_board(1.0)
    client.dismiss(make_entry(session_id, changed_at=1.0))
    client.dismiss(make_entry("A", changed_at=1.0))
    assert eventually(lambda: tracker.dismiss_lines() == [b"dismiss A 1.0"], _REACT), (
        tracker.dismiss_lines()
    )
    assert tracker.lease_count() == 1 and len(tracker.connections) == 1


def test_a_board_line_past_4_mb_drops_the_connection_and_reconnects(
    path: Path, trackers: list[FakeTracker], clients: list[TrackerClient], clock: FakeClock
) -> None:
    tracker = _tracker(trackers, path, board_of(desktop_session("A")))
    boards = Boards()
    _client(clients, path, boards, clock)
    assert eventually(lambda: boards.ids() == [["A"]], _REACT)
    for _ in range(20):
        tracker.send(b"x" * 256 * 1024)
    _advance_once_waiting(clock, FIRST_BACKOFF_SECONDS)
    assert eventually(lambda: len(tracker.connections) == 2, _REACT), "never reconnected"
    assert all(ids == ["A"] for ids in boards.ids()), "the oversized line reached on_board"


def test_dismiss_returns_at_once(
    path: Path, trackers: list[FakeTracker], clients: list[TrackerClient], clock: FakeClock
) -> None:
    _tracker(trackers, path, board_of())
    client = _client(clients, path, Boards(), clock)
    assert client.wait_for_board(1.0)
    begin = time.monotonic()
    client.dismiss(make_entry("A", changed_at=1.0))
    assert time.monotonic() - begin < 0.05


def test_stop_ends_the_thread_and_releases_the_lease(
    path: Path, trackers: list[FakeTracker], clock: FakeClock
) -> None:
    tracker = _tracker(trackers, path, board_of())
    before = threads_besides_the_fake()
    client = TrackerClient(path, on_board=Boards(), clock=clock)
    client.start()
    assert eventually(lambda: tracker.lease_count() == 1, _REACT)
    client.stop()
    assert threads_besides_the_fake() == before, "stop returned before its thread ended"
    assert eventually(lambda: tracker.lease_count() == 0, _REACT)


def test_stop_returns_promptly_while_backing_off(path: Path, clock: FakeClock) -> None:
    before = threads_besides_the_fake()
    client = TrackerClient(path, on_board=Boards(), clock=clock)
    client.start()
    assert eventually(lambda: clock.parked() == 1, _REACT)
    begin = time.monotonic()
    client.stop()
    assert time.monotonic() - begin < 0.5, "stop waited out the backoff"
    assert threads_besides_the_fake() == before
