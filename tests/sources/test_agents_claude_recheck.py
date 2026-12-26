from __future__ import annotations

import os
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from deckmate.sources import sessions
from deckmate.sources.agents import claude


@pytest.fixture
def state_dir(tmp_path: Path) -> Path:
    state = tmp_path / "deck" / "sessions"
    state.mkdir(parents=True)
    (state.parent / "renamed").mkdir()
    return state


def _flag(state_dir: Path, sid: str, age_seconds: float = 0.0) -> Path:
    flag = state_dir.parent / "renamed" / sid
    flag.touch()
    stamp = time.time() - age_seconds
    os.utime(flag, (stamp, stamp))
    return flag


def test_no_flags_ask_for_no_recheck(state_dir: Path) -> None:
    assert claude.recheck_seconds(state_dir=state_dir) is None


def test_a_fresh_flag_asks_for_a_recheck_in_one_second(state_dir: Path) -> None:
    _flag(state_dir, "s1")
    assert claude.recheck_seconds(state_dir=state_dir) == 1.0


def test_a_29_second_old_flag_still_asks(state_dir: Path) -> None:
    _flag(state_dir, "s1", age_seconds=29.0)
    assert claude.recheck_seconds(state_dir=state_dir) == 1.0


def test_a_31_second_old_flag_asks_for_nothing(state_dir: Path) -> None:
    _flag(state_dir, "s1", age_seconds=31.0)
    assert claude.recheck_seconds(state_dir=state_dir) is None


def test_one_fresh_flag_among_stale_ones_still_asks(state_dir: Path) -> None:
    _flag(state_dir, "old1", age_seconds=31.0)
    _flag(state_dir, "old2", age_seconds=120.0)
    _flag(state_dir, "new", age_seconds=1.0)
    assert claude.recheck_seconds(state_dir=state_dir) == 1.0


def test_a_missing_renamed_dir_asks_for_nothing(tmp_path: Path) -> None:
    state = tmp_path / "deck" / "sessions"
    state.mkdir(parents=True)
    assert claude.recheck_seconds(state_dir=state) is None


def test_a_missing_state_root_asks_for_nothing(tmp_path: Path) -> None:
    assert claude.recheck_seconds(state_dir=tmp_path / "nowhere" / "sessions") is None


@pytest.fixture
def unreadable_flags(state_dir: Path) -> Iterator[Path]:
    _flag(state_dir, "s1")
    flags = state_dir.parent / "renamed"
    flags.chmod(0o000)
    try:
        yield state_dir
    finally:
        flags.chmod(0o700)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any dir")
def test_an_unreadable_renamed_dir_asks_for_nothing_and_does_not_raise(
    unreadable_flags: Path,
) -> None:
    assert claude.recheck_seconds(state_dir=unreadable_flags) is None


def _source(recheck: float | None) -> Any:
    return SimpleNamespace(recheck_seconds=lambda: recheck)


def test_sessions_asks_for_a_recheck_when_an_agent_does(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sessions, "_SOURCES", (_source(None), _source(1.0)))
    assert sessions.recheck_seconds() == 1.0


def test_sessions_asks_for_nothing_when_no_agent_does(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sessions, "_SOURCES", (_source(None), _source(None)))
    assert sessions.recheck_seconds() is None
