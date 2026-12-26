from __future__ import annotations

import argparse
import contextlib
import os
import platform
import plistlib
import shlex
import shutil
import subprocess
from pathlib import Path
from xml.parsers.expat import ExpatError

from deckmate import identity, launchd
from deckmate.install import claude, codex, config
from deckmate.install.config import REPO_DIR
from deckmate.launchd import Launchctl, SubprocessLaunchctl

_SUN_PATH_MAX = 104

_SOCKET_MODE = 0o600

_FRONT_END: dict[str, object] = {"RunAtLoad": True, "KeepAlive": {"SuccessfulExit": False}}

_SCRIPTS = {"tracker": "deckmate-tracker", "deck": "deckmate"}


def _stable_dir() -> Path:
    return Path.home() / ".local" / "share" / "deckmate"


def _holds_copy(stable: Path) -> bool:
    return (
        (stable / "scripts" / "plugin.sh").is_file()
        and not stable.is_symlink()
        and not (stable / ".git").exists()
    )


def resolve_uv() -> str:
    uv = shutil.which("uv")
    if uv is None:
        raise SystemExit("uv not found on PATH; install uv (https://docs.astral.sh/uv/) first.")
    return uv


def _require_macos_26() -> None:
    version = platform.mac_ver()[0]
    if not version:
        raise SystemExit("deckmate runs on macOS only.")
    if int(version.split(".")[0]) < 26:
        raise SystemExit("deckmate needs macOS 26 or later.")


def _require_jq() -> None:
    if shutil.which("jq") is None:
        raise SystemExit(
            "jq not found on PATH. deckmate's Claude-session hook needs it.\n"
            "Install it, then re-run:\n"
            "  brew install jq"
        )


def build_plist(repo_dir: Path, *, home: bool = False) -> bytes:
    return launchd.agent_plist(
        identity.LAUNCHD_LABEL,
        [str(_script(repo_dir, "deck")), "daemon", *(["--home"] if home else [])],
        identity.LOG_PATH,
        WorkingDirectory=str(repo_dir),
        **_FRONT_END,
    )


def tracker_plist(*, repo_dir: Path, socket_path: Path) -> bytes:
    return launchd.agent_plist(
        identity.TRACKER_LAUNCHD_LABEL,
        [str(_script(repo_dir, "tracker"))],
        identity.TRACKER_LOG_PATH,
        Sockets={"Lease": {"SockPathName": str(socket_path), "SockPathMode": _SOCKET_MODE}},
        WorkingDirectory=str(repo_dir),
    )


def _script(repo_dir: Path, name: str) -> Path:
    return repo_dir / ".venv" / "bin" / _SCRIPTS[name]


def check_script(repo_dir: Path, name: str) -> None:
    script = _script(repo_dir, name)
    if not (script.is_file() and os.access(script, os.X_OK)):
        raise SystemExit(
            f"{name} script not found or not executable: {script}\n"
            f"Run `uv sync` in {repo_dir}, then try again."
        )


def check_socket_path(socket_path: Path) -> None:
    socket_bytes = len(str(socket_path).encode())
    if socket_bytes >= _SUN_PATH_MAX:
        raise SystemExit(
            f"lease socket path is {socket_bytes} bytes, over the {_SUN_PATH_MAX - 1}-byte "
            f"AF_UNIX limit: {socket_path}"
        )


def prepare_socket_dir(socket_path: Path) -> None:
    _make_private(socket_path.parent)


def _make_private(folder: Path) -> None:
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.chmod(0o700)


def _dock_binary(repo_dir: Path) -> Path:
    return repo_dir / "dock" / ".build" / "release" / "deckmate-dock"


def dock_plist(*, repo_dir: Path, socket_path: Path) -> bytes:
    arguments = [
        str(_dock_binary(repo_dir)),
        "--assets",
        str(repo_dir / "assets"),
        "--tracker-socket",
        str(socket_path),
        "--style",
        str(repo_dir / "shared" / "style.json"),
    ]
    return launchd.agent_plist(
        identity.DOCK_LAUNCHD_LABEL, arguments, identity.DOCK_LOG_PATH, **_FRONT_END
    )


def build_dock(repo_dir: Path) -> None:
    command = ["swift", "build", "-c", "release", "--package-path", str(repo_dir / "dock")]
    binary = _dock_binary(repo_dir)
    duration = "a few seconds" if binary.exists() else "up to 3 minutes the first time"
    print(f"Building the dock, which takes {duration}: {' '.join(command)}", flush=True)
    try:
        result = subprocess.run(command, check=False)
    except FileNotFoundError as exc:
        raise SystemExit("swift not found on PATH; install the Xcode command line tools.") from exc
    if result.returncode != 0 or not binary.exists():
        raise SystemExit(f"dock build failed; expected binary at {binary}")


