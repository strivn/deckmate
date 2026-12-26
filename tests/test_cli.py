from __future__ import annotations

import dataclasses
import functools
import plistlib
import stat
from collections.abc import Callable
from pathlib import Path

import pytest

from deckmate import cli, launchd
from deckmate.deck import main
from deckmate.identity import LAUNCHD_LABEL, TRACKER_LAUNCHD_LABEL
from deckmate.install import installer

from .conftest import (
    BOOTOUT_IN_PROGRESS,
    DOCK_LAUNCHD_LABEL,
    OLD_MARKER,
    TEST_AGENT,
    FakeBuildDock,
    FakeClock,
    FakeExtractIcons,
    FakeLaunchctl,
    agent_plist,
    agents_in,
    call_index,
    mark_agent_as_older,
    one_mini,
    scripted_launchctl,
    socket_path_of_length,
)

_FRONT_END_LABELS = {"deck": LAUNCHD_LABEL, "dock": DOCK_LAUNCHD_LABEL}


@pytest.fixture
def start(
    layout: cli.Layout,
    launchctl: FakeLaunchctl,
    build_dock: FakeBuildDock,
    extract_icons: FakeExtractIcons,
) -> Callable[..., None]:
    return functools.partial(
        cli.start,
        layout=layout,
        launchctl=launchctl,
        build_dock=build_dock,
        extract_icons=extract_icons,
        find_minis=one_mini,
    )


def _with_socket(layout: cli.Layout, path: Path) -> tuple[cli.Layout, FakeLaunchctl]:
    launchctl = FakeLaunchctl(socket_dir=path.parent, launch_agents_dir=layout.launch_agents_dir)
    return dataclasses.replace(layout, lease_socket_path=path), launchctl


@pytest.mark.parametrize("target", ["deck", "dock"])
def test_a_lease_socket_path_of_103_bytes_is_accepted(
    start: Callable[..., None], layout: cli.Layout, socket_root: Path, target: str
) -> None:
    fitting, launchctl = _with_socket(layout, socket_path_of_length(socket_root, 103))

    start(target, layout=fitting, launchctl=launchctl)

    assert {_FRONT_END_LABELS[target], TRACKER_LAUNCHD_LABEL} <= launchctl.loaded


@pytest.mark.parametrize("existing_mode", [None, 0o755], ids=["no-folder", "open-folder"])
@pytest.mark.parametrize("target", ["deck", "dock"])
def test_the_lease_socket_is_private_before_the_tracker_loads(
    start: Callable[..., None],
    layout: cli.Layout,
    launchctl: FakeLaunchctl,
    target: str,
    existing_mode: int | None,
) -> None:
    socket_dir = layout.lease_socket_path.parent
    if existing_mode is not None:
        socket_dir.mkdir()
        socket_dir.chmod(existing_mode)

    start(target)

    assert launchctl.socket_dir_mode_at_load[TRACKER_LAUNCHD_LABEL] == 0o700
    agent = agents_in(layout.launch_agents_dir)[TRACKER_LAUNCHD_LABEL]
    assert agent["Sockets"]["Lease"]["SockPathMode"] == stat.S_IRUSR | stat.S_IWUSR


@pytest.mark.parametrize("target", ["deck", "dock"])
def test_a_lease_socket_path_of_104_bytes_is_refused_before_anything_changes(
    start: Callable[..., None], layout: cli.Layout, socket_root: Path, target: str
) -> None:
    socket_path = socket_path_of_length(socket_root, 104)
    too_long, launchctl = _with_socket(layout, socket_path)

    with pytest.raises(SystemExit, match="104 bytes"):
        start(target, layout=too_long, launchctl=launchctl)

    assert launchctl.calls == []
    assert list(layout.launch_agents_dir.iterdir()) == []
    assert not socket_path.parent.exists()


def test_starting_something_already_running_reloads_it_for_the_deck(
    start: Callable[..., None], layout: cli.Layout, launchctl: FakeLaunchctl
) -> None:
    start("deck")
    assert TRACKER_LAUNCHD_LABEL in agents_in(layout.launch_agents_dir), (
        "start deck wrote no tracker LaunchAgent"
    )
    for label in (LAUNCHD_LABEL, TRACKER_LAUNCHD_LABEL):
        mark_agent_as_older(layout, label)
    launchctl.calls.clear()
    launchctl.plist_at_bootout.clear()

    start("deck")

    first_load = min(i for i, (verb, _) in enumerate(launchctl.calls) if verb == "bootstrap")
    assert call_index(launchctl, "bootout", LAUNCHD_LABEL) < first_load
    assert call_index(launchctl, "bootout", TRACKER_LAUNCHD_LABEL) < first_load
    assert call_index(launchctl, "bootstrap", TRACKER_LAUNCHD_LABEL) < call_index(
        launchctl, "bootstrap", LAUNCHD_LABEL
    )
    agents = agents_in(layout.launch_agents_dir)
    for label in (LAUNCHD_LABEL, TRACKER_LAUNCHD_LABEL):
        before = launchctl.plist_at_bootout[label]
        assert before is not None, f"{label}'s LaunchAgent was gone when it was unloaded"
        assert plistlib.loads(before).get(OLD_MARKER) is True
        assert OLD_MARKER not in agents[label], f"{label}'s LaunchAgent was not rewritten"
        assert launchctl.is_loaded(label)
    assert launchctl.bootstrapped_while_loaded == []


