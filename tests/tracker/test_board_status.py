from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest

from deckmate.sources.session import AgentSession
from deckmate.state import AgentState, AskKind, AskMode, AttentionReason
from deckmate.tracker.tracker import _Board, board_snapshot, board_status

from ..conftest import make_session

_STYLE_PATH = Path(__file__).resolve().parents[2] / "shared" / "style.json"

_EXPECTED: dict[tuple[AgentState, AttentionReason | None], str] = {
    (AgentState.WORKING, None): "working",
    (AgentState.WORKING, AttentionReason.PERMISSION): "working",
    (AgentState.WORKING, AttentionReason.DONE): "working",
    (AgentState.WORKING, AttentionReason.ERROR): "working",
    (AgentState.PLANNING, None): "planning",
    (AgentState.PLANNING, AttentionReason.PERMISSION): "planning",
    (AgentState.PLANNING, AttentionReason.DONE): "planning",
    (AgentState.PLANNING, AttentionReason.ERROR): "planning",
    (AgentState.ATTENTION, None): "permission",
    (AgentState.ATTENTION, AttentionReason.PERMISSION): "permission",
    (AgentState.ATTENTION, AttentionReason.DONE): "done",
    (AgentState.ATTENTION, AttentionReason.ERROR): "error",
    (AgentState.IDLE, None): "idle",
    (AgentState.IDLE, AttentionReason.PERMISSION): "idle",
    (AgentState.IDLE, AttentionReason.DONE): "idle",
    (AgentState.IDLE, AttentionReason.ERROR): "idle",
}


def test_the_table_covers_every_state_and_reason() -> None:
    pairs = set(itertools.product(AgentState, (None, *AttentionReason)))
    assert set(_EXPECTED) == pairs


_WAITS: dict[tuple[AskKind | None, AskMode | None], str] = {
    (AskKind.QUESTION, AskMode.DOING): "question",
    (AskKind.QUESTION, AskMode.PLANNING): "plan-question",
    (AskKind.PERMISSION, AskMode.DOING): "permission",
    (AskKind.PERMISSION, AskMode.PLANNING): "plan-permission",
    (AskKind.QUESTION, None): "question",
    (AskKind.PERMISSION, None): "permission",
    (None, AskMode.PLANNING): "plan-permission",
    (None, AskMode.DOING): "permission",
    (None, None): "permission",
}


@pytest.mark.parametrize(("kind", "mode"), list(_WAITS))
def test_a_wait_with_no_reason_splits_by_kind_and_mode_too(
    kind: AskKind | None, mode: AskMode | None
) -> None:
    assert board_status(AgentState.ATTENTION, None, kind, mode) == _WAITS[kind, mode]


def test_kind_and_mode_never_change_done_or_error() -> None:
    for reason in (AttentionReason.DONE, AttentionReason.ERROR):
        assert board_status(AgentState.ATTENTION, reason, AskKind.QUESTION, AskMode.PLANNING) == (
            reason.value
        )


def test_every_status_is_one_the_style_file_lists() -> None:
    style = json.loads(_STYLE_PATH.read_text())
    given = {board_status(state, reason) for state, reason in _EXPECTED} | set(_WAITS.values())
    assert given == set(style["statuses"])


@pytest.mark.parametrize(
    ("state", "reason", "expected"),
    [
        (AgentState.ATTENTION, AttentionReason.DONE, "done"),
        (AgentState.ATTENTION, None, "permission"),
        (AgentState.PLANNING, None, "planning"),
    ],
    ids=["attention-done", "attention-none", "planning"],
)
def test_board_snapshot_entry_carries_the_status(
    state: AgentState, reason: AttentionReason | None, expected: str
) -> None:
    (entry,) = board_snapshot((make_session("s1", state=state, reason=reason),))["sessions"]
    assert entry["status"] == expected


def _published_times(*seen: AgentSession) -> list[float | None]:
    times: list[float | None] = []
    board = _Board()
    for session in seen:
        board.update((session,))
        assert board.latest is not None
        times.append(board.latest["sessions"][0]["changed_at"])
    return times


def test_a_second_request_in_a_row_gets_its_own_token() -> None:
    first, second = (
        make_session(
            state=AgentState.ATTENTION, reason=AttentionReason.PERMISSION, changed_at=changed_at
        )
        for changed_at in (100.25, 100.5)
    )

    assert _published_times(first, first, second) == [100.25, 100.25, 100.5]


def test_later_work_keeps_the_time_the_work_started() -> None:
    first, second = (
        make_session(state=AgentState.WORKING, changed_at=changed_at) for changed_at in (7.0, 9.0)
    )

    assert _published_times(first, second) == [7.0, 7.0]


def test_the_board_leaves_out_a_hidden_session() -> None:
    board = board_snapshot((make_session("a", dismissed=True), make_session("b")))

    assert [entry["id"] for entry in board["sessions"]] == ["b"]
