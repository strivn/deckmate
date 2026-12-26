from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deckmate.sources import dismissed
from deckmate.sources.agents import claude
from deckmate.state import AgentState, AttentionReason


def _dismiss(
    session_id: str,
    state: AgentState,
    reason: AttentionReason | None,
    *,
    state_dir: Path,
    expected_changed_at: float | None = None,
) -> bool:
    target = claude.dismissal(session_id, state_dir)
    return dismissed.dismiss(target, state, reason, expected_changed_at)


def _state_dir(tmp_path: Path) -> Path:
    state_dir = tmp_path / "deck" / "sessions"
    state_dir.mkdir(parents=True)
    return state_dir


def _write(path: Path, **data: Any) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return path.read_bytes()


def _is_hidden(state_dir: Path, session_id: str = "A") -> bool:
    return dismissed.is_dismissed(state_dir.parent / "dismissed", session_id)


@pytest.mark.parametrize(
    ("data", "state", "reason"),
    [
        (
            {"state": "attention", "ts": 100, "reason": "done"},
            AgentState.ATTENTION,
            AttentionReason.DONE,
        ),
        (
            {
                "state": "attention",
                "ts": 5,
                "reason": "error",
                "detail": "overloaded",
                "terminal": "iTerm.app",
            },
            AgentState.ATTENTION,
            AttentionReason.ERROR,
        ),
        ({"state": "working", "ts": 7}, AgentState.WORKING, None),
        ({"state": "idle", "ts": 0}, AgentState.IDLE, None),
    ],
    ids=["attention-done", "extra-keys-ignored", "working-no-reason", "idle-unknown-time"],
)
def test_a_session_still_in_the_state_and_reason_is_hidden(
    tmp_path: Path, data: dict[str, Any], state: AgentState, reason: AttentionReason | None
) -> None:
    state_dir = _state_dir(tmp_path)
    path = state_dir / "A.json"
    before = _write(path, **data)

    assert _dismiss("A", state, reason, state_dir=state_dir) is True
    assert _is_hidden(state_dir)
    assert path.read_bytes() == before


def test_only_the_named_session_is_hidden(tmp_path: Path) -> None:
    state_dir = _state_dir(tmp_path)
    _write(state_dir / "A.json", state="attention", ts=100, reason="done")
    _write(state_dir / "B.json", state="attention", ts=100, reason="done")

    assert _dismiss("A", AgentState.ATTENTION, AttentionReason.DONE, state_dir=state_dir)
    assert not _is_hidden(state_dir, "B")


@pytest.mark.parametrize(
    ("data", "state", "reason"),
    [
        ({"state": "working", "ts": 100}, AgentState.ATTENTION, AttentionReason.DONE),
        (
            {"state": "attention", "ts": 100, "reason": "permission"},
            AgentState.ATTENTION,
            AttentionReason.DONE,
        ),
        ({"state": "attention", "ts": 100, "reason": "done"}, AgentState.ATTENTION, None),
        ({"state": "attention", "ts": 100}, AgentState.ATTENTION, AttentionReason.DONE),
    ],
    ids=["other-state", "other-reason", "reason-added", "reason-gone"],
)
def test_a_session_that_moved_on_stays_shown(
    tmp_path: Path, data: dict[str, Any], state: AgentState, reason: AttentionReason | None
) -> None:
    state_dir = _state_dir(tmp_path)
    path = state_dir / "A.json"
    before = _write(path, **data)

    assert _dismiss("A", state, reason, state_dir=state_dir) is False
    assert path.read_bytes() == before
    assert not _is_hidden(state_dir)


def test_a_missing_file_is_not_dismissed(tmp_path: Path) -> None:
    state_dir = _state_dir(tmp_path)

    assert _dismiss("A", AgentState.ATTENTION, AttentionReason.DONE, state_dir=state_dir) is False


def test_a_missing_state_dir_is_not_dismissed(tmp_path: Path) -> None:
    state_dir = tmp_path / "nowhere"

    assert _dismiss("A", AgentState.ATTENTION, AttentionReason.DONE, state_dir=state_dir) is False
    assert not state_dir.exists()


def _decoys(tmp_path: Path, state_dir: Path) -> list[Path]:
    return [
        tmp_path / "deck" / "x.json",
        tmp_path / "x.json",
        state_dir / "A.json",
        state_dir / "sub" / "A.json",
        tmp_path / "victim.json",
        state_dir / "...json",
        state_dir / "..json",
        state_dir / ".json",
    ]


