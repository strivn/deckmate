from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from deckmate import identity, launchd
from deckmate.install import installer
from deckmate.launchd import Launchctl, SubprocessLaunchctl
from deckmate.tracker import lease

TARGETS = ("deck", "dock")
_USAGE = "usage: deckmate {start,stop} {deck,dock} | deckmate status"


@dataclass(frozen=True)
class Layout:
    repo_dir: Path
    launch_agents_dir: Path
    lease_socket_path: Path


def _target_label(target: str) -> str:
    labels = {"deck": identity.LAUNCHD_LABEL, "dock": identity.DOCK_LAUNCHD_LABEL}
    if target not in labels:
        raise SystemExit(f"unknown target {target!r}\n{_USAGE}")
    return labels[target]


def start(
    target: str,
    *,
    layout: Layout,
    launchctl: Launchctl,
    build_dock: Callable[[Path], None],
    extract_icons: Callable[[Layout], None],
    find_minis: Callable[[], int],
    home: bool = False,
) -> None:
    label = _target_label(target)

    installer.check_socket_path(layout.lease_socket_path)
    installer.check_script(layout.repo_dir, "tracker")
    if target == "deck":
        installer.check_script(layout.repo_dir, "deck")
        find_minis()

    if target == "dock":
        build_dock(layout.repo_dir)
        front_end_plist = installer.dock_plist(
            repo_dir=layout.repo_dir, socket_path=layout.lease_socket_path
        )
        log_line = f"Dock log: {identity.DOCK_LOG_PATH}"
    else:
        if home:
            extract_icons(layout)
        front_end_plist = installer.build_plist(layout.repo_dir, home=home)
        log_line = f"Deck log: {identity.LOG_PATH}"
    installer.prepare_socket_dir(layout.lease_socket_path)
    installer.prepare_private_dirs()

    launchctl.bootout(label)
    launchctl.bootout(identity.TRACKER_LAUNCHD_LABEL)

    tracker = installer.tracker_plist(
        repo_dir=layout.repo_dir, socket_path=layout.lease_socket_path
    )
    agents = layout.launch_agents_dir
    tracker_path = installer.write_agent(agents, identity.TRACKER_LAUNCHD_LABEL, tracker)
    front_end_path = installer.write_agent(agents, label, front_end_plist)
    launchctl.bootstrap(tracker_path)
    launchctl.bootstrap(front_end_path)
    extra = " with the Home launcher" if home else ""
    print(f"The {target} is on{extra}. It starts again at every login.")
    print(f"Runs from: {layout.repo_dir}")
    print(log_line)
    print(f"Tracker log: {identity.TRACKER_LOG_PATH}")


def stop(target: str, *, layout: Layout, launchctl: Launchctl) -> None:
    label = _target_label(target)
    other = _target_label("dock" if target == "deck" else "deck")
    agents = layout.launch_agents_dir
    labels = [label]
    if not launchd.plist_path(agents, other).exists():
        labels.append(identity.TRACKER_LAUNCHD_LABEL)

    was_on = launchctl.is_loaded(label) or launchd.plist_path(agents, label).exists()
    for agent in labels:
        launchctl.bootout(agent)
        launchd.plist_path(agents, agent).unlink(missing_ok=True)
    if was_on:
        print(f"The {target} is off and stays off after a login.")
    else:
        print(f"The {target} was not on.")


def _tracker_line(
    layout: Layout, launchctl: Launchctl, query_status: Callable[[Path], int | None]
) -> str:
    label = identity.TRACKER_LAUNCHD_LABEL
    if launchctl.is_running(label):
        clients = query_status(layout.lease_socket_path)
        if clients is None:
            return "running (not answering)"
        return f"running ({clients} client{'' if clients == 1 else 's'})"
    if launchctl.is_loaded(label):
        return "off (starts by itself with the dock or the deck)"
    return 'off ("start dock" or "start deck" installs it)'


def status(
    *,
    layout: Layout,
    launchctl: Launchctl,
    query_status: Callable[[Path], int | None],
) -> str:
    lines = [f"tracker: {_tracker_line(layout, launchctl, query_status)}"]
    for target in TARGETS:
        label = _target_label(target)
        if launchctl.is_running(label):
            deck_agent = launchd.plist_path(layout.launch_agents_dir, identity.LAUNCHD_LABEL)
            has_home = target == "deck" and installer.deck_agent_has_home(deck_agent)
            home = " with Home" if has_home else ""
            state = f'running{home} ("stop {target}" turns it off)'
        elif launchctl.is_loaded(label):
            state = f'quit until the next login ("start {target}" opens it)'
        else:
            state = f'off ("start {target}" turns it on)'
        lines.append(f"{target}: {state}")
    return "\n".join(lines)


