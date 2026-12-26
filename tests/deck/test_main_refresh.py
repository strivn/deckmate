from __future__ import annotations

from collections.abc import Iterator

import pytest

from deckmate.deck import main
from deckmate.deck.keys import KeyOrder, State
from deckmate.state import Mode, Status, Surface
from deckmate.tracker.board import BoardEntry

from ..conftest import make_entry


@pytest.fixture(autouse=True)
def _clean_state() -> Iterator[None]:
    main._state = State()
    main._key_order = KeyOrder()
    yield
    main._state = State()
    main._key_order = KeyOrder()


def _board(*sids: str) -> tuple[BoardEntry, ...]:
    return tuple(make_entry(sid, surface=Surface.APP, label_id=sid) for sid in sids)


def test_an_unchanged_board_is_a_noop() -> None:
    main._publish(_board("s1"))
    version_after_first = main._state.version
    main._publish(_board("s1"))
    assert main._state.version == version_after_first


def test_an_empty_board_on_an_empty_deck_is_a_noop() -> None:
    before = main._state
    main._publish(())
    assert main._state.version == before.version
    assert main._state.mode is Mode.BLANK


@pytest.mark.parametrize("gone", [None, ()], ids=["outage", "replug"])
def test_the_keys_keep_their_order_through_an_outage_and_a_replug(gone: tuple[()] | None) -> None:
    asked = make_entry("s2", status=Status.PERMISSION, changed_at=5.0)
    main._publish((*_board("s1"), asked))
    answered = (*_board("s1"), make_entry("s2", status=Status.WORKING, changed_at=6.0))
    main._publish(answered)
    before = main._state.keys

    main._publish(gone)
    assert main._state.keys == (None,) * 6

    main._publish(answered)
    assert main._state.keys == before
    assert before[0] is not None and before[0].session_id == "s2"


def test_a_request_moves_to_the_first_key_and_stays_there_after_the_answer() -> None:
    def keys(status: Status) -> list[str | None]:
        asked = make_entry("s2", status=status, changed_at=5.0)
        main._publish((*_board("s1"), asked))
        return [entry.session_id if entry else None for entry in main._state.keys[:3]]

    assert keys(Status.WORKING) == ["s1", "s2", None]
    assert keys(Status.PERMISSION) == ["s2", "s1", None]
    assert keys(Status.WORKING) == ["s2", "s1", None]
