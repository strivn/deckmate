from __future__ import annotations

import signal
import subprocess
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from StreamDeck.Transport.Transport import TransportError

from deckmate import identity
from deckmate.deck import actions, main
from deckmate.deck.key_writer import KeyWriter

from ..conftest import FakeClock, FakeDeviceManager, FakeMini, start_daemon, write_style
from ..fake_tracker import (
    FakeTracker,
    board_of,
    desktop_session,
    eventually,
    threads_besides_the_fake,
)

pytestmark = pytest.mark.usefixtures("_reset_state")


@pytest.fixture(autouse=True)
def tracker(monkeypatch: pytest.MonkeyPatch, socket_root: Path) -> Iterator[FakeTracker]:
    path = socket_root / "tracker.sock"
    monkeypatch.setattr(identity, "LEASE_SOCKET_PATH", path)
    with FakeTracker(path) as fake:
        yield fake


@pytest.fixture
def scan_clock() -> FakeClock:
    return FakeClock(waits_advance=True)


def test_main_with_a_drawable_style_file_goes_on_to_look_for_a_deck(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, use_style: Callable[[Path], None]
) -> None:
    use_style(write_style(tmp_path))
    started = start_daemon(monkeypatch)
    assert started.returned is None
    assert (started.device_managers, started.acquires) == (1, 1)
    assert sorted(started.signals) == sorted([signal.SIGINT, signal.SIGTERM])


def test_acquire_waits_then_returns_deck_without_exiting(scan_clock: FakeClock) -> None:
    deck = FakeMini()
    dm = FakeDeviceManager([[], [], [deck]])
    stop = threading.Event()

    acquired = main._acquire(dm, stop, scan_clock)

    assert acquired is deck
    assert deck.opened is True
    assert scan_clock.waited == [main._REACQUIRE_MIN, main._REACQUIRE_MIN * 2]


def test_acquire_returns_none_when_stopped() -> None:
    dm = FakeDeviceManager([[], [], []])
    stop = threading.Event()
    stop.set()

    assert main._acquire(dm, stop, FakeClock(waits_advance=True)) is None


def test_acquire_survives_open_race(scan_clock: FakeClock) -> None:
    class _FlakyOpenDeck(FakeMini):
        def __init__(self) -> None:
            super().__init__()
            self._open_calls = 0

        def open(self) -> None:
            self._open_calls += 1
            if self._open_calls == 1:
                raise TransportError("device vanished during open")
            super().open()

    deck = _FlakyOpenDeck()
    dm = FakeDeviceManager([[deck], [deck]])
    stop = threading.Event()

    acquired = main._acquire(dm, stop, scan_clock)

    assert acquired is deck
    assert deck.opened is True
    assert deck._open_calls == 2


class _OtherDeck(FakeMini):
    def deck_type(self) -> str:
        return "Stream Deck XL"


def test_acquire_opens_the_mini_and_leaves_another_model_closed(scan_clock: FakeClock) -> None:
    other, mini = _OtherDeck(), FakeMini()
    dm = FakeDeviceManager([[other, mini]])

    assert main._acquire(dm, threading.Event(), scan_clock) is mini
    assert (other.opened, mini.opened) == (False, True)


def test_acquire_waits_for_a_mini_and_names_the_model_it_leaves_alone(
    caplog: pytest.LogCaptureFixture, scan_clock: FakeClock
) -> None:
    other, mini = _OtherDeck(), FakeMini()
    dm = FakeDeviceManager([[], [other], [other], [other, mini]])
    caplog.set_level("INFO")

    assert main._acquire(dm, threading.Event(), scan_clock) is mini
    assert other.opened is False
    assert [r.getMessage() for r in caplog.records] == [
        "No Stream Deck found; waiting for a Stream Deck Mini to be plugged in…",
        "Found Stream Deck XL, but deckmate uses only a Stream Deck Mini; waiting for one…",
    ]


def test_unopenable_log_names_the_open_error(
    caplog: pytest.LogCaptureFixture, scan_clock: FakeClock
) -> None:
    stop = threading.Event()

    class _HeldDeck(FakeMini):
        def open(self) -> None:
            stop.set()
            raise TransportError("device held by another process")

    dm = FakeDeviceManager([[_HeldDeck()]])
    caplog.set_level("INFO")

    assert main._acquire(dm, stop, scan_clock) is None
    assert "device held by another process" in caplog.text


def test_acquire_backs_off_when_open_keeps_failing(scan_clock: FakeClock) -> None:
    stop = threading.Event()
    opens = 0

    class _UnopenableDeck(FakeMini):
        def open(self) -> None:
            nonlocal opens
            opens += 1
            if opens == 6:
                stop.set()
            raise TransportError("device is held by another process")

    dm = FakeDeviceManager([[_UnopenableDeck()]] * 6)

    assert main._acquire(dm, stop, scan_clock) is None
    assert scan_clock.waited == [2.0, 4.0, 8.0, 16.0, 30.0, 30.0]
    assert scan_clock.waited[0] == main._REACQUIRE_MIN
    assert scan_clock.waited[-1] == main._REACQUIRE_MAX


