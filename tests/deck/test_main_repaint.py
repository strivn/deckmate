from __future__ import annotations

import dataclasses
import itertools
import json
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from deckmate.deck import character_keys, main, pages, style
from deckmate.deck.home import HOME_LAYOUT
from deckmate.deck.key_writer import KeyWriter
from deckmate.deck.keys import State
from deckmate.deck.main import _animated_keys, _render_for
from deckmate.state import Agent, Mode, Status
from deckmate.tracker.board import BOARD_VERSION, BoardEntry, parse_board_line
from deckmate.tracker.tracker import board_line

from ..conftest import FakeMini, make_entry, on_keys
from ..fake_tracker import eventually


class _CountingDeck(FakeMini):
    def __init__(self) -> None:
        super().__init__()
        self.writes: list[tuple[int, bytes]] = []
        self.last_write_at = 0.0

    def set_key_image(self, key: int, image: bytes) -> None:
        self.writes.append((key, image))
        self.last_write_at = time.monotonic()


def _session(sid: str, status: Status) -> BoardEntry:
    return make_entry(sid, status=status)


def test_render_for_dispatches_by_mode(deck: FakeMini) -> None:
    home = _render_for(deck, State(mode=Mode.HOME))
    sessions = (make_entry("s1", label_id="1", status=Status.WORKING),)
    claude = _render_for(deck, State(mode=Mode.CLAUDE, keys=on_keys(*sessions)))
    assert set(home) == set(range(6))
    assert claude[0] != home[0]


def test_writer_skips_identical_bytes() -> None:
    deck = _CountingDeck()
    writer = KeyWriter(deck)
    writer.show({0: b"aaa"})
    writer.show({0: b"aaa"})
    writer.show({0: b"bbb"})
    assert deck.writes == [(0, b"aaa"), (0, b"bbb")]


pytestmark = pytest.mark.usefixtures("_reset_state")


def test_animation_by_mode_and_state() -> None:
    assert not _animated_keys(State(mode=Mode.HOME))
    assert not _animated_keys(State(mode=Mode.CLAUDE))
    idle = State(mode=Mode.CLAUDE, keys=on_keys(_session("s1", Status.IDLE)))
    assert _animated_keys(idle)
    working = State(mode=Mode.CLAUDE, keys=on_keys(_session("s1", Status.WORKING)))
    assert _animated_keys(working)
    assert not _animated_keys(State(mode=Mode.HOME, keys=working.keys))


def _run_worker(deck: _CountingDeck, state: State, until: Callable[[], bool]) -> None:
    main._state = state
    stop = threading.Event()
    t = threading.Thread(
        target=main._repaint_worker, args=(deck, stop, KeyWriter(deck)), daemon=True
    )
    t.start()
    reached = eventually(until, 2.0)
    stop.set()
    with main._state_cond:
        main._state_cond.notify_all()
    t.join(2.0)
    assert not t.is_alive()
    assert reached, "the worker never got there"


def _painted_every_key(deck: _CountingDeck) -> Callable[[], bool]:
    return lambda: {k for k, _ in deck.writes} == set(range(6))


def test_worker_survives_an_unreadable_icon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    icons = tmp_path / "icons"
    icons.mkdir()
    for spec in HOME_LAYOUT.values():
        if spec.icon:
            (icons / f"{spec.icon}.png").write_bytes(b"not a png")
    monkeypatch.setattr(pages, "_ICON_DIR", icons)
    pages.render_home.cache_clear()

    deck = _CountingDeck()
    _run_worker(deck, State(mode=Mode.HOME), _painted_every_key(deck))


def test_worker_survives_a_zero_frame_count_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stem = style.current_style().poses[Agent.CLAUDE][Status.WORKING]
    frames_dir = tmp_path / "Kit" / "frames"
    frames_dir.mkdir(parents=True)
    (frames_dir / "frames.json").write_text(json.dumps({stem: 0}))
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    character_keys.cache_clear()

    deck = _CountingDeck()
    working = State(mode=Mode.CLAUDE, keys=on_keys(_session("s1", Status.WORKING)))
    _run_worker(deck, working, lambda: bool(deck.writes))


