from __future__ import annotations

import contextlib
import dataclasses
import functools
import logging
import os
import signal
import threading
import time
from collections.abc import Callable, Mapping
from types import FrameType

from StreamDeck.DeviceManager import DeviceManager, ProbeError
from StreamDeck.Devices.StreamDeck import StreamDeck
from StreamDeck.Devices.StreamDeckMini import StreamDeckMini
from StreamDeck.Transport.Transport import TransportError

from deckmate import identity
from deckmate.clock import REAL_CLOCK, Clock
from deckmate.deck import actions, style
from deckmate.deck import home as home_page
from deckmate.deck.deck_client import TrackerClient
from deckmate.deck.key_writer import KeyWriter
from deckmate.deck.keys import KeyOrder, State
from deckmate.deck.pages import (
    animated_claude_keys,
    render_blank,
    render_claude,
    render_home,
    render_offline,
)
from deckmate.state import KEY_COUNT, Mode
from deckmate.tracker.board import BoardEntry

# launchd passes no library path, so Homebrew's libhidapi would be missed.
os.environ.setdefault("DYLD_FALLBACK_LIBRARY_PATH", "/opt/homebrew/lib:/usr/local/lib:/usr/lib")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("deckmate")

_BRIGHTNESS = 30

_FIRST_BOARD_SECONDS = 1.0

_ANIMATION_INTERVAL = 0.2

_READER_HZ = 5

_REACQUIRE_MIN = 2.0
_REACQUIRE_MAX = 30.0
_HEALTH_CHECK_SECONDS = 1.5

_state_cond = threading.Condition()
_state = State()
_key_order = KeyOrder()

_current_session_stop: threading.Event | None = None

_current_client: TrackerClient | None = None


_home = False


def _mode_for(entries: tuple[BoardEntry, ...] | None, *, home: bool) -> Mode:
    if entries is None:
        return Mode.OFFLINE
    if entries:
        return Mode.CLAUDE
    return Mode.HOME if home else Mode.BLANK


def _publish(entries: tuple[BoardEntry, ...] | None) -> None:
    global _state
    with _state_cond:
        mode = _mode_for(entries, home=_home)
        keys = _key_order.update(entries) if entries else (None,) * KEY_COUNT
        if keys == _state.keys and mode is _state.mode:
            return
        _state = dataclasses.replace(
            _state,
            keys=keys,
            mode=mode,
            version=_state.version + 1,
        )
        _state_cond.notify_all()
    log.info("Board → %d live", len(entries or ()))


_RENDERERS: dict[Mode, Callable[[StreamDeck, State, int, Mapping[int, int]], dict[int, bytes]]] = {
    Mode.CLAUDE: render_claude,
    Mode.HOME: lambda deck, _snapshot, _frame, _named_at: render_home(deck),
    Mode.BLANK: lambda deck, _snapshot, _frame, _named_at: render_blank(deck),
    Mode.OFFLINE: lambda deck, _snapshot, _frame, _named_at: render_offline(deck),
}


def _render_for(
    deck: StreamDeck, state: State, frame: int = 0, named_at: Mapping[int, int] | None = None
) -> dict[int, bytes]:
    renderer = _RENDERERS[state.mode]
    return renderer(deck, state, frame, named_at or {})


def _animated_keys(state: State) -> frozenset[int]:
    return animated_claude_keys(state) if state.mode is Mode.CLAUDE else frozenset()


def _on_key(deck: StreamDeck, key: int, pressed: bool, *, clock: Clock = REAL_CLOCK) -> None:
    if not pressed:
        return
    with _state_cond:
        snapshot = _state
    client = _current_client
    dismiss = client.dismiss if client is not None else None
    actions.dispatch(snapshot, key, dismiss=dismiss, clock=clock)


def _wait_for_state(painted: int, stop: threading.Event, next_tick: float) -> State:
    with _state_cond:
        animating = bool(_animated_keys(_state))
        timeout = max(0.0, next_tick - time.monotonic()) if animating else None
        _state_cond.wait_for(lambda: _state.version != painted or stop.is_set(), timeout=timeout)
        return _state


def _repaint_worker(deck: StreamDeck, stop: threading.Event, writer: KeyWriter) -> None:
    last_painted_version = -1
    frame = 0
    next_tick = time.monotonic() + _ANIMATION_INTERVAL
    names: dict[int, str | None] = {}
    named_at: dict[int, int] = {}

    while not stop.is_set():
        state = _wait_for_state(last_painted_version, stop, next_tick)
        if stop.is_set():
            return
        now = time.monotonic()
        if now >= next_tick:
            frame += 1
            next_tick = max(next_tick + _ANIMATION_INTERVAL, now)
        try:
            if state.version != last_painted_version:
                for key, entry in enumerate(state.keys):
                    name = entry.label_id if entry else None
                    if names.get(key) != name:
                        names[key], named_at[key] = name, frame
                writer.show(_render_for(deck, state, frame, named_at))
                last_painted_version = state.version
                log.debug("Repainted (version=%d, mode=%s)", state.version, state.mode.value)
            else:
                animated = _animated_keys(state)
                if animated:
                    writer.show(render_claude(deck, state, frame, named_at, animated))
        except TransportError:
            log.info("Deck disconnected (repaint write); ending session")
            stop.set()
            return


