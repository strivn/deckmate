from __future__ import annotations

import json
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

import pytest

from deckmate.deck import home, pages
from deckmate.deck.actions import dispatch
from deckmate.deck.home import HOME_LAYOUT, HomeKey
from deckmate.deck.keys import State
from deckmate.state import Mode

from ..conftest import FakeClock, FakeMini, start_daemon


def _write(path: Path, content: object) -> None:
    path.write_text(content if isinstance(content, str) else json.dumps(content))
    path.chmod(0o600)


def test_without_a_file_the_default_applies_and_nothing_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert home.layout() == HOME_LAYOUT
    assert caplog.records == []


def test_the_file_names_the_apps_of_the_keys(home_file: Path) -> None:
    _write(
        home_file,
        {
            "1": {"app": "Safari"},
            "2": {"media": "Spotify"},
            "3": {"app": "Visual Studio Code", "label": "VS Code"},
            "5": {"app": "Music", "label": "Songs"},
            "6": {"app": "Notes"},
        },
    )

    assert home.layout() == {
        0: HomeKey(label="Safari", icon="safari", app="Safari"),
        1: HomeKey(label="Spotify", media="Spotify"),
        2: HomeKey(label="VS Code", app="Visual Studio Code"),
        4: HomeKey(label="Songs", app="Music"),
        5: HomeKey(label="Notes", app="Notes"),
    }


def test_the_keys_draw_and_open_what_the_file_names(
    home_file: Path, deck: FakeMini, clock: FakeClock
) -> None:
    _write(home_file, {"1": {"app": "Notes"}})
    pages.render_home.cache_clear()

    page = pages.render_home(deck)
    blank = pages.render_blank(deck)
    assert page == blank | {0: pages._text_tile_bytes(deck, "Notes")}

    done = CompletedProcess(["open"], 0, "", "")
    with patch("deckmate.deck.actions.subprocess.run", return_value=done) as run:
        for key in range(6):
            dispatch(State(mode=Mode.HOME), key, clock=clock)
        clock.advance(0.0)
    assert [call.args[0] for call in run.call_args_list] == [["open", "-a", "Notes"]]


@pytest.mark.parametrize(
    "content",
    [
        "{",
        "[]",
        {"0": {"app": "Notes"}},
        {"7": {"app": "Notes"}},
        {"one": {"app": "Notes"}},
        {"1": "Notes"},
        {"1": {}},
        {"1": {"label": "Notes"}},
        {"1": {"app": "Notes", "media": "Music"}},
        {"1": {"app": "Notes", "run": "ls"}},
        {"1": {"app": ""}},
        {"1": {"app": 5}},
        {"1": {"app": "No\ntes"}},
        {"1": {"media": 'Music" to quit --'}},
        {"1": {"media": "Music\\"}},
        {"1": {"app": "Notes"}, "2": {"app": ""}},
    ],
)
def test_a_wrong_file_is_named_in_the_log_and_the_default_applies(
    home_file: Path, caplog: pytest.LogCaptureFixture, content: object
) -> None:
    _write(home_file, content)

    assert home.layout() == HOME_LAYOUT
    assert home.layout() == HOME_LAYOUT
    assert len(caplog.records) == 1
    assert str(home_file) in caplog.text


def test_a_file_that_others_can_write_is_not_used(
    home_file: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _write(home_file, {"1": {"app": "Notes"}})
    home_file.chmod(0o666)

    assert home.layout() == HOME_LAYOUT
    assert "only you may own and write it and its folder" in caplog.text


def test_a_link_to_a_missing_file_is_named_in_the_log(
    home_file: Path, caplog: pytest.LogCaptureFixture
) -> None:
    home_file.symlink_to(home_file.parent / "missing.json")

    assert home.layout() == HOME_LAYOUT
    assert str(home_file) in caplog.text


@pytest.mark.parametrize("with_home", [True, False])
def test_the_layout_is_read_before_the_deck_is_looked_for(
    monkeypatch: pytest.MonkeyPatch, with_home: bool
) -> None:
    start_daemon(monkeypatch, home=with_home)
    assert home.layout.cache_info().currsize == (1 if with_home else 0)