def prepare_private_dirs() -> None:
    _make_private(identity.STATE_ROOT)
    _make_private(identity.LOG_DIR)


def _remove_path(path: Path) -> bool:
    if not (path.is_symlink() or path.exists()):
        return False
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    else:
        with contextlib.suppress(OSError):
            path.unlink()
    return not (path.is_symlink() or path.exists())


def _remove_paths(paths: tuple[Path, ...]) -> None:
    for path in paths:
        if _remove_path(path):
            print(f"Removed: {path}")


def _agent_arguments(plist_path: Path) -> list[object]:
    try:
        arguments = plistlib.loads(plist_path.read_bytes())["ProgramArguments"]
    except (OSError, ValueError, KeyError, TypeError, ExpatError):
        return []
    return arguments if isinstance(arguments, list) else []


def deck_agent_has_home(plist_path: Path) -> bool:
    return "--home" in _agent_arguments(plist_path)


def write_agent(folder: Path, label: str, payload: bytes) -> Path:
    path = launchd.plist_path(folder, label)
    path.parent.mkdir(parents=True, exist_ok=True)
    config.write_atomic(path, payload)
    return path


def _update_dock(launchctl: Launchctl, socket_path: Path) -> bool:
    try:
        build_dock(REPO_DIR)
    except SystemExit as exc:
        print(f"The dock keeps running its old version: {exc}")
        return False
    launchctl.bootout(identity.DOCK_LAUNCHD_LABEL)
    payload = dock_plist(repo_dir=REPO_DIR, socket_path=socket_path)
    dock_path = write_agent(launchd.agents_dir(), identity.DOCK_LAUNCHD_LABEL, payload)
    launchctl.bootstrap(dock_path)
    print(f"Written: {dock_path} (loaded)")
    return True


def _install_launch_agent() -> None:
    plist_path = launchd.plist_path(launchd.agents_dir(), identity.LAUNCHD_LABEL)
    plist_path.parent.mkdir(parents=True, exist_ok=True)
    home = deck_agent_has_home(plist_path)

    backup = config.backup_then_write(plist_path, build_plist(REPO_DIR, home=home))
    if backup:
        print(f"Backed up existing plist → {backup}")


def _launchctl(*args: str) -> None:
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(["launchctl", *args], capture_output=True, check=False)


def install(*, launchctl: Launchctl, plugin: str | None = None) -> None:
    _require_macos_26()
    resolve_uv()
    _require_jq()
    socket_path = identity.LEASE_SOCKET_PATH
    check_socket_path(socket_path)
    check_script(REPO_DIR, "tracker")
    check_script(REPO_DIR, "deck")
    if plugin != "codex":
        config.read_settings(claude.settings_path())
    codex_installed = codex.hooks_path().parent.is_dir()
    if plugin == "codex" or (plugin is None and codex_installed):
        config.read_settings(codex.hooks_path())

    if plugin is None:
        claude.main()
        if codex_installed:
            codex.update()
    elif plugin == "claude":
        if not _uninstall_hooks():
            raise SystemExit(
                "Setup stopped: with both hooks, every event would be recorded twice."
            )
    else:
        codex.update(remove=True)

    # Unload first: bootstrap on a loaded label keeps the old definition.
    launchctl.bootout(identity.TRACKER_LAUNCHD_LABEL)

    _remove_paths(identity.LEGACY_TMP_PATHS)
    prepare_private_dirs()

    agents = launchd.agents_dir()
    tracker_path = write_agent(
        agents,
        identity.TRACKER_LAUNCHD_LABEL,
        tracker_plist(repo_dir=REPO_DIR, socket_path=socket_path),
    )
    prepare_socket_dir(socket_path)
    launchctl.bootstrap(tracker_path)

    deck_path = launchd.plist_path(agents, identity.LAUNCHD_LABEL)
    deck_was_loaded = launchctl.is_loaded(identity.LAUNCHD_LABEL)
    deck_on = deck_was_loaded or deck_path.exists()
    if deck_on:
        launchctl.bootout(identity.LAUNCHD_LABEL)
        _install_launch_agent()
    if deck_was_loaded:
        launchctl.bootstrap(deck_path)

    if deck_on:
        print(f"Written: {deck_path}{' (loaded)' if deck_was_loaded else ''}")
    print(f"Written: {tracker_path} (loaded)")
    print(f"Logs:    {identity.LOG_PATH}")

    dock_is_old = launchd.plist_path(agents, identity.DOCK_LAUNCHD_LABEL).exists()
    if launchctl.is_running(identity.DOCK_LAUNCHD_LABEL):
        dock_is_old = not _update_dock(launchctl, socket_path)
    print()
    print("Start the side dock or the Stream Deck with:")
    start = (
        "/deckmate:start"
        if plugin == "claude"
        else f"{shlex.quote(str(_script(REPO_DIR, 'deck')))} start"
    )
    dock_note = "   # your dock was not updated; this updates it" if dock_is_old else ""
    print(f"  {start} dock{dock_note}")
    print(f"  {start} deck")
    if plugin == "claude" and codex_installed:
        print(
            "To see Codex sessions too, add the plugin there, then ask Codex to set deckmate up:"
        )
        print("  codex plugin marketplace add strivn/deckmate")
        print("  codex plugin add deckmate@deckmate")


