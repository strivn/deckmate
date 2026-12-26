from __future__ import annotations

import platform
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

from deckmate.install import installer

from ..conftest import FakeLaunchctl
from ..plugin_machine import Plugin, copy_plugin, plugin_sh

PLUGIN_SH = Path(__file__).resolve().parents[2] / "scripts" / "plugin.sh"
NEEDS_MACOS_26 = "deckmate needs macOS 26 or later."


def _run_setup(
    tmp_path: Path, product_version: str
) -> tuple[subprocess.CompletedProcess[str], Path]:
    home = tmp_path / "home"
    home.mkdir()
    fakes = tmp_path / "fakebin"
    fakes.mkdir()
    scripts = {
        "uname": "echo Darwin",
        "sw_vers": f"echo {product_version}",
        "uv": 'echo "$@" >> "$HOME/uv.log"',
        "jq": "exit 0",
        "xcode-select": "exit 0",
        "rsync": "exit 0",
    }
    for name, body in scripts.items():
        tool = fakes / name
        tool.write_text(f"#!/bin/sh\n{body}\n")
        tool.chmod(0o755)
    env = {"HOME": str(home), "PATH": f"{fakes}:/usr/bin:/bin"}
    result = subprocess.run(
        ["/bin/bash", str(PLUGIN_SH), "setup", "claude"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return result, home


def test_setup_refuses_a_macos_older_than_26(tmp_path: Path) -> None:
    result, home = _run_setup(tmp_path, "15.4")

    assert result.returncode == 1
    assert NEEDS_MACOS_26 in result.stderr
    assert not any(home.iterdir())


def test_clone_install_refuses_a_macos_older_than_26(
    sandbox: Path,
    install_launchctl: FakeLaunchctl,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(platform, "mac_ver", lambda: ("15.4", ("", "", ""), ""))

    with pytest.raises(SystemExit) as refused:
        installer.install(launchctl=install_launchctl)

    assert NEEDS_MACOS_26 in str(refused.value)
    assert not any(sandbox.iterdir())


def test_setup_accepts_macos_26(tmp_path: Path) -> None:
    result, _ = _run_setup(tmp_path, "26.0")

    assert NEEDS_MACOS_26 not in result.stderr


def test_setup_installs_no_development_tools(tmp_path: Path) -> None:
    _, home = _run_setup(tmp_path, "26.0")

    (sync,) = (home / "uv.log").read_text().splitlines()
    assert sync.split()[:3] == ["sync", "--frozen", "--no-dev"]


def test_the_build_tool_and_what_it_needs_have_one_fixed_version() -> None:
    project = tomllib.loads((PLUGIN_SH.parents[1] / "pyproject.toml").read_text())
    pins = [
        *project["build-system"]["requires"],
        *project["tool"]["uv"]["build-constraint-dependencies"],
    ]
    names = {pin.split("==")[0] for pin in pins if "==" in pin}

    assert len(names) == len(pins)
    assert names >= {
        "hatchling",
        "packaging",
        "pathspec",
        "pluggy",
        "tomlkit",
        "trove-classifiers",
    }


def test_a_chat_command_keeps_the_output_of_a_failure(ctx: Plugin) -> None:
    copy_plugin(ctx, "plugin")

    failed = plugin_sh(ctx, "status")
    reported = plugin_sh(ctx, "report", "status")

    assert failed.returncode == 1
    assert reported.returncode == 0
    assert failed.stderr in reported.stdout
    assert "failed with exit code 1" in reported.stdout


def test_a_chat_command_that_works_reports_no_failure(ctx: Plugin) -> None:
    copy_plugin(ctx, "plugin")

    reported = plugin_sh(ctx, "report", "setup", "claude")

    assert "Installed from:" in reported.stdout
    assert "failed" not in reported.stdout


def test_uninstall_names_only_a_copy_that_was_there(ctx: Plugin) -> None:
    copy_plugin(ctx, "plugin")
    plugin_sh(ctx, "setup", "claude")

    first = plugin_sh(ctx, "uninstall")
    second = plugin_sh(ctx, "uninstall")

    assert f"Removed: {ctx.stable}\n" in first.stdout
    assert (second.returncode, second.stdout) == (
        0,
        f"Nothing to remove: there is no {ctx.stable}\n",
    )


def test_uninstall_names_agents_it_cannot_remove(ctx: Plugin) -> None:
    copy_plugin(ctx, "plugin")
    plugin_sh(ctx, "setup", "claude")
    shutil.rmtree(ctx.stable)

    result = plugin_sh(ctx, "uninstall")

    assert result.returncode == 1
    assert "Run setup, then uninstall." in result.stderr


def test_uninstall_keeps_the_copy_that_a_skipped_file_still_calls(ctx: Plugin) -> None:
    copy_plugin(ctx, "clone")
    plugin_sh(ctx, "setup", "clone")
    ctx.settings.parent.chmod(0o500)
    try:
        first = plugin_sh(ctx, "uninstall")
    finally:
        ctx.settings.parent.chmod(0o700)
    kept = (ctx.stable / "hooks" / "deckmate-claude-hooks.sh").is_file()
    second = plugin_sh(ctx, "uninstall")

    assert first.returncode == 1
    assert "Uninstall is not finished" in first.stderr
    assert kept
    assert (second.returncode, ctx.stable.exists()) == (0, False)
