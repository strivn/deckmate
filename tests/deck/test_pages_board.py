from __future__ import annotations

from pathlib import Path

import pytest

from deckmate.deck import character_keys
from deckmate.deck.keys import State
from deckmate.deck.pages import animated_claude_keys, render_claude
from deckmate.state import Status, Surface

from ..conftest import FakeMini, hex_rgb, make_entry, on_keys, real_style_json, record_render


def test_animated_claude_keys_include_idle() -> None:
    sessions = (
        make_entry("a", status=Status.WORKING),
        make_entry("b", status=Status.IDLE),
        make_entry("c", status=Status.PLANNING),
        make_entry("d", status=Status.PERMISSION),
    )
    assert animated_claude_keys(State(keys=on_keys(*sessions))) == {0, 1, 2, 3}


def test_empty_slots_do_not_animate() -> None:
    keys = (None, make_entry("s1"), None, None, None, None)
    assert animated_claude_keys(State(keys=keys)) == {1}


def test_render_claude_paints_sessions_and_empty_slots(deck: FakeMini) -> None:
    state = State(keys=on_keys(make_entry("a1")))
    out = render_claude(deck, state)
    assert set(out) == set(range(6))
    assert all(out[k] for k in out)
    empty = out[5]
    assert out[0] != empty
    assert out[1] == empty


def test_render_claude_all_empty_when_no_sessions(deck: FakeMini) -> None:
    out = render_claude(deck, State())
    assert set(out) == set(range(6))
    assert len(set(out.values())) == 1


def test_render_claude_draws_each_key_from_its_status(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    entry = make_entry("s1", surface=Surface.APP, status=Status.ERROR)
    drawn = record_render(monkeypatch)
    render_claude(deck, State(keys=on_keys(entry)))
    assert drawn.colours == [hex_rgb(real_style_json()["colours"]["deck"]["error"])]