def _install_copy() -> None:
    script = REPO_DIR / "scripts" / "plugin.sh"
    code = subprocess.run(["/bin/bash", str(script), "setup", "clone"], check=False).returncode
    if code != 0:
        raise SystemExit(code)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="deckmate-install")
    parser.add_argument(
        "--plugin",
        choices=("claude", "codex"),
        help="the agent whose plugin supplies deckmate's hooks",
    )
    parser.add_argument(
        "--link",
        action="store_true",
        help="run from this clone, so that an edit works at once (for development)",
    )
    args = parser.parse_args(argv)
    if args.plugin is None and not args.link and _stable_dir().resolve() != REPO_DIR:
        _install_copy()
        return
    install(launchctl=SubprocessLaunchctl(), plugin=args.plugin)


def _uninstall_launch_agent(label: str, log_path: Path) -> None:
    plist_path = launchd.plist_path(launchd.agents_dir(), label)
    uid = os.getuid()
    _launchctl("bootout", f"gui/{uid}/{label}")

    if plist_path.exists():
        plist_path.unlink()
        print(f"Removed: {plist_path}")
    if log_path.exists():
        log_path.unlink()
        print(f"Removed: {log_path}")


def _names_deckmate(path: Path) -> bool:
    try:
        return b"deckmate" in path.read_bytes()
    except OSError:
        return True


def _uninstall_hooks() -> bool:
    settings_path = claude.settings_path()
    try:
        current = config.read_settings(settings_path)
        stripped = claude.remove_settings(current)
        if stripped == current:
            return True
        backup = config.replace_settings(settings_path, current, stripped)
    except (SystemExit, OSError) as exc:
        print(f"Skipped {settings_path}: {exc}")
        return not _names_deckmate(settings_path)
    print(f"Stripped deckmate hooks from {settings_path} (backup → {backup})")
    return True


def _uninstall_codex_hooks() -> bool:
    hooks_path = codex.hooks_path()
    try:
        codex.update(remove=True, path=hooks_path)
    except (SystemExit, OSError) as exc:
        print(f"Skipped {hooks_path}: {exc}")
        return not _names_deckmate(hooks_path)
    return True


def uninstall() -> None:
    _uninstall_launch_agent(identity.LAUNCHD_LABEL, identity.LOG_PATH)
    _uninstall_launch_agent(identity.DOCK_LAUNCHD_LABEL, identity.DOCK_LOG_PATH)
    _uninstall_launch_agent(identity.TRACKER_LAUNCHD_LABEL, identity.TRACKER_LOG_PATH)

    socket_dir = identity.LEASE_SOCKET_PATH.parent
    identity.LEASE_SOCKET_PATH.unlink(missing_ok=True)

    hooks_are_gone = all([_uninstall_hooks(), _uninstall_codex_hooks()])

    _remove_paths((identity.STATE_ROOT, identity.LOG_DIR, *identity.LEGACY_TMP_PATHS))

    if socket_dir.exists() and not any(socket_dir.iterdir()):
        socket_dir.rmdir()
        print(f"Removed: {socket_dir}")

    if not hooks_are_gone:
        raise SystemExit(
            "Uninstall is not finished: a skipped file may still run deckmate's hooks, so the\n"
            "copy they run stays. Repair that file or make it writable, then uninstall again."
        )

    if _stable_dir().resolve() != REPO_DIR and _holds_copy(_stable_dir()):
        _remove_paths((_stable_dir(),))

    print("Uninstall finished. Backups (*.deckmate-bak-*) stay.")


if __name__ == "__main__":
    main()