def test_still_page_does_not_spin(monkeypatch: pytest.MonkeyPatch) -> None:
    deck = _CountingDeck()
    timeouts: list[float | None] = []
    real_wait_for = main._state_cond.wait_for

    def wait_for(predicate: Callable[[], bool], timeout: float | None = None) -> bool:
        timeouts.append(timeout)
        return real_wait_for(predicate, timeout)

    monkeypatch.setattr(main._state_cond, "wait_for", wait_for)

    def painted_then_parked() -> bool:
        return _painted_every_key(deck)() and time.monotonic() - deck.last_write_at > 0.3

    _run_worker(deck, State(mode=Mode.HOME), painted_then_parked)
    assert len(deck.writes) <= 6
    keys_painted = {k for k, _ in deck.writes}
    assert keys_painted == set(range(6))
    assert set(timeouts) == {None}, "a still page set a timer"


def test_animating_page_ticks() -> None:
    deck = _CountingDeck()
    working = State(mode=Mode.CLAUDE, keys=on_keys(_session("s1", Status.WORKING)))
    _run_worker(deck, working, lambda: len(deck.writes) > 6)


def test_state_change_wakes_parked_worker() -> None:
    deck = _CountingDeck()
    main._state = State(mode=Mode.HOME)
    stop = threading.Event()
    t = threading.Thread(
        target=main._repaint_worker, args=(deck, stop, KeyWriter(deck)), daemon=True
    )
    t.start()
    assert eventually(_painted_every_key(deck), 2.0), "the worker never painted Home"
    initial = len(deck.writes)

    with main._state_cond:
        main._state = State(
            mode=Mode.CLAUDE,
            keys=on_keys(_session("s1", Status.IDLE), _session("s2", Status.IDLE)),
            version=main._state.version + 1,
        )
        main._state_cond.notify_all()
    bumped = eventually(lambda: len(deck.writes) > initial, 2.0)

    stop.set()
    with main._state_cond:
        main._state_cond.notify_all()
    t.join(2.0)
    assert not t.is_alive()
    assert bumped, "the bump produced no paint"


def test_worker_survives_a_label_with_a_newline() -> None:
    session = {"id": "s1", "label": "evil\nrepo · ab12", "surface": "cli", "status": "working"}
    entries = parse_board_line(board_line({"version": BOARD_VERSION, "sessions": [session]}))
    assert entries

    deck = _CountingDeck()
    working = State(mode=Mode.CLAUDE, keys=on_keys(*entries))
    _run_worker(deck, working, lambda: bool(deck.writes))


def _frames_drawn(
    monkeypatch: pytest.MonkeyPatch, seconds: float, change: Callable[[int], BoardEntry]
) -> list[tuple[int, int]]:
    drawn: list[tuple[int, int]] = []

    def record(
        _deck: object, _state: State, frame: int, named_at: Mapping[int, int], *_keys: object
    ) -> dict[int, bytes]:
        drawn.append((frame, frame - named_at[0]))
        return {0: str(frame).encode()}

    monkeypatch.setitem(main._RENDERERS, Mode.CLAUDE, record)
    monkeypatch.setattr(main, "render_claude", record)
    main._state = State(mode=Mode.CLAUDE, keys=on_keys(change(0)))
    stop = threading.Event()
    deck = _CountingDeck()
    worker = threading.Thread(target=main._repaint_worker, args=(deck, stop, KeyWriter(deck)))
    worker.start()
    started = time.monotonic()
    version = 0
    while time.monotonic() - started < seconds:
        time.sleep(0.02)
        version += 1
        with main._state_cond:
            main._state = State(
                mode=Mode.CLAUDE, keys=on_keys(change(version)), version=main._state.version + 1
            )
            main._state_cond.notify_all()
    stop.set()
    with main._state_cond:
        main._state_cond.notify_all()
    worker.join(2.0)
    return drawn


def test_a_busy_board_animates_at_the_same_speed(monkeypatch: pytest.MonkeyPatch) -> None:
    entry = _session("s1", Status.WORKING)
    drawn = _frames_drawn(
        monkeypatch, 1.1, lambda n: dataclasses.replace(entry, active_at=float(n))
    )
    assert len(drawn) > 10
    assert 2 <= drawn[-1][0] <= 6


def test_a_new_name_starts_with_its_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    renamed_at = time.monotonic() + 0.5

    def named(_version: int) -> BoardEntry:
        return make_entry("s1", label_id="first" if time.monotonic() < renamed_at else "second")

    drawn = _frames_drawn(monkeypatch, 1.1, named)
    since_named = [name_frame for _frame, name_frame in drawn]
    assert since_named[0] == 0
    assert [b for a, b in itertools.pairwise(since_named) if b < a] == [0]
