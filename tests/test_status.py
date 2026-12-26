from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path

import pytest

from deckmate import cli
from deckmate.identity import DOCK_LAUNCHD_LABEL, LAUNCHD_LABEL, TRACKER_LAUNCHD_LABEL

from .conftest import FakeLaunchctl, FakeQueryStatus, one_mini
from .sources.test_hooks_deckmate import _SH


def _status(layout: cli.Layout, launchctl: FakeLaunchctl) -> dict[str, str]:
    lines = cli.status(
        layout=layout, launchctl=launchctl, query_status=FakeQueryStatus(clients=1)
    ).splitlines()
    return dict(line.split(": ", 1) for line in lines)


@pytest.mark.parametrize(
    "damaged",
    [
        b'<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>',
        b'<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><array/></plist>',
        b"bplist00",
        b"",
    ],
    ids=["cut-off", "not-a-dict", "cut-off-binary", "empty"],
)
def test_status_reads_a_damaged_deck_agent_as_having_no_home(
    layout: cli.Layout, launchctl: FakeLaunchctl, damaged: bytes
) -> None:
    (layout.launch_agents_dir / f"{LAUNCHD_LABEL}.plist").write_bytes(damaged)
    launchctl.loaded.add(LAUNCHD_LABEL)
    launchctl.running.add(LAUNCHD_LABEL)

    assert _status(layout, launchctl)["deck"] == 'running ("stop deck" turns it off)'


def test_status_names_the_command_that_changes_each_state(
    layout: cli.Layout, launchctl: FakeLaunchctl
) -> None:
    launchctl.loaded |= {DOCK_LAUNCHD_LABEL, TRACKER_LAUNCHD_LABEL}
    launchctl.running |= {TRACKER_LAUNCHD_LABEL}
    assert _status(layout, launchctl) == {
        "tracker": "running (1 client)",
        "deck": 'off ("start deck" turns it on)',
        "dock": 'quit until the next login ("start dock" opens it)',
    }

    launchctl.running = {DOCK_LAUNCHD_LABEL, LAUNCHD_LABEL}
    assert _status(layout, launchctl) == {
        "tracker": "off (starts by itself with the dock or the deck)",
        "deck": 'running ("stop deck" turns it off)',
        "dock": 'running ("stop dock" turns it off)',
    }

    launchctl.loaded.clear()
    assert _status(layout, launchctl)["tracker"] == (
        'off ("start dock" or "start deck" installs it)'
    )


@pytest.fixture
def jq_paths(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    paths: list[str] = []

    def which(_name: str, *, path: str) -> str:
        paths.append(path)
        return "/usr/bin/jq"

    monkeypatch.setattr(shutil, "which", which)
    return paths


def test_a_working_mac_has_no_problems(jq_paths: list[str], tmp_path: Path) -> None:
    assert cli.problems(deck_is_on=True, state_root=tmp_path, find_minis=one_mini) == []


def test_jq_is_looked_for_where_the_hook_looks(jq_paths: list[str], tmp_path: Path) -> None:
    cli.problems(deck_is_on=False, state_root=tmp_path, find_minis=one_mini)

    assert jq_paths == re.findall(r"^export PATH=(.*)$", _SH.read_text(), re.MULTILINE)


def test_a_missing_jq_is_named_with_its_fix(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name, *, path: None)

    (problem,) = cli.problems(deck_is_on=False, state_root=tmp_path, find_minis=one_mini)

    assert "brew install jq" in problem


@pytest.mark.usefixtures("jq_paths")
def test_a_deck_that_is_on_without_a_mini_is_a_problem(tmp_path: Path) -> None:
    (problem,) = cli.problems(deck_is_on=True, state_root=tmp_path, find_minis=lambda: 0)

    assert "No Stream Deck Mini found" in problem
    assert cli.problems(deck_is_on=False, state_root=tmp_path, find_minis=lambda: 0) == []


@pytest.mark.usefixtures("jq_paths")
def test_a_missing_hidapi_is_named_with_its_fix(tmp_path: Path) -> None:
    def no_hidapi() -> int:
        raise SystemExit("hidapi not found: brew install hidapi")

    (problem,) = cli.problems(deck_is_on=True, state_root=tmp_path, find_minis=no_hidapi)

    assert "brew install hidapi" in problem


@pytest.mark.usefixtures("jq_paths")
def test_only_a_recent_hook_error_is_named(tmp_path: Path) -> None:
    errors = tmp_path / "hook-errors.log"

    def found() -> list[str]:
        return cli.problems(deck_is_on=False, state_root=tmp_path, find_minis=one_mini)

    errors.write_text("")
    assert found() == []

    errors.write_text("first\nsecond \x1b[31mred\n")
    (problem,) = found()
    assert "second [31mred" in problem
    assert "first" not in problem

    two_days_ago = time.time() - 2 * 24 * 60 * 60
    os.utime(errors, (two_days_ago, two_days_ago))
    assert found() == []


def test_the_status_command_prints_the_problems_of_a_deck_that_quit(
    layout: cli.Layout,
    launchctl: FakeLaunchctl,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    launchctl.loaded.add(LAUNCHD_LABEL)
    monkeypatch.setattr(cli, "SubprocessLaunchctl", lambda: launchctl)
    monkeypatch.setattr(cli, "default_layout", lambda: layout)
    monkeypatch.setattr(cli, "problems", lambda *, deck_is_on, **_: [f"deck on: {deck_is_on}"])

    assert cli.main(["status"]) == 0

    assert "Problem: deck on: True" in capsys.readouterr().out
