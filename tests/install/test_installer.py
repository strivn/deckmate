from __future__ import annotations

import dataclasses
import json
import plistlib
import shlex
import shutil
import stat
import subprocess
import tomllib
from pathlib import Path

import pytest

from deckmate import cli, identity, launchd
from deckmate.identity import LAUNCHD_LABEL, TRACKER_LAUNCHD_LABEL
from deckmate.install import installer
from deckmate.install.claude import _DECKMATE_TAG

from ..conftest import FakeBuildDock, FakeLaunchctl, call_index, socket_path_of_length

_PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


@pytest.fixture(autouse=True)
def _no_codex_home(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CODEX_HOME", raising=False)


def _settings_path(home: Path) -> Path:
    return home / ".claude" / "settings.json"


def _plist_file(home: Path) -> Path:
    return home / "Library" / "LaunchAgents" / "com.strivn.deckmate.plist"


def _tracker_file(home: Path) -> Path:
    return home / "Library" / "LaunchAgents" / f"{TRACKER_LAUNCHD_LABEL}.plist"


def _enable_deck(home: Path, *, repo_dir: Path | None = None, with_home: bool = False) -> None:
    plist = _plist_file(home)
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(installer.build_plist(repo_dir or installer.REPO_DIR, home=with_home))


def _fake_repo(repo_dir: Path) -> Path:
    (repo_dir / ".venv" / "bin").mkdir(parents=True)
    for name in ("deckmate-tracker", "deckmate"):
        script = repo_dir / ".venv" / "bin" / name
        script.write_text("#!/bin/sh\n")
        script.chmod(0o755)
    return repo_dir


def _assert_nothing_installed(home: Path, launchctl: FakeLaunchctl) -> None:
    assert not _plist_file(home).exists()
    assert not _settings_path(home).exists()
    assert launchctl.calls == []


def test_first_setup_adds_no_deck_agent(
    sandbox: Path, install_launchctl: FakeLaunchctl, capsys: pytest.CaptureFixture[str]
) -> None:
    installer.install(launchctl=install_launchctl)

    assert not _plist_file(sandbox).exists()
    assert not install_launchctl.is_loaded(LAUNCHD_LABEL)
    assert str(_plist_file(sandbox)) not in capsys.readouterr().out


def test_setup_updates_the_agent_of_an_enabled_deck(
    sandbox: Path, install_launchctl: FakeLaunchctl
) -> None:
    _enable_deck(sandbox, repo_dir=Path("/old/deckmate"), with_home=True)

    installer.install(launchctl=install_launchctl)

    assert _plist_file(sandbox).read_bytes() == installer.build_plist(
        installer.REPO_DIR, home=True
    )


def test_setup_runs_a_loaded_deck_again(sandbox: Path, install_launchctl: FakeLaunchctl) -> None:
    _enable_deck(sandbox)
    install_launchctl.loaded.add(LAUNCHD_LABEL)

    installer.install(launchctl=install_launchctl)

    assert install_launchctl.is_loaded(LAUNCHD_LABEL)
    assert install_launchctl.bootstrapped_while_loaded == []
    assert call_index(install_launchctl, "bootstrap", TRACKER_LAUNCHD_LABEL) < call_index(
        install_launchctl, "bootstrap", LAUNCHD_LABEL
    )


def test_setup_writes_the_agent_of_a_loaded_deck_that_lost_it(
    sandbox: Path, install_launchctl: FakeLaunchctl
) -> None:
    install_launchctl.loaded.add(LAUNCHD_LABEL)

    installer.install(launchctl=install_launchctl)

    assert _plist_file(sandbox).is_file()
    assert install_launchctl.is_loaded(LAUNCHD_LABEL)


def test_a_failed_setup_leaves_a_loaded_deck_alone(
    sandbox: Path, install_launchctl: FakeLaunchctl
) -> None:
    _enable_deck(sandbox)
    before = _plist_file(sandbox).read_bytes()
    install_launchctl.loaded.update({LAUNCHD_LABEL, TRACKER_LAUNCHD_LABEL})
    install_launchctl.stuck.add(TRACKER_LAUNCHD_LABEL)

    with pytest.raises(SystemExit):
        installer.install(launchctl=install_launchctl)

    assert ("bootout", LAUNCHD_LABEL) not in install_launchctl.calls
    assert _plist_file(sandbox).read_bytes() == before


def test_setup_leaves_an_unloaded_deck_unloaded(
    sandbox: Path, install_launchctl: FakeLaunchctl
) -> None:
    _enable_deck(sandbox)

    installer.install(launchctl=install_launchctl)

    assert not install_launchctl.is_loaded(LAUNCHD_LABEL)


@pytest.mark.parametrize("plugin", [None, "claude", "codex"])
def test_setup_names_the_start_command(
    sandbox: Path,
    install_launchctl: FakeLaunchctl,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    plugin: str | None,
) -> None:
    repo_dir = _fake_repo(tmp_path / "deck & mate")
    monkeypatch.setattr(installer, "REPO_DIR", repo_dir)

    installer.install(launchctl=install_launchctl, plugin=plugin)

    printed = capsys.readouterr().out
    assert "launchctl" not in printed
    script = shlex.quote(str(repo_dir / ".venv" / "bin" / "deckmate"))
    command = "/deckmate:start" if plugin == "claude" else f"{script} start"
    assert f"{command} dock" in printed
    assert f"{command} deck" in printed


def test_stopping_the_dock_removes_the_tracker_when_the_deck_was_never_on(
    sandbox: Path, install_launchctl: FakeLaunchctl, layout: cli.Layout
) -> None:
    installer.install(launchctl=install_launchctl)
    agents = sandbox / "Library" / "LaunchAgents"

    cli.stop(
        "dock",
        layout=dataclasses.replace(layout, launch_agents_dir=agents),
        launchctl=install_launchctl,
    )

    assert not _tracker_file(sandbox).exists()
    assert not install_launchctl.is_loaded(TRACKER_LAUNCHD_LABEL)


def test_install_writes_plist_and_hooks(sandbox: Path, install_launchctl: FakeLaunchctl) -> None:
    (sandbox / ".codex").mkdir()
    installer.install(launchctl=install_launchctl)

    assert _tracker_file(sandbox).is_file()

    settings = json.loads(_settings_path(sandbox).read_text())
    events = set(settings["hooks"])
    assert {"UserPromptSubmit", "PreToolUse", "Stop", "Notification", "SessionEnd"} <= events
    codex_hooks = json.loads((sandbox / ".codex/hooks.json").read_text())
    assert "PermissionRequest" in codex_hooks["hooks"]


def test_reinstall_boots_out_the_running_agent_before_rewriting(
    sandbox: Path, install_launchctl: FakeLaunchctl
) -> None:
    _enable_deck(sandbox)
    installer.install(launchctl=install_launchctl)
    install_launchctl.calls.clear()
    install_launchctl.plist_at_bootout.clear()
    installer.install(launchctl=install_launchctl)

    assert ("bootout", LAUNCHD_LABEL) in install_launchctl.calls, (
        "reinstall must unload the running agent, or the new plist is ignored"
    )
    assert install_launchctl.plist_at_bootout[LAUNCHD_LABEL] is not None, (
        "the deck was unloaded after its LaunchAgent was removed"
    )


def test_reinstall_unloads_the_tracker_before_loading_it_again(
    sandbox: Path, install_launchctl: FakeLaunchctl
) -> None:
    installer.install(launchctl=install_launchctl)
    install_launchctl.calls.clear()
    installer.install(launchctl=install_launchctl)

    assert call_index(install_launchctl, "bootout", TRACKER_LAUNCHD_LABEL) < call_index(
        install_launchctl, "bootstrap", TRACKER_LAUNCHD_LABEL
    )
    assert install_launchctl.bootstrapped_while_loaded == []
    assert install_launchctl.is_loaded(TRACKER_LAUNCHD_LABEL)


def test_install_writes_the_shared_tracker_agent(
    sandbox: Path, install_launchctl: FakeLaunchctl
) -> None:
    installer.install(launchctl=install_launchctl)

    tracker_file = _tracker_file(sandbox)
    assert tracker_file.is_file(), "install wrote no tracker LaunchAgent"
    assert tracker_file.read_bytes() == installer.tracker_plist(
        repo_dir=installer.REPO_DIR, socket_path=identity.LEASE_SOCKET_PATH
    )


def test_only_a_front_end_connecting_makes_launchd_start_the_tracker(
    sandbox: Path, install_launchctl: FakeLaunchctl
) -> None:
    installer.install(launchctl=install_launchctl)

    agent = plistlib.loads(_tracker_file(sandbox).read_bytes())
    assert "Sockets" in agent
    assert agent.keys().isdisjoint({"RunAtLoad", "KeepAlive"})


def test_install_plist_is_valid_and_escapes_paths(
    sandbox: Path,
    install_launchctl: FakeLaunchctl,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    repo_dir = tmp_path / "deck & mate"
    _fake_repo(repo_dir)
    monkeypatch.setattr(installer, "REPO_DIR", repo_dir)
    _enable_deck(sandbox, repo_dir=Path("/old/deckmate"))
    installer.install(launchctl=install_launchctl)

    parsed = plistlib.loads(_plist_file(sandbox).read_bytes())
    assert parsed["Label"] == "com.strivn.deckmate"
    assert parsed["WorkingDirectory"] == str(tmp_path / "deck & mate")
    assert parsed["KeepAlive"] == {"SuccessfulExit": False}


def test_only_the_front_ends_start_at_login(layout: cli.Layout) -> None:
    repo, socket = layout.repo_dir, layout.lease_socket_path
    front_ends = [
        installer.build_plist(repo),
        installer.dock_plist(repo_dir=repo, socket_path=socket),
    ]
    tracker = installer.tracker_plist(repo_dir=repo, socket_path=socket)

    assert [plistlib.loads(agent)["RunAtLoad"] for agent in front_ends] == [True, True]
    assert not {"RunAtLoad", "KeepAlive"} & plistlib.loads(tracker).keys()


def test_the_dock_agent_names_the_shared_style_file(layout: cli.Layout) -> None:
    agent = installer.dock_plist(repo_dir=layout.repo_dir, socket_path=layout.lease_socket_path)

    arguments = plistlib.loads(agent)["ProgramArguments"]
    style = arguments[arguments.index("--style") + 1]
    assert style == str(layout.repo_dir / "shared" / "style.json")


def test_a_lease_socket_path_of_103_bytes_is_accepted(socket_root: Path) -> None:
    installer.check_socket_path(socket_path_of_length(socket_root, 103))


def test_setup_makes_the_lease_socket_private_before_the_tracker_loads(
    sandbox: Path, install_launchctl: FakeLaunchctl
) -> None:
    socket_dir = identity.LEASE_SOCKET_PATH.parent
    socket_dir.mkdir()
    socket_dir.chmod(0o755)

    installer.install(launchctl=install_launchctl)

    assert install_launchctl.socket_dir_mode_at_load[TRACKER_LAUNCHD_LABEL] == 0o700
    agents = sandbox / "Library" / "LaunchAgents"
    agent = plistlib.loads((agents / f"{TRACKER_LAUNCHD_LABEL}.plist").read_bytes())
    assert agent["Sockets"]["Lease"]["SockPathMode"] == stat.S_IRUSR | stat.S_IWUSR


def test_setup_refuses_a_lease_socket_path_of_104_bytes_before_anything_changes(
    sandbox: Path,
    install_launchctl: FakeLaunchctl,
    socket_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    socket_path = socket_path_of_length(socket_root, 104)
    monkeypatch.setattr(identity, "LEASE_SOCKET_PATH", socket_path)

    with pytest.raises(SystemExit, match="104 bytes"):
        installer.install(launchctl=install_launchctl)

    assert install_launchctl.calls == []
    assert not (sandbox / "Library").exists()
    assert not (sandbox / ".claude").exists()


def test_main_installs_through_the_real_launchctl(monkeypatch: pytest.MonkeyPatch) -> None:
    handed: list[object] = []
    monkeypatch.setattr(
        installer, "install", lambda *, launchctl, plugin=None: handed.append(launchctl)
    )
    monkeypatch.setattr("sys.argv", ["deckmate-install", "--link"])

    installer.main()

    assert len(handed) == 1
    assert isinstance(handed[0], launchd.SubprocessLaunchctl)
    scripts = tomllib.loads(_PYPROJECT.read_text())["project"]["scripts"]
    assert scripts["deckmate-install"] == "deckmate.install.installer:main"


def test_uninstall_reverses_install_to_pre_install_shape(
    sandbox: Path, install_launchctl: FakeLaunchctl
) -> None:
    settings_path = _settings_path(sandbox)
    settings_path.parent.mkdir(parents=True)
    original = {
        "model": "opus",
        "hooks": {
            "PostToolUse": [
                {"matcher": "Edit|Write", "hooks": [{"type": "command", "command": "ruff"}]}
            ]
        },
    }
    settings_path.write_text(json.dumps(original, indent=2) + "\n")
    _enable_deck(sandbox)

    installer.install(launchctl=install_launchctl)
    assert _plist_file(sandbox).is_file()

    installer.uninstall()

    assert not _plist_file(sandbox).exists()
    assert not _tracker_file(sandbox).exists()
    assert not identity.LEASE_SOCKET_PATH.parent.exists()
    assert json.loads(settings_path.read_text()) == original


def test_uninstall_removes_the_lease_socket_folder(sandbox: Path) -> None:
    socket_dir = identity.LEASE_SOCKET_PATH.parent
    socket_dir.mkdir(parents=True)
    (socket_dir / "tracker.sock").write_text("")
    sibling = socket_dir.parent / "SomeOtherApp"
    sibling.mkdir()

    installer.uninstall()

    assert not socket_dir.exists()
    assert sibling.is_dir()


def test_uninstall_keeps_the_users_own_characters(sandbox: Path) -> None:
    socket_dir = identity.LEASE_SOCKET_PATH.parent
    characters = socket_dir / "characters" / "Bolt" / "frames"
    characters.mkdir(parents=True)
    (characters / "frame_00.png").write_bytes(b"png")
    (socket_dir / "characters" / "style.json").write_text("{}")
    (socket_dir / "tracker.sock").write_text("")

    installer.uninstall()

    assert (characters / "frame_00.png").read_bytes() == b"png"
    assert (socket_dir / "characters" / "style.json").read_text() == "{}"
    assert not (socket_dir / "tracker.sock").exists()


def test_uninstall_without_a_lease_socket_folder_is_fine(sandbox: Path) -> None:
    assert not identity.LEASE_SOCKET_PATH.parent.exists()

    installer.uninstall()

    assert not identity.LEASE_SOCKET_PATH.parent.exists()


def test_uninstall_on_clean_system_is_noop(sandbox: Path) -> None:
    installer.uninstall()
    assert not _plist_file(sandbox).exists()


def test_uninstall_removes_runtime_state(sandbox: Path) -> None:
    identity.STATE_ROOT.mkdir(parents=True)
    (identity.STATE_ROOT / "sessions").mkdir()
    identity.LOG_PATH.write_text("log")

    installer.uninstall()

    assert not identity.STATE_ROOT.exists()
    assert not identity.LOG_PATH.exists()


@pytest.mark.parametrize("tool", ["jq", "uv"])
def test_install_aborts_without_a_tool(
    sandbox: Path,
    install_launchctl: FakeLaunchctl,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: None if name == tool else f"/usr/bin/{name}")

    with pytest.raises(SystemExit, match=tool):
        installer.install(launchctl=install_launchctl)

    _assert_nothing_installed(sandbox, install_launchctl)


def test_install_is_idempotent(sandbox: Path, install_launchctl: FakeLaunchctl) -> None:
    _enable_deck(sandbox)
    installer.install(launchctl=install_launchctl)
    installer.install(launchctl=install_launchctl)

    settings = json.loads(_settings_path(sandbox).read_text())
    for event in ("UserPromptSubmit", "Stop", "SessionEnd"):
        deckmate_entries = [
            e
            for e in settings["hooks"][event]
            if any("deckmate-claude-hooks.sh" in h.get("command", "") for h in e.get("hooks", []))
        ]
        assert len(deckmate_entries) == 1
    plistlib.loads(_plist_file(sandbox).read_bytes())


def test_clone_install_without_codex_creates_no_codex_folder(
    sandbox: Path, install_launchctl: FakeLaunchctl
) -> None:
    installer.install(launchctl=install_launchctl)

    assert not (sandbox / ".codex").exists()
    assert _settings_path(sandbox).is_file()


def test_clone_install_with_codex_merges_hooks(
    sandbox: Path, install_launchctl: FakeLaunchctl
) -> None:
    (sandbox / ".codex").mkdir()

    installer.install(launchctl=install_launchctl)

    codex_hooks = json.loads((sandbox / ".codex/hooks.json").read_text())
    assert "PermissionRequest" in codex_hooks["hooks"]


def test_deck_agent_runs_the_venv_script(tmp_path: Path) -> None:
    repo = tmp_path / "repo"

    plist = plistlib.loads(installer.build_plist(repo))

    assert plist["ProgramArguments"] == [str(repo / ".venv/bin/deckmate"), "daemon"]
    assert plist["WorkingDirectory"] == str(repo)


def test_install_halts_when_the_deck_script_is_missing(
    sandbox: Path,
    install_launchctl: FakeLaunchctl,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    repo_dir = _fake_repo(tmp_path / "repo")
    (repo_dir / ".venv" / "bin" / "deckmate").unlink()
    monkeypatch.setattr(installer, "REPO_DIR", repo_dir)

    with pytest.raises(SystemExit, match="uv sync"):
        installer.install(launchctl=install_launchctl)

    _assert_nothing_installed(sandbox, install_launchctl)


@pytest.mark.parametrize("folder", [".claude", ".codex"])
@pytest.mark.parametrize(
    "content",
    [b"{not json", b'{"model": "\xff"}', b"[" * 100_000, b"[1, 2]"],
    ids=["not JSON", "not UTF-8", "nested too deep", "not an object"],
)
def test_uninstall_continues_past_a_file_it_cannot_use(
    sandbox: Path,
    capsys: pytest.CaptureFixture[str],
    folder: str,
    content: bytes,
) -> None:
    path = sandbox / folder / ("settings.json" if folder == ".claude" else "hooks.json")
    path.parent.mkdir()
    path.write_bytes(content)
    state_dir = sandbox.parent / "deck"
    state_dir.mkdir()
    (state_dir / "session.json").write_text("{}")

    installer.uninstall()

    assert f"Skipped {path}:" in capsys.readouterr().out
    assert path.read_bytes() == content
    assert not state_dir.exists()


@pytest.mark.parametrize("locked", [[".claude", ".codex"], [".claude"], [".codex"]])
def test_uninstall_continues_past_files_it_may_not_write(
    locked: list[str],
    sandbox: Path,
    install_launchctl: FakeLaunchctl,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (sandbox / ".codex").mkdir()
    installer.install(launchctl=install_launchctl)
    both = [_settings_path(sandbox), sandbox / ".codex" / "hooks.json"]
    files = [path for path in both if path.parent.name in locked]
    before = [path.read_bytes() for path in files]
    capsys.readouterr()
    for path in files:
        path.parent.chmod(0o500)
    try:
        with pytest.raises(SystemExit, match="Uninstall is not finished"):
            installer.uninstall()
    finally:
        for path in files:
            path.parent.chmod(0o700)

    out = capsys.readouterr().out
    assert all(f"Skipped {path}:" in out for path in files)
    assert [path.read_bytes() for path in files] == before
    assert not _tracker_file(sandbox).exists()
    assert "Uninstall finished." not in out

    installer.uninstall()
    assert "Uninstall finished." in capsys.readouterr().out


def test_install_keeps_a_symlinked_settings_file_a_symlink(
    sandbox: Path, install_launchctl: FakeLaunchctl
) -> None:
    real = sandbox / "dotfiles" / "claude-settings.json"
    real.parent.mkdir()
    real.write_text(json.dumps({"hooks": {}}))
    real.chmod(0o644)
    settings = _settings_path(sandbox)
    settings.parent.mkdir()
    settings.symlink_to(real)

    installer.install(launchctl=install_launchctl)

    assert settings.is_symlink()
    assert settings.resolve() == real.resolve()
    tags = [entry.get("deckmate") for entry in json.loads(real.read_text())["hooks"]["Stop"]]
    assert _DECKMATE_TAG in tags
    assert stat.S_IMODE(real.stat().st_mode) == 0o644


@pytest.mark.parametrize(
    ("claude_text", "codex_text", "broken"),
    [
        ('{"hooks": {}}', "{not json", "hooks.json"),
        ("[1, 2]", '{"hooks": {}}', "settings.json"),
        (b'{"model": "\xff"}', '{"hooks": {}}', "settings.json"),
    ],
)
def test_malformed_settings_stop_install_before_anything_is_written(
    sandbox: Path,
    install_launchctl: FakeLaunchctl,
    claude_text: str | bytes,
    codex_text: str,
    broken: str,
) -> None:
    settings = _settings_path(sandbox)
    codex = sandbox / ".codex" / "hooks.json"
    settings.parent.mkdir()
    codex.parent.mkdir()
    settings_bytes = claude_text if isinstance(claude_text, bytes) else claude_text.encode()
    settings.write_bytes(settings_bytes)
    codex.write_text(codex_text)

    with pytest.raises(SystemExit) as stopped:
        installer.install(launchctl=install_launchctl)

    assert broken in str(stopped.value)
    assert settings.read_bytes() == settings_bytes
    assert codex.read_text() == codex_text
    agents = sandbox / "Library" / "LaunchAgents"
    assert not agents.exists() or not any(agents.iterdir())


@pytest.mark.parametrize(
    ("argv", "in_stable", "installs"),
    [
        ([], False, "copy"),
        (["--link"], False, "here"),
        (["--plugin", "claude"], False, "here"),
        ([], True, "here"),
    ],
    ids=["clone", "linked clone", "plugin", "the copy itself"],
)
def test_only_a_plain_clone_install_makes_a_copy(
    argv: list[str],
    in_stable: bool,
    installs: str,
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran: list[str] = []
    monkeypatch.setattr(installer, "install", lambda *, launchctl, plugin=None: ran.append("here"))
    monkeypatch.setattr(installer, "_install_copy", lambda: ran.append("copy"))
    if in_stable:
        monkeypatch.setattr(installer, "REPO_DIR", sandbox.resolve() / ".local/share/deckmate")

    installer.main(argv)

    assert ran == [installs]


def _copy_in(home: Path) -> Path:
    stable = home / ".local" / "share" / "deckmate"
    (stable / "scripts").mkdir(parents=True)
    (stable / "scripts" / "plugin.sh").write_text("#!/bin/bash\n")
    return stable


def test_uninstall_from_a_clone_removes_the_copy(sandbox: Path) -> None:
    stable = _copy_in(sandbox)
    installer.uninstall()
    assert not stable.exists()


def test_uninstall_keeps_a_folder_deckmate_did_not_make(sandbox: Path) -> None:
    stable = _copy_in(sandbox)
    (stable / "scripts" / "plugin.sh").unlink()
    installer.uninstall()
    assert stable.is_dir()


def test_uninstall_leaves_the_copy_it_runs_from_to_the_script(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stable = _copy_in(sandbox)
    monkeypatch.setattr(installer, "REPO_DIR", stable.resolve())
    installer.uninstall()
    assert stable.is_dir()


@pytest.mark.parametrize("kind", ["link", "clone"])
def test_uninstall_keeps_a_link_or_a_clone_in_the_copys_place(
    kind: str, sandbox: Path, tmp_path: Path
) -> None:
    stable = _copy_in(sandbox)
    if kind == "link":
        stable = stable.rename(tmp_path / "own")
        (sandbox / ".local" / "share" / "deckmate").symlink_to(stable)
    else:
        (stable / ".git").mkdir()

    installer.uninstall()

    assert (stable / "scripts" / "plugin.sh").is_file()
    assert (sandbox / ".local" / "share" / "deckmate").exists()


def test_a_clone_install_runs_its_own_script(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[list[str]] = []

    def run(argv: list[str], *, check: bool) -> subprocess.CompletedProcess[str]:
        ran.append(argv)
        return subprocess.CompletedProcess(argv, 3)

    monkeypatch.setattr(installer.subprocess, "run", run)

    with pytest.raises(SystemExit) as stopped:
        installer.main([])

    assert stopped.value.code == 3
    assert [argv[2:] for argv in ran] == [["setup", "clone"]]
    assert Path(ran[0][1]).is_file()


def _dock_agent(home: Path, *, folder: str = "/old/clone") -> Path:
    path = home / "Library" / "LaunchAgents" / f"{identity.DOCK_LAUNCHD_LABEL}.plist"
    path.parent.mkdir(parents=True, exist_ok=True)
    plist = {"Label": identity.DOCK_LAUNCHD_LABEL, "ProgramArguments": [f"{folder}/deckmate-dock"]}
    path.write_bytes(plistlib.dumps(plist))
    return path


_OLD_DOCK = "your dock was not updated"


def _running_dock(home: Path, launchctl: FakeLaunchctl) -> Path:
    launchctl.loaded.add(identity.DOCK_LAUNCHD_LABEL)
    launchctl.running.add(identity.DOCK_LAUNCHD_LABEL)
    return _dock_agent(home)


def test_setup_builds_and_restarts_a_running_dock(
    sandbox: Path,
    install_launchctl: FakeLaunchctl,
    build_dock: FakeBuildDock,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(installer, "build_dock", build_dock)
    agent = _running_dock(sandbox, install_launchctl)

    installer.install(launchctl=install_launchctl)

    assert build_dock.calls == [installer.REPO_DIR]
    (binary, *_) = plistlib.loads(agent.read_bytes())["ProgramArguments"]
    assert Path(binary).is_relative_to(installer.REPO_DIR)
    assert install_launchctl.load_count[identity.DOCK_LAUNCHD_LABEL] == 1
    assert _OLD_DOCK not in capsys.readouterr().out


def test_a_failed_dock_build_leaves_the_running_dock_alone(
    sandbox: Path,
    install_launchctl: FakeLaunchctl,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail(_repo_dir: Path) -> None:
        raise SystemExit("dock build failed")

    monkeypatch.setattr(installer, "build_dock", fail)
    agent = _running_dock(sandbox, install_launchctl)
    before = agent.read_bytes()

    installer.install(launchctl=install_launchctl)

    assert agent.read_bytes() == before
    assert identity.DOCK_LAUNCHD_LABEL not in {label for _, label in install_launchctl.calls}
    assert identity.TRACKER_LAUNCHD_LABEL in install_launchctl.loaded
    out = capsys.readouterr().out
    assert "The dock keeps running its old version: dock build failed" in out
    assert _OLD_DOCK in out


@pytest.mark.parametrize("installed", [True, False])
def test_setup_leaves_a_dock_that_does_not_run_closed(
    installed: bool,
    sandbox: Path,
    install_launchctl: FakeLaunchctl,
    build_dock: FakeBuildDock,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(installer, "build_dock", build_dock)
    if installed:
        _dock_agent(sandbox)
        install_launchctl.loaded.add(identity.DOCK_LAUNCHD_LABEL)

    installer.install(launchctl=install_launchctl)

    assert build_dock.calls == []
    assert identity.DOCK_LAUNCHD_LABEL not in {label for _, label in install_launchctl.calls}
    assert (_OLD_DOCK in capsys.readouterr().out) is installed


@pytest.mark.parametrize(("code", "makes_binary"), [(1, True), (0, False)])
def test_a_dock_build_without_a_new_binary_is_a_failure(
    code: int, makes_binary: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if makes_binary:
        binary = installer._dock_binary(tmp_path)
        binary.parent.mkdir(parents=True)
        binary.touch()
    done = subprocess.CompletedProcess([], code)
    monkeypatch.setattr(subprocess, "run", lambda *_args, **_kwargs: done)

    with pytest.raises(SystemExit, match="dock build failed"):
        installer.build_dock(tmp_path)


@pytest.mark.parametrize(("codex", "plugin"), [(True, "claude"), (True, None), (False, "claude")])
def test_setup_from_claude_says_how_to_add_codex(
    codex: bool,
    plugin: str | None,
    sandbox: Path,
    install_launchctl: FakeLaunchctl,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("CODEX_HOME", str(sandbox / ".codex"))
    if codex:
        (sandbox / ".codex").mkdir()

    installer.install(launchctl=install_launchctl, plugin=plugin)

    said = "codex plugin add deckmate@deckmate" in capsys.readouterr().out
    assert said is (codex and plugin == "claude")


@pytest.mark.parametrize(("built", "said"), [(False, "3 minutes"), (True, "a few seconds")])
def test_a_dock_build_says_how_long_it_takes(
    built: bool,
    said: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    binary = installer._dock_binary(tmp_path)
    binary.parent.mkdir(parents=True)
    if built:
        binary.touch()

    def swift(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        assert said in capsys.readouterr().out, "said only after the build"
        binary.touch()
        return subprocess.CompletedProcess([], 0)

    monkeypatch.setattr(subprocess, "run", swift)

    installer.build_dock(tmp_path)


def test_a_plugin_setup_stops_when_the_old_hooks_stay(
    sandbox: Path, install_launchctl: FakeLaunchctl
) -> None:
    installer.install(launchctl=install_launchctl)
    install_launchctl.calls.clear()
    settings = _settings_path(sandbox)
    settings.parent.chmod(0o500)
    try:
        with pytest.raises(SystemExit, match="recorded twice"):
            installer.install(launchctl=install_launchctl, plugin="claude")
    finally:
        settings.parent.chmod(0o700)

    assert install_launchctl.calls == []
