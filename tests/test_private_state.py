from __future__ import annotations

import json
import os
import plistlib
import shlex
import shutil
import stat
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from deckmate import cli, identity
from deckmate.install import installer
from deckmate.install.claude import build_hooks, plugin_hooks_json

from .conftest import (
    REAL_LEGACY_TMP_PATHS,
    FakeBuildDock,
    FakeExtractIcons,
    FakeLaunchctl,
    one_mini,
)
from .sources.test_hooks_deckmate import _SH, _fake_launchctl, _run

_SESSION_ID = "abc123"
_STOP_PAYLOAD = json.dumps({"session_id": _SESSION_ID, "hook_event_name": "Stop"})
_SUPPORT = Path("Library") / "Application Support" / "strivn.deckmate"


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _run_hook_command(command: str, tmp_path: Path, home: Path) -> None:
    env = {
        "PATH": _fake_launchctl(tmp_path, running=True),
        "HOME": str(home),
        "CLAUDE_PLUGIN_ROOT": str(_SH.parents[1]),
    }
    result = subprocess.run(
        ["/bin/sh", "-c", command],
        input=_STOP_PAYLOAD,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_hook_state_is_written_under_the_users_library_folder(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / _SUPPORT / "state").mkdir(parents=True)

    _run_hook_command(f"{_SH} attention done", tmp_path, home)

    assert (home / _SUPPORT / "state" / "sessions" / f"{_SESSION_ID}.json").is_file()


def test_the_state_folder_and_every_file_in_it_are_readable_by_the_owner_only(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    state = home / _SUPPORT / "state"
    state.mkdir(parents=True)
    _run_hook_command(f"{_SH} working", tmp_path, home)

    created = list(state.rglob("*"))
    assert len(created) == 2, "the hook wrote nothing to check"
    for path in created:
        assert _mode(path) == (0o700 if path.is_dir() else 0o600), path

    for folder in (identity.STATE_ROOT, identity.LOG_DIR):
        folder.mkdir(parents=True)
        folder.chmod(0o755)
    installer.prepare_private_dirs()
    assert _mode(identity.STATE_ROOT) == 0o700
    assert _mode(identity.LOG_DIR) == 0o700


def test_logs_are_written_under_the_users_logs_folder(layout: cli.Layout) -> None:
    plists = [
        plistlib.loads(installer.build_plist(layout.repo_dir)),
        plistlib.loads(
            installer.tracker_plist(repo_dir=layout.repo_dir, socket_path=layout.lease_socket_path)
        ),
        plistlib.loads(
            installer.dock_plist(repo_dir=layout.repo_dir, socket_path=layout.lease_socket_path)
        ),
    ]

    logs = {
        Path(plist[key]) for plist in plists for key in ("StandardOutPath", "StandardErrorPath")
    }

    assert {log.parent for log in logs} == {Path.home() / "Library" / "Logs" / "strivn.deckmate"}
    assert len(logs) == 3, "two agents share one log file"


def test_setup_replaces_hook_entries_that_point_at_the_old_temporary_folder(
    sandbox: Path, install_launchctl: FakeLaunchctl
) -> None:
    current_root = f"DECK_STATE_DIR={shlex.quote(str(identity.STATE_ROOT))} "
    old = json.loads(
        json.dumps({"hooks": build_hooks()})
        .replace(current_root, "DECK_STATE_DIR=/tmp/strivn.deckmate ")
        .replace(
            shlex.quote(str(_SH)), "/Users/someone/old-checkout/hooks/deckmate-claude-hooks.sh"
        )
    )
    for entries in old["hooks"].values():
        for entry in entries:
            del entry["deckmate"]
    assert "/tmp/strivn.deckmate" in json.dumps(old), "the legacy settings were not built"
    assert "old-checkout" in json.dumps(old), "the legacy script path was not built"
    settings = sandbox / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps(old))

    installer.install(launchctl=install_launchctl)

    hooks = json.loads(settings.read_text())["hooks"]
    current = build_hooks()
    assert hooks.keys() == current.keys()
    for event, entries in hooks.items():
        assert len(entries) == len(current[event]), event
        assert "DECK_STATE_DIR=/tmp/strivn.deckmate" not in json.dumps(entries), event


def test_setup_removes_the_old_temporary_folder_and_logs(
    sandbox: Path,
    install_launchctl: FakeLaunchctl,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    old_tmp = tmp_path / "old-tmp"
    old_tmp.mkdir()
    legacy = tuple(old_tmp / path.name for path in REAL_LEGACY_TMP_PATHS)
    monkeypatch.setattr(identity, "LEGACY_TMP_PATHS", legacy)
    assert {path.name for path in legacy} == {
        "strivn.deckmate",
        "strivn.deckmate.log",
        "strivn.deckmate.tracker.log",
        "strivn.deckmate.dock.log",
    }
    (legacy[0] / "sessions").mkdir(parents=True)
    (legacy[0] / "sessions" / "abc.json").write_text("{}")
    for log in legacy[1:]:
        log.write_text("old log")

    installer.install(launchctl=install_launchctl)

    assert [path for path in old_tmp.iterdir()] == []


def test_a_home_folder_with_a_space_in_its_name_still_records_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "a b"
    home.mkdir()
    state_root = home / _SUPPORT / "state"
    monkeypatch.setattr(identity, "STATE_ROOT", state_root)
    clone_stop = build_hooks()["Stop"][0]["hooks"][0]["command"]
    plugin_stop = json.loads(plugin_hooks_json())["hooks"]["Stop"][0]["hooks"][0]["command"]

    for command in (clone_stop, plugin_stop):
        shutil.rmtree(home / "Library", ignore_errors=True)
        state_root.mkdir(parents=True)
        _run_hook_command(command, tmp_path, home)
        assert (state_root / "sessions" / f"{_SESSION_ID}.json").is_file(), command


def test_the_hook_writes_nothing_into_a_state_folder_another_account_owns(
    tmp_path: Path,
) -> None:
    foreign = Path("/private/tmp")
    if foreign.stat().st_uid == os.getuid() or not os.access(foreign, os.W_OK):
        pytest.skip("needs a writable folder this account does not own")
    session_id = f"deckmate-test-{uuid.uuid4().hex}"
    sessions = foreign / "sessions"
    session_file = sessions / f"{session_id}.json"
    sessions_existed = sessions.exists()

    try:
        result = _run(
            "working", json.dumps({"session_id": session_id}), foreign, bin_dir=tmp_path / "bin"
        )
        written = session_file.exists()
    finally:
        session_file.unlink(missing_ok=True)
        if not sessions_existed and sessions.is_dir():
            sessions.rmdir()

    assert result.returncode == 0
    assert not written


@pytest.mark.parametrize("arguments", ["working", "attention permission", "said", "end"])
def test_an_event_writes_nothing_while_deckmate_is_not_set_up(
    tmp_path: Path, arguments: str
) -> None:
    home = tmp_path / "home"
    home.mkdir()

    _run_hook_command(f"{_SH} {arguments}", tmp_path, home)

    assert list(home.iterdir()) == []


def test_a_codex_event_writes_nothing_while_deckmate_is_not_set_up(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    payload = {"session_id": _SESSION_ID, "hook_event_name": "UserPromptSubmit"}

    def fire(**fields: str) -> None:
        subprocess.run(
            [sys.executable, str(_SH.parent / "codex.py")],
            input=json.dumps(payload | fields),
            text=True,
            env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
            check=True,
        )

    fire()
    assert list(home.iterdir()) == []

    state = home / _SUPPORT / "state"
    state.mkdir(parents=True)
    fire(agent_id="a1")
    record = state / "codex" / "subagents" / f"{_SESSION_ID}.a1.json"
    assert _mode(record) == 0o600
    assert {_mode(folder) for folder in (record.parent, record.parent.parent)} == {0o700}


def test_the_hook_writes_nothing_through_a_link_at_the_state_folder_name(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "state"
    link.symlink_to(target)

    result = _run(
        "working", json.dumps({"session_id": _SESSION_ID}), link, bin_dir=tmp_path / "bin"
    )

    assert result.returncode == 0
    assert list(target.iterdir()) == []


def test_start_recreates_a_deleted_log_folder(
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
    shutil.rmtree(identity.LOG_DIR)

    cli.start(
        "deck",
        layout=layout,
        launchctl=launchctl,
        build_dock=build_dock,
        extract_icons=extract_icons,
        find_minis=one_mini,
    )

    assert _mode(identity.LOG_DIR) == 0o700


def test_uninstall_removes_state_and_logs_and_says_so_only_when_it_did(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    support_dir = identity.LEASE_SOCKET_PATH.parent
    monkeypatch.setattr(identity, "STATE_ROOT", support_dir / "state")
    identity.STATE_ROOT.mkdir(parents=True)
    identity.LOG_DIR.mkdir(parents=True)
    locked_parent = tmp_path / "locked"
    undeletable = locked_parent / "strivn.deckmate"
    (undeletable / "sessions").mkdir(parents=True)
    locked_parent.chmod(0o500)
    absent = tmp_path / "never-existed.log"
    monkeypatch.setattr(identity, "LEGACY_TMP_PATHS", (undeletable, absent))

    try:
        installer.uninstall()
    finally:
        locked_parent.chmod(0o700)

    out = capsys.readouterr().out
    assert f"Removed: {identity.STATE_ROOT}\n" in out
    assert f"Removed: {identity.LOG_DIR}\n" in out
    assert not support_dir.exists()
    assert f"Removed: {support_dir}\n" in out
    assert f"Removed: {undeletable}\n" not in out
    assert undeletable.exists()
    assert f"Removed: {absent}\n" not in out
