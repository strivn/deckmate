from __future__ import annotations

import io
import plistlib
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from deckmate import cli, launchd
from deckmate.deck import actions, main, pages, render
from deckmate.deck.keys import State
from deckmate.identity import LAUNCHD_LABEL
from deckmate.install import installer
from deckmate.state import Mode

from ..conftest import (
    FakeBuildDock,
    FakeExtractIcons,
    FakeLaunchctl,
    FakeMini,
    FakeQueryStatus,
    agents_in,
    make_entry,
    one_mini,
    start_daemon,
)
from ..plugin_machine import Plugin, copy_plugin, plugin_sh


@pytest.fixture(autouse=True)
def _daemon_globals(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "_state", State())
    monkeypatch.setattr(main, "_home", False)


def _is_all_black(image_bytes: bytes) -> bool:
    with Image.open(io.BytesIO(image_bytes)) as image:
        return image.convert("L").getextrema() == (0, 0)


def _deck_arguments(layout: cli.Layout) -> list[str]:
    return list(agents_in(layout.launch_agents_dir)[LAUNCHD_LABEL]["ProgramArguments"])


def _start_deck(
    layout: cli.Layout,
    launchctl: FakeLaunchctl,
    build_dock: FakeBuildDock,
    extract_icons: FakeExtractIcons,
    *,
    home: bool,
) -> None:
    cli.start(
        "deck",
        layout=layout,
        launchctl=launchctl,
        build_dock=build_dock,
        extract_icons=extract_icons,
        find_minis=one_mini,
        home=home,
    )


@pytest.mark.parametrize(
    ("has_entry", "home", "mode"),
    [
        (False, False, "blank"),
        (False, True, "home"),
        (True, False, "claude"),
        (True, True, "claude"),
    ],
)
def test_mode_for(has_entry: bool, home: bool, mode: str) -> None:
    entries = (make_entry("s1"),) if has_entry else ()

    assert main._mode_for(entries, home=home).value == mode


@pytest.mark.parametrize("home", [False, True])
def test_without_a_tracker_the_first_key_says_so(
    monkeypatch: pytest.MonkeyPatch, deck: FakeMini, home: bool
) -> None:
    start_daemon(monkeypatch, home=home)
    main._publish((make_entry("s1"),))
    main._publish(None)

    images = main._render_for(deck, main._state)
    blank = pages.render_blank(deck)
    assert images[0] == pages._text_tile_bytes(deck, "not connected")
    assert images[0] != blank[0]
    assert {key: images[key] for key in range(1, 6)} == {key: blank[key] for key in range(1, 6)}
    assert main._state.keys == (None,) * 6

    main._publish(())
    assert main._state.mode is (Mode.HOME if home else Mode.BLANK)


def test_the_not_connected_sign_fits_on_a_key(deck: FakeMini) -> None:
    assert not render.caption_scrolls("not connected", deck.key_image_format()["size"][0])


def test_blank_page_is_six_identical_dark_keys(deck: FakeMini) -> None:
    images = pages.render_blank(deck)

    assert set(images) == set(range(6))
    assert len(set(images.values())) == 1
    assert _is_all_black(images[0])


def test_with_no_session_running_the_keys_are_blank(
    monkeypatch: pytest.MonkeyPatch, deck: FakeMini
) -> None:
    start_daemon(monkeypatch)

    assert main._state.mode is Mode.BLANK
    assert main._render_for(deck, main._state) == pages.render_blank(deck)


def test_a_press_on_a_blank_key_does_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[list[str]] = []

    def _record(argv: list[str], *_args: object, **_kwargs: object) -> None:
        ran.append(argv)

    monkeypatch.setattr(subprocess, "run", _record)
    blank = State(mode=Mode.BLANK)

    for key in range(6):
        actions.dispatch(blank, key)

    assert ran == []
    assert blank == State(mode=Mode.BLANK)


def test_starting_the_deck_with_the_home_option_shows_the_launcher_when_idle(
    monkeypatch: pytest.MonkeyPatch, deck: FakeMini
) -> None:
    start_daemon(monkeypatch, home=True)

    assert main._state.mode is Mode.HOME
    assert main._render_for(deck, main._state) == pages.render_home(deck)


def test_starting_the_deck_again_without_the_option_turns_the_launcher_off(
    layout: cli.Layout,
    launchctl: FakeLaunchctl,
    build_dock: FakeBuildDock,
    extract_icons: FakeExtractIcons,
) -> None:
    _start_deck(layout, launchctl, build_dock, extract_icons, home=True)
    assert "--home" in _deck_arguments(layout)

    _start_deck(layout, launchctl, build_dock, extract_icons, home=False)

    assert "--home" not in _deck_arguments(layout)


def test_reinstall_keeps_the_home_option(sandbox: Path, install_launchctl: FakeLaunchctl) -> None:
    plist_path = launchd.plist_path(launchd.agents_dir(), LAUNCHD_LABEL)
    plist_path.parent.mkdir(parents=True)
    plist_path.write_bytes(installer.build_plist(installer.REPO_DIR, home=True))

    installer.install(launchctl=install_launchctl)

    arguments = plistlib.loads(plist_path.read_bytes())["ProgramArguments"]
    assert "--home" in arguments


def test_status_names_the_home_option(
    layout: cli.Layout,
    launchctl: FakeLaunchctl,
    build_dock: FakeBuildDock,
    extract_icons: FakeExtractIcons,
) -> None:
    query_status = FakeQueryStatus(clients=0)

    def _status() -> list[str]:
        return cli.status(
            layout=layout, launchctl=launchctl, query_status=query_status
        ).splitlines()

    _start_deck(layout, launchctl, build_dock, extract_icons, home=True)
    launchctl.running.add(LAUNCHD_LABEL)
    with_home = _status()
    _start_deck(layout, launchctl, build_dock, extract_icons, home=False)
    launchctl.running.add(LAUNCHD_LABEL)
    without_home = _status()

    assert 'deck: running with Home ("stop deck" turns it off)' in with_home
    assert 'deck: running ("stop deck" turns it off)' in without_home


def test_the_home_option_is_refused_for_the_dock(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as refused:
        cli.main(["start", "dock", "--home"])

    assert refused.value.code == 2
    assert "--home applies to the deck only" in capsys.readouterr().err


def test_start_with_home_extracts_icons(
    layout: cli.Layout,
    launchctl: FakeLaunchctl,
    build_dock: FakeBuildDock,
    extract_icons: FakeExtractIcons,
) -> None:
    _start_deck(layout, launchctl, build_dock, extract_icons, home=True)

    assert extract_icons.calls == 1


def test_start_without_home_extracts_no_icons(
    layout: cli.Layout,
    launchctl: FakeLaunchctl,
    build_dock: FakeBuildDock,
    extract_icons: FakeExtractIcons,
) -> None:
    cli.start(
        "deck",
        layout=layout,
        launchctl=launchctl,
        build_dock=build_dock,
        extract_icons=extract_icons,
        find_minis=one_mini,
    )

    assert extract_icons.calls == 0


def test_setup_extracts_no_app_icons(ctx: Plugin) -> None:
    copy_plugin(ctx, "plugins/cache/deckmate/0.1.0")
    assert ctx.plugin_root is not None
    marker = ctx.scratch / "icons-extracted"
    stub = ctx.plugin_root / "scripts" / "extract_icons.sh"
    stub.write_text(f"#!/bin/bash\ntouch {marker}\n")

    result = plugin_sh(ctx, "setup", "claude")

    assert result.returncode == 0, result.stderr
    assert not marker.exists()