def _health_check(
    deck: StreamDeck, stop: threading.Event, writer: KeyWriter, clock: Clock = REAL_CLOCK
) -> None:
    sent = writer.sent
    while not stop.is_set():
        if writer.sent != sent:
            sent = writer.sent
            clock.wait(stop, _HEALTH_CHECK_SECONDS)
            continue
        try:
            present = deck.connected()
        except (TransportError, OSError):
            present = False
        if not present:
            log.info("Deck disconnected (health check); ending session")
            stop.set()
            return
        clock.wait(stop, _HEALTH_CHECK_SECONDS)


def _safe_teardown(deck: StreamDeck) -> None:
    with contextlib.suppress(TransportError, OSError):
        if deck.connected():
            with deck:
                deck.reset()
    with contextlib.suppress(TransportError, OSError):
        deck.close()


def minis(dm: DeviceManager) -> list[StreamDeck]:
    return [deck for deck in dm.enumerate() if deck.deck_type() == StreamDeckMini.DECK_TYPE]


def _acquire(
    dm: DeviceManager, stop: threading.Event, clock: Clock = REAL_CLOCK
) -> StreamDeck | None:
    delay = _REACQUIRE_MIN
    logged = ""
    while not stop.is_set():
        decks = dm.enumerate()
        mini = next((deck for deck in decks if deck.deck_type() == StreamDeckMini.DECK_TYPE), None)
        if mini is not None:
            try:
                mini.open()
                return mini
            except (TransportError, OSError) as exc:
                waiting = f"Stream Deck Mini found but not openable ({exc}); retrying…"
        elif decks:
            others = ", ".join(sorted({deck.deck_type() for deck in decks}))
            waiting = (
                f"Found {others}, but deckmate uses only a Stream Deck Mini; waiting for one…"
            )
        else:
            waiting = "No Stream Deck found; waiting for a Stream Deck Mini to be plugged in…"
        if waiting != logged:
            log.info(waiting)
            logged = waiting
        clock.wait(stop, delay)
        delay = min(delay * 2, _REACQUIRE_MAX)
    return None


def _run_session(deck: StreamDeck, stop: threading.Event, clock: Clock = REAL_CLOCK) -> None:
    global _current_session_stop, _current_client
    session_stop = threading.Event()
    _current_session_stop = session_stop

    client: TrackerClient | None = None
    threads: list[threading.Thread] = []
    try:
        deck.reset()
        deck.set_brightness(_BRIGHTNESS)
        deck.set_poll_frequency(_READER_HZ)
        log.info("Opened %s (%d keys)", deck.deck_type(), deck.key_count())

        deck.set_key_callback(functools.partial(_on_key, clock=clock))

        client = TrackerClient(identity.LEASE_SOCKET_PATH, on_board=_publish, clock=clock)
        _current_client = client
        client.start()
        if not client.wait_for_board(_FIRST_BOARD_SECONDS):
            log.info("No board from the tracker yet; painting the idle page until one arrives")

        writer = KeyWriter(deck)
        repaint = threading.Thread(
            target=_repaint_worker, args=(deck, session_stop, writer), daemon=True
        )
        health = threading.Thread(
            target=_health_check, args=(deck, session_stop, writer, clock), daemon=True
        )
        for t in (repaint, health):
            t.start()
            threads.append(t)

        session_stop.wait()
    except (TransportError, OSError):
        log.info("Deck disconnected during setup; ending session")
    finally:
        session_stop.set()
        with _state_cond:
            _state_cond.notify_all()
        with contextlib.suppress(TransportError, OSError):
            deck.set_key_callback(None)
        _current_client = None
        if client is not None:
            client.stop()
        _publish(())
        for t in threads:
            t.join(2.0)
        _safe_teardown(deck)
        _current_session_stop = None
        log.info("Session ended")


def main(*, home: bool = False) -> None:
    global _home
    _home = home
    _publish(())

    try:
        style.current_style()
    # A bad style file returns, exit 0, so KeepAlive does not restart-loop.
    except (OSError, ValueError) as exc:
        log.error("Cannot draw from the style file %s: %s", style.STYLE_PATH, exc)
        return

    if home:
        home_page.layout()

    stop = threading.Event()

    def _shutdown(signum: int, _frame: FrameType | None) -> None:
        log.info("Signal %d received, shutting down", signum)
        stop.set()
        session_stop = _current_session_stop
        if session_stop is not None:
            session_stop.set()

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    try:
        dm = DeviceManager()
    # A missing library returns, exit 0, so KeepAlive does not restart-loop.
    except ProbeError:
        log.error("hidapi not found; install it, then start the deck again: brew install hidapi")
        return

    while not stop.is_set():
        deck = _acquire(dm, stop)
        if deck is None:
            break
        _run_session(deck, stop)
    log.info("Daemon exiting")
