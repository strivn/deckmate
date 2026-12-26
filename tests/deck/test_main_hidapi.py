import logging
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any, NoReturn

import pytest
from StreamDeck.DeviceManager import ProbeError

from deckmate import cli
from deckmate.deck import main

from ..conftest import (
    FakeBuildDock,
    FakeDeviceManager,
    FakeExtractIcons,
    FakeLaunchctl,
    FakeMini,
    agents_in,
)


def test_importing_the_daemon_puts_homebrew_on_the_library_fallback_path() -> None:
    code = "import os, deckmate.deck.main; print(os.environ['DYLD_FALLBACK_LIBRARY_PATH'])"
    out = subprocess.run(
        [sys.executable, "-c", code], env={}, capture_output=True, text=True, check=True
    ).stdout.strip()

    assert out.split(":") == ["/opt/homebrew/lib", "/usr/local/lib", "/usr/lib"]


def test_a_path_the_user_set_is_kept() -> None:
    code = "import os, deckmate.deck.main; print(os.environ['DYLD_FALLBACK_LIBRARY_PATH'])"
    out = subprocess.run(
        [sys.executable, "-c", code],
        env={"DYLD_FALLBACK_LIBRARY_PATH": "/opt/custom/lib"},
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    assert out == "/opt/custom/lib"


def test_missing_hidapi_logs_the_fix_and_exits_cleanly(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def _no_hid_library() -> None:
        raise ProbeError("Probe failed to find any functional HID backend.", [])

    monkeypatch.setattr(signal, "signal", lambda _signum, _handler: None)
    monkeypatch.setattr(main, "DeviceManager", _no_hid_library)
    caplog.set_level(logging.ERROR, logger="deckmate")

    assert main.main() is None

    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert "brew install hidapi" in errors[0]


def _probe_result(monkeypatch: pytest.MonkeyPatch, returncode: int, stderr: str) -> list[object]:
    environments: list[object] = []

    def run(
        argv: list[str], *, env: object, **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        environments.append(env)
        return subprocess.CompletedProcess(argv, returncode, "2\n", stderr)

    monkeypatch.setattr(subprocess, "run", run)
    return environments


def test_start_deck_without_hidapi_names_the_fix_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch,
    layout: cli.Layout,
    launchctl: FakeLaunchctl,
    build_dock: FakeBuildDock,
    extract_icons: FakeExtractIcons,
) -> None:
    _probe_result(monkeypatch, 1, "StreamDeck.DeviceManager.ProbeError: no HID backend")

    with pytest.raises(SystemExit, match="brew install hidapi"):
        cli.start(
            "deck",
            layout=layout,
            launchctl=launchctl,
            build_dock=build_dock,
            extract_icons=extract_icons,
            find_minis=cli.find_minis,
        )

    assert launchctl.calls == []
    assert agents_in(layout.launch_agents_dir) == {}


def test_start_dock_does_not_look_for_hidapi(
    layout: cli.Layout,
    launchctl: FakeLaunchctl,
    build_dock: FakeBuildDock,
    extract_icons: FakeExtractIcons,
) -> None:
    def no_hidapi() -> NoReturn:
        raise SystemExit("hidapi not found")

    cli.start(
        "dock",
        layout=layout,
        launchctl=launchctl,
        build_dock=build_dock,
        extract_icons=extract_icons,
        find_minis=no_hidapi,
    )

    assert launchctl.is_loaded("com.strivn.deckmate.dock")


def test_the_check_sees_what_launchd_gives_the_daemon(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DYLD_FALLBACK_LIBRARY_PATH", "/only/in/this/shell")
    environments = _probe_result(monkeypatch, 0, "")

    assert cli.find_minis() == 2

    assert len(environments) == 1
    assert isinstance(environments[0], dict)
    assert set(environments[0]) == {"HOME", "PATH"}


def test_a_daemon_that_does_not_start_is_not_blamed_on_hidapi(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _probe_result(monkeypatch, 1, "ModuleNotFoundError: No module named 'PIL'")

    with pytest.raises(SystemExit, match="No module named 'PIL'") as stopped:
        cli.find_minis()

    assert "hidapi" not in str(stopped.value)


def test_the_probe_ends_in_a_probe_error_without_the_library(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    real_run = subprocess.run

    def run_without_libraries(
        argv: list[str], *, env: dict[str, str], **kwargs: Any
    ) -> subprocess.CompletedProcess[str]:
        return real_run(argv, env=env | {"DYLD_FALLBACK_LIBRARY_PATH": str(tmp_path)}, **kwargs)

    monkeypatch.setattr(subprocess, "run", run_without_libraries)

    with pytest.raises(SystemExit, match="brew install hidapi"):
        cli.find_minis()


def test_the_check_runs_nothing_from_the_current_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "deckmate").mkdir()
    (tmp_path / "deckmate" / "__init__.py").write_text("raise RuntimeError('ran this folder')")
    monkeypatch.chdir(tmp_path)

    try:
        cli.find_minis()
    except SystemExit as stopped:
        assert "ran this folder" not in str(stopped)


def test_only_a_mini_counts_as_a_deck(deck: FakeMini) -> None:
    class Xl(FakeMini):
        def deck_type(self) -> str:
            return "Stream Deck XL"

    manager: Any = FakeDeviceManager([[Xl(), deck]])

    assert main.minis(manager) == [deck]