def _run_session_in_thread(
    deck: FakeMini, stop: threading.Event, clock: FakeClock
) -> threading.Thread:
    t = threading.Thread(target=main._run_session, args=(deck, stop, clock), daemon=True)
    t.start()
    return t


def _join_after_unplug(session: threading.Thread, clock: FakeClock) -> None:
    def tick_until_ended() -> bool:
        if session.is_alive():
            clock.advance(main._HEALTH_CHECK_SECONDS)
            session.join(0.02)
        return not session.is_alive()

    eventually(tick_until_ended, 2.0)


def _wait_for_setup(deck: FakeMini) -> None:
    assert eventually(
        lambda: deck.callback is not None and main._current_session_stop is not None, 2.0
    ), "the session never finished setting up"


def test_a_key_press_opens_the_session_and_a_double_press_dismisses_it(
    tracker: FakeTracker, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[list[str]] = []

    def run(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        ran.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(actions, "_LAST_PRESS", {})
    monkeypatch.setattr(actions, "_PENDING_OPEN", {})
    tracker.board_on_lease = board_of(desktop_session("a"))
    deck, stop = FakeMini(), threading.Event()
    session = _run_session_in_thread(deck, stop, clock)
    _wait_for_setup(deck)
    assert eventually(lambda: main._state.keys[0] is not None, 2.0), "no session on key 0"
    press = deck.callback
    assert callable(press)

    press(deck, 0, True)
    press(deck, 0, False)
    clock.advance(1.0)
    assert ran == [["open", "-b", "com.anthropic.claudefordesktop"]]

    press(deck, 0, True)
    press(deck, 0, True)
    assert eventually(lambda: tracker.dismiss_lines() == [b"dismiss a 100.0"], 2.0)

    deck._connected = False
    _join_after_unplug(session, clock)


def test_run_session_ends_on_disconnect_and_tears_down_safely(clock: FakeClock) -> None:
    deck = FakeMini()
    stop = threading.Event()
    session = _run_session_in_thread(deck, stop, clock)

    _wait_for_setup(deck)
    deck._connected = False

    _join_after_unplug(session, clock)
    assert not session.is_alive(), "session did not end after disconnect"
    assert deck.callback is None
    assert deck.closed is True
    assert deck.reset_count == 1
    assert main._current_session_stop is None


@pytest.mark.parametrize(("images_a_round", "scans"), [(1, 1), (0, 5)])
def test_the_usb_bus_is_scanned_only_while_no_image_is_sent(
    images_a_round: int, scans: int
) -> None:
    scanned = 0

    class _ScannedDeck(FakeMini):
        def connected(self) -> bool:
            nonlocal scanned
            scanned += 1
            return super().connected()

    deck, stop = _ScannedDeck(), threading.Event()
    writer = KeyWriter(deck)
    rounds = 0

    class _RoundClock(FakeClock):
        def wait(self, event: threading.Event, seconds: float) -> bool:
            nonlocal rounds
            rounds += 1
            if images_a_round:
                writer.show({0: bytes([rounds])})
            if rounds == 5:
                stop.set()
            return super().wait(event, seconds)

    main._health_check(deck, stop, writer, _RoundClock(waits_advance=True))
    assert scanned == scans


def test_run_session_ends_on_process_stop(clock: FakeClock) -> None:
    deck = FakeMini()
    stop = threading.Event()
    session = _run_session_in_thread(deck, stop, clock)

    _wait_for_setup(deck)
    session_stop = main._current_session_stop
    assert session_stop is not None
    session_stop.set()

    session.join(2.0)
    assert not session.is_alive()
    assert deck.callback is None
    assert deck.closed is True
    assert deck.reset_count == 2


def test_no_thread_leak_across_reconnect_cycles(tracker: FakeTracker, clock: FakeClock) -> None:
    stop = threading.Event()
    baseline = len(threads_besides_the_fake())

    for _ in range(4):
        deck = FakeMini()
        session = _run_session_in_thread(deck, stop, clock)
        _wait_for_setup(deck)
        assert eventually(lambda: tracker.lease_count() == 1, 2.0), "no lease taken"
        deck._connected = False
        _join_after_unplug(session, clock)
        assert not session.is_alive()
        assert eventually(lambda: tracker.lease_count() == 0, 2.0), "lease outlived the session"

    assert eventually(lambda: len(threads_besides_the_fake()) <= baseline, 1.0), (
        f"{len(threads_besides_the_fake())} threads alive, {baseline} before"
    )