@pytest.mark.parametrize(
    "bad_id",
    ["../x", "../../x", "../sessions/A", "sub/A", "absolute", "..", ".", ""],
)
def test_a_malformed_id_touches_nothing(tmp_path: Path, bad_id: str) -> None:
    state_dir = _state_dir(tmp_path)
    if bad_id == "absolute":
        bad_id = str(tmp_path / "victim")
    contents = {
        path: _write(path, state="attention", ts=100, reason="done")
        for path in _decoys(tmp_path, state_dir)
    }

    assert (
        _dismiss(bad_id, AgentState.ATTENTION, AttentionReason.DONE, state_dir=state_dir) is False
    )
    assert not (tmp_path / "deck" / "dismissed").exists()
    for path, before in contents.items():
        assert path.read_bytes() == before, f"{path} was touched for id {bad_id!r}"


@pytest.mark.parametrize("bad_id", ["/", "A/", "/A", "A\x00B", "A\nB"])
def test_ids_no_decoy_can_stand_for_are_refused(tmp_path: Path, bad_id: str) -> None:
    state_dir = _state_dir(tmp_path)
    kept = _write(state_dir / "A.json", state="attention", ts=100, reason="done")

    assert (
        _dismiss(bad_id, AgentState.ATTENTION, AttentionReason.DONE, state_dir=state_dir) is False
    )
    assert (state_dir / "A.json").read_bytes() == kept


def test_a_malformed_file_does_not_raise(tmp_path: Path) -> None:
    state_dir = _state_dir(tmp_path)
    path = state_dir / "A.json"
    path.write_text("{not json")

    assert _dismiss("A", AgentState.ATTENTION, AttentionReason.DONE, state_dir=state_dir) is False
    assert path.read_text() == "{not json"


def test_a_directory_in_place_of_the_file_does_not_raise(tmp_path: Path) -> None:
    state_dir = _state_dir(tmp_path)
    (state_dir / "A.json").mkdir()

    assert _dismiss("A", AgentState.ATTENTION, AttentionReason.DONE, state_dir=state_dir) is False
    assert (state_dir / "A.json").is_dir()


def test_an_unreadable_file_does_not_raise(tmp_path: Path) -> None:
    state_dir = _state_dir(tmp_path)
    path = state_dir / "A.json"
    _write(path, state="attention", ts=100, reason="done")
    path.chmod(0)
    try:
        assert (
            _dismiss("A", AgentState.ATTENTION, AttentionReason.DONE, state_dir=state_dir) is False
        )
        assert path.exists()
    finally:
        path.chmod(0o600)


def test_a_mark_that_cannot_be_written_does_not_raise(tmp_path: Path) -> None:
    state_dir = _state_dir(tmp_path)
    _write(state_dir / "A.json", state="attention", ts=100, reason="done")
    state_dir.parent.chmod(0o500)
    try:
        assert not _dismiss("A", AgentState.ATTENTION, AttentionReason.DONE, state_dir=state_dir)
        assert not _is_hidden(state_dir)
    finally:
        state_dir.parent.chmod(0o700)


def test_an_older_token_hides_neither_a_newer_request_nor_a_newer_end(tmp_path: Path) -> None:
    state_dir = _state_dir(tmp_path)
    for reason in (AttentionReason.PERMISSION, AttentionReason.DONE):
        _write(state_dir / "A.json", state="attention", ts=100.5, reason=reason.value)

        assert not _dismiss(
            "A", AgentState.ATTENTION, reason, state_dir=state_dir, expected_changed_at=100.25
        )
        assert not _is_hidden(state_dir)


def test_a_working_session_is_hidden_even_after_another_tool_call(tmp_path: Path) -> None:
    state_dir = _state_dir(tmp_path)
    _write(state_dir / "A.json", state="working", ts=100.5)

    assert _dismiss("A", AgentState.WORKING, None, state_dir=state_dir, expected_changed_at=100.25)


def test_a_request_during_the_dismiss_stays_shown(tmp_path: Path) -> None:
    working = (AgentState.WORKING, None, 1.0)
    asks = (AgentState.ATTENTION, AttentionReason.PERMISSION, 2.0)
    seen = iter([working, asks])

    target = dismissed.Dismissal(tmp_path / "marks", "A", lambda: next(seen))

    hidden = dismissed.dismiss(target, *working)

    assert not hidden
    assert not dismissed.is_dismissed(tmp_path / "marks", "A")