_HOOK_PATH = "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin"
_RECENT_SECONDS = 24 * 60 * 60


def _last_hook_error(state_root: Path) -> str | None:
    errors = state_root / "hook-errors.log"
    try:
        if time.time() - errors.stat().st_mtime > _RECENT_SECONDS:
            return None
        lines = errors.read_text(errors="replace").splitlines()
    except OSError:
        return None
    return "".join(filter(str.isprintable, lines[-1])) if lines else None


def problems(*, deck_is_on: bool, state_root: Path, find_minis: Callable[[], int]) -> list[str]:
    found = []
    if shutil.which("jq", path=_HOOK_PATH) is None:
        found.append("jq not found, so no Claude session shows. Install it: brew install jq")
    if deck_is_on:
        try:
            if find_minis() == 0:
                found.append("No Stream Deck Mini found. Plug one in; no other model works.")
        except SystemExit as exc:
            found.append(str(exc))
    if (error := _last_hook_error(state_root)) is not None:
        found.append(
            f"A Claude hook failed in the last day: {error}\n"
            "  Restart that session. If it fails again, open an issue with this line."
        )
    return found


def find_minis() -> int:
    probe = "from deckmate.deck import main; print(len(main.minis(main.DeviceManager())))"
    result = subprocess.run(
        [sys.executable, "-P", "-c", probe],
        env={"HOME": str(Path.home()), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
        capture_output=True,
        text=True,
        check=False,
    )
    if "ProbeError" in result.stderr:
        raise SystemExit(
            "hidapi not found; the Stream Deck needs it. Install it, then start the deck:\n"
            "  brew install hidapi"
        )
    if result.returncode != 0:
        raise SystemExit(f"the deck daemon does not start:\n{result.stderr.strip()}")
    return int(result.stdout)


def extract_icons(layout: Layout) -> None:
    script = layout.repo_dir / "scripts" / "extract_icons.sh"
    try:
        result = subprocess.run(["/bin/bash", str(script)], check=False)
    except OSError as exc:
        raise SystemExit(f"could not run {script}: {exc}") from exc
    if result.returncode != 0:
        raise SystemExit(f"{script} failed with exit code {result.returncode}")


def _query_status(socket_path: Path) -> int | None:
    return lease.query_status(socket_path, timeout=1.0)


def default_layout() -> Layout:
    return Layout(
        repo_dir=installer.REPO_DIR,
        launch_agents_dir=launchd.agents_dir(),
        lease_socket_path=identity.LEASE_SOCKET_PATH,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="deckmate", description="Turn the Stream Deck and the side dock on and off."
    )
    parser.add_argument(
        "--home", dest="old_agent_home", action="store_true", help=argparse.SUPPRESS
    )
    commands = parser.add_subparsers(dest="command")
    start_parser = commands.add_parser(
        "start", help="turn on the dock or the deck, now and at every login"
    )
    start_parser.add_argument("target", choices=TARGETS)
    start_parser.add_argument(
        "--home", action="store_true", help="deck only: show the Home launcher when idle"
    )
    commands.add_parser("stop", help="turn off the dock or the deck").add_argument(
        "target", choices=TARGETS
    )
    commands.add_parser("status", help="show what runs")
    commands.add_parser(
        "daemon", help="what launchd runs for the deck; use start instead"
    ).add_argument("--home", action="store_true", help="show the Home launcher when idle")
    return parser


def _run_daemon(*, home: bool) -> int:
    from deckmate.deck import main as daemon

    daemon.main(home=home)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)

    if args.command == "daemon":
        return _run_daemon(home=args.home)
    # A deck agent of an earlier version runs `deckmate [--home]` until setup rewrites it.
    if args.command is None and os.environ.get("XPC_SERVICE_NAME") == identity.LAUNCHD_LABEL:
        return _run_daemon(home=args.old_agent_home)
    if args.old_agent_home:
        parser.error("--home goes after the command: deckmate start deck --home")
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "start" and args.home and args.target != "deck":
        parser.error("--home applies to the deck only")

    layout = default_layout()
    launchctl = SubprocessLaunchctl()
    if args.command == "start":
        start(
            args.target,
            layout=layout,
            launchctl=launchctl,
            build_dock=installer.build_dock,
            extract_icons=extract_icons,
            find_minis=find_minis,
            home=args.home,
        )
    elif args.command == "stop":
        stop(args.target, layout=layout, launchctl=launchctl)
    else:
        print(status(layout=layout, launchctl=launchctl, query_status=_query_status))
        found = problems(
            deck_is_on=launchctl.is_loaded(identity.LAUNCHD_LABEL),
            state_root=identity.STATE_ROOT,
            find_minis=find_minis,
        )
        for problem in found:
            print(f"Problem: {problem}")
    return 0
