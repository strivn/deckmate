from __future__ import annotations

import dataclasses

from deckmate.deck.keys import KeyOrder
from deckmate.state import Status
from deckmate.tracker.board import BoardEntry

from ..conftest import make_entry

_ASKS = (Status.QUESTION, Status.PERMISSION, Status.PLAN_QUESTION, Status.PLAN_PERMISSION)


class _Board:
    def __init__(self, *sids: str, status: Status = Status.WORKING) -> None:
        self._now = 100.0
        self._entries: dict[str, BoardEntry] = {}
        self._order = KeyOrder()
        for sid in sids:
            self._set(sid, status)
        self.keys = self._shown()

    def _set(self, sid: str, status: Status) -> None:
        self._now += 1
        entry = self._entries.get(sid) or make_entry(sid)
        self._entries[sid] = dataclasses.replace(
            entry, status=status, changed_at=self._now, active_at=self._now
        )

    def _shown(self) -> str:
        keys = self._order.update(tuple(self._entries.values()))
        assert len(keys) == 6
        return "".join(entry.session_id if entry else "." for entry in keys)

    def now(self, sid: str, status: Status = Status.WORKING) -> str:
        self._set(sid, status)
        return self._shown()

    def active(self, sid: str) -> str:
        self._now += 1
        self._entries[sid] = dataclasses.replace(self._entries[sid], active_at=self._now)
        return self._shown()

    def ends(self, sid: str) -> str:
        del self._entries[sid]
        return self._shown()

    def after_a_restart(self) -> str:
        self._order = KeyOrder()
        return self._shown()


def test_the_newest_request_is_on_the_first_key() -> None:
    board = _Board(*"ABCD")
    assert board.keys == "ABCD.."
    assert board.now("C", Status.PERMISSION) == "CABD.."
    assert board.now("D", Status.QUESTION) == "DCAB.."
    assert board.now("C", Status.PERMISSION) == "CDAB.."


def test_an_older_request_that_shows_again_is_not_a_new_one() -> None:
    order = KeyOrder()

    def keys(x_asked_at: float, y_asked_at: float) -> list[str]:
        x = make_entry("X", status=Status.PERMISSION, changed_at=x_asked_at)
        y = make_entry("Y", status=Status.PERMISSION, changed_at=y_asked_at)
        return [entry.session_id for entry in order.update((x, y)) if entry]

    assert keys(200.0, 250.0) == ["Y", "X"]
    assert keys(100.0, 250.0) == ["Y", "X"]
    assert keys(300.0, 250.0) == ["X", "Y"]


def test_only_a_question_or_a_permission_request_asks() -> None:
    for status in Status:
        expected = "BA...." if status in _ASKS else "AB...."
        assert _Board(*"AB").now("B", status) == expected, status


def test_an_answered_session_stays_on_its_key() -> None:
    board = _Board(*"ABCD")
    board.now("C", Status.PERMISSION)
    board.now("D", Status.PERMISSION)
    assert board.now("D", Status.WORKING) == "DCAB.."
    assert board.now("D", Status.DONE) == "DCAB.."


def test_work_moves_no_key() -> None:
    board = _Board(*"ABCD")
    board.now("C", Status.PERMISSION)
    assert board.active("B") == board.active("C") == board.active("A") == "CABD.."


def test_a_new_session_takes_the_next_free_key() -> None:
    board = _Board(*"ABCD")
    assert board.now("E") == "ABCDE."
    assert board.ends("B") == "A.CDE."
    assert board.now("D", Status.QUESTION) == "DAC.E."
    assert board.now("F") == "DACFE."


def test_a_new_session_replaces_the_one_that_rests_longest() -> None:
    board = _Board(*"ABCDEF")
    board.now("D", Status.DONE)
    board.now("B", Status.IDLE)
    assert board.now("G") == "ABCGEF"
    assert board.now("H") == "AHCGEF"


def test_with_seven_the_resting_leave_first_then_the_working_then_the_failed() -> None:
    board = _Board(*"ABCDEF")
    board.now("A", Status.PERMISSION)
    board.now("B", Status.ERROR)
    board.now("F", Status.DONE)
    assert board.now("G") == "ABCDEG"
    assert board.now("H") == "ABHDEG"
    for sid in "DEGH":
        board.now(sid, Status.PLAN_QUESTION)
    assert "B" not in board.now("I", Status.PERMISSION)


def test_a_request_without_a_key_gets_the_first_one() -> None:
    board = _Board(*"ABCDEFG")
    assert board.keys == "BCDEFG"
    assert board.now("A", Status.PERMISSION) == "ACDEFG"


def test_of_seven_requests_the_oldest_has_no_key_until_one_is_answered() -> None:
    board = _Board(*"ABCDEF", status=Status.PERMISSION)
    assert board.keys == "FEDCBA"
    assert board.now("G", Status.PERMISSION) == "GFEDCB"
    assert board.now("D", Status.WORKING) == "GFEACB"


def test_a_session_that_gets_a_prompt_replaces_only_a_resting_one() -> None:
    board = _Board(*"ABCDEFG", status=Status.DONE)
    assert board.keys == "BCDEFG"
    assert board.now("A", Status.DONE) == "BCDEFG"
    assert board.now("A", Status.WORKING) == "ACDEFG"
    busy = _Board("Z", status=Status.DONE)
    for sid in "ABCDEF":
        busy.now(sid)
    assert busy.now("Z", Status.WORKING) == "FABCDE"


def test_a_free_key_goes_to_the_session_worth_most() -> None:
    board = _Board(*"ABCDEF")
    board.now("H", Status.DONE)
    board.now("A", Status.DONE)
    assert board.now("I", Status.WORKING) == "IBCDEF"
    assert board.ends("C") == "IBADEF"


def test_a_restarted_deck_shows_the_requests_first_and_the_rest_as_they_started() -> None:
    board = _Board(*"ABCDE")
    board.now("B", Status.PERMISSION)
    board.now("D", Status.QUESTION)
    board.now("D", Status.WORKING)
    board.now("C", Status.QUESTION)
    assert board.keys != board.after_a_restart() == "CBADE."
    assert board.after_a_restart() == "CBADE."


def test_an_empty_board_frees_every_key() -> None:
    board = _Board("A")
    assert board.ends("A") == "......"


def test_a_failed_session_keeps_its_key_longer_than_a_working_one() -> None:
    board = _Board(*"ABCDEF")
    board.now("A", Status.ERROR)
    for sid in "BCDEF":
        board.active(sid)
    assert board.now("G") == "AGCDEF"


def test_the_order_of_requests_does_not_follow_later_activity() -> None:
    board = _Board(*"ABC", status=Status.PERMISSION)
    board.active("A")
    assert board.after_a_restart() == "CBA..."


def test_a_finished_session_keeps_its_key_while_a_busy_one_has_none() -> None:
    board = _Board(*"ABCDEFG")
    assert board.now("C", Status.DONE) == "BCDEFG"