def test_the_deck_commands_leave_the_dock_alone(
    start: Callable[..., None], layout: cli.Layout, launchctl: FakeLaunchctl
) -> None:
    start("dock")
    launchctl.calls.clear()

    start("deck")
    cli.stop("deck", layout=layout, launchctl=launchctl)

    assert DOCK_LAUNCHD_LABEL not in {label for _, label in launchctl.calls}
    assert {DOCK_LAUNCHD_LABEL, TRACKER_LAUNCHD_LABEL} <= launchctl.loaded
    assert {DOCK_LAUNCHD_LABEL, TRACKER_LAUNCHD_LABEL} <= set(agents_in(layout.launch_agents_dir))


@pytest.mark.parametrize("target", ["deck", "dock"])
def test_start_and_stop_say_what_they_did(
    start: Callable[..., None],
    layout: cli.Layout,
    launchctl: FakeLaunchctl,
    capsys: pytest.CaptureFixture[str],
    target: str,
) -> None:
    start(target)
    assert f"The {target} is on. It starts again at every login." in capsys.readouterr().out

    cli.stop(target, layout=layout, launchctl=launchctl)
    assert capsys.readouterr().out == f"The {target} is off and stays off after a login.\n"

    cli.stop(target, layout=layout, launchctl=launchctl)
    assert capsys.readouterr().out == f"The {target} was not on.\n"


@pytest.fixture
def daemon_runs(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    runs: list[bool] = []
    monkeypatch.setattr(main, "main", lambda *, home: runs.append(home))
    monkeypatch.delenv("XPC_SERVICE_NAME", raising=False)
    return runs


def test_a_bare_command_prints_its_help(
    daemon_runs: list[bool], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main([]) == 0

    assert "usage: deckmate" in capsys.readouterr().out
    assert daemon_runs == []


@pytest.mark.parametrize("home", [False, True])
def test_the_deck_agent_runs_the_daemon(daemon_runs: list[bool], home: bool) -> None:
    agent = plistlib.loads(installer.build_plist(Path("/repo"), home=home))

    assert cli.main(agent["ProgramArguments"][1:]) == 0

    assert daemon_runs == [home]


@pytest.mark.parametrize("arguments", [[], ["--home"]])
def test_an_agent_of_an_earlier_version_still_runs_the_daemon(
    daemon_runs: list[bool], arguments: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XPC_SERVICE_NAME", LAUNCHD_LABEL)

    assert cli.main(arguments) == 0

    assert daemon_runs == [bool(arguments)]


def test_a_bare_home_option_names_the_right_command(
    daemon_runs: list[bool], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        cli.main(["--home"])

    assert "deckmate start deck --home" in capsys.readouterr().err
    assert daemon_runs == []


def test_unloading_an_agent_that_is_not_loaded_is_fine(
    monkeypatch: pytest.MonkeyPatch, clock: FakeClock
) -> None:
    scripted_launchctl(monkeypatch, loaded=False)

    launchd.SubprocessLaunchctl(clock=clock).bootout(TEST_AGENT)

    assert clock.elapsed() < 5.0


def test_an_agent_still_listed_after_5_seconds_is_an_error_while_in_progress(
    monkeypatch: pytest.MonkeyPatch, clock: FakeClock
) -> None:
    launchctl = scripted_launchctl(
        monkeypatch, listed_polls=None, bootout_answer=BOOTOUT_IN_PROGRESS
    )

    with pytest.raises(SystemExit) as excinfo:
        launchd.SubprocessLaunchctl(clock=clock).bootout(TEST_AGENT)

    assert TEST_AGENT in str(excinfo.value.code)
    waited = clock.elapsed()
    assert 4.9 <= waited <= 6.0, f"gave up after {waited:.2f} s, expected about 5 s"
    assert launchctl.prints_since_first_bootout() >= 2, "never re-checked the agent"


def test_unloading_returns_only_once_launchd_no_longer_lists_the_agent(
    monkeypatch: pytest.MonkeyPatch, clock: FakeClock
) -> None:
    launchctl = scripted_launchctl(monkeypatch, listed_polls=3, bootout_answer=BOOTOUT_IN_PROGRESS)

    launchd.SubprocessLaunchctl(clock=clock).bootout(TEST_AGENT)

    assert launchctl.prints_since_first_bootout() == 4


def test_a_load_that_launchctl_refuses_is_reported(
    monkeypatch: pytest.MonkeyPatch, clock: FakeClock, tmp_path: Path
) -> None:
    refusal = "Bootstrap failed: 5: Input/output error"
    scripted_launchctl(monkeypatch, loaded=False, bootstrap_answer=(5, refusal + "\n"))

    with pytest.raises(SystemExit) as excinfo:
        launchd.SubprocessLaunchctl(clock=clock).bootstrap(agent_plist(tmp_path))

    message = str(excinfo.value.code)
    assert [part in message for part in (TEST_AGENT, "(5)", refusal)] == [True] * 3


def test_loading_an_agent_that_is_not_loaded_succeeds(
    monkeypatch: pytest.MonkeyPatch, clock: FakeClock, tmp_path: Path
) -> None:
    launchctl = scripted_launchctl(monkeypatch, loaded=False)

    launchd.SubprocessLaunchctl(clock=clock).bootstrap(agent_plist(tmp_path))

    assert launchctl.verbs.count("bootstrap") == 1
