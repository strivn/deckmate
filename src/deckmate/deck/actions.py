from __future__ import annotations

import logging
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

from deckmate.clock import REAL_CLOCK, Clock
from deckmate.deck import home
from deckmate.deck.home import HomeKey
from deckmate.deck.keys import State
from deckmate.state import Mode
from deckmate.tracker.board import BoardEntry, OpenApp, OpenTarget, OpenUrl

log = logging.getLogger("deckmate")

_TAB_SCRIPT = Path(__file__).parents[3] / "shared" / "select_terminal_tab.applescript"

Dismiss = Callable[[BoardEntry], None]


_RUN_TIMEOUT_SECONDS = 10.0

_NOT_AUTHORIZED = "(-1743)"

_DOUBLE_PRESS_SECONDS = 0.4

_LAST_PRESS: dict[int, tuple[float, BoardEntry]] = {}
_PENDING_OPEN: dict[int, Callable[[], None]] = {}
_PRESS_LOCK = threading.Lock()


def _run(argv: list[str], what: str) -> None:
    try:
        result = subprocess.run(
            argv, capture_output=True, text=True, timeout=_RUN_TIMEOUT_SECONDS, check=False
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("%s failed (%s): %s", what, argv, exc)
        return
    if result.returncode != 0:
        log.warning("%s failed (%s): %s", what, argv, result.stderr.strip())
    if _NOT_AUTHORIZED in result.stderr:
        log.warning(
            "macOS does not let deckmate control this app. Allow it in System Settings >"
            " Privacy & Security > Automation."
        )


def _launch(spec: HomeKey) -> None:
    if spec.app is None:
        return
    _run(["open", "-a", spec.app], "launch")


def _media(spec: HomeKey) -> None:
    if spec.media is None:
        return
    script = f'tell application "{spec.media}" to playpause'
    _run(["osascript", "-e", script], "media playpause")


def _dispatch_home(_state: State, key: int, _dismiss: Dismiss | None, clock: Clock) -> None:
    spec = home.layout().get(key)
    if spec is None:
        return
    run = _launch if spec.media is None else _media
    clock.call_later(0.0, lambda: run(spec))


def _open(target: OpenTarget | None) -> None:
    if isinstance(target, OpenUrl):
        _run(["open", target.url], "open session")
    elif isinstance(target, OpenApp):
        folder = [target.folder] if target.folder and Path(target.folder).is_dir() else []
        _run(["open", "-b", target.bundle_id, *folder], "open session")
        if target.tty is not None:
            _run(["osascript", str(_TAB_SCRIPT), target.tty], "select Terminal tab")


def _dispatch_claude(state: State, key: int, dismiss: Dismiss | None, clock: Clock) -> None:
    now = clock.monotonic()
    with _PRESS_LOCK:
        previous = _LAST_PRESS.pop(key, None)
        cancel_pending = _PENDING_OPEN.pop(key, None)
        if cancel_pending is not None:
            cancel_pending()
        first = previous[1] if previous and now - previous[0] < _DOUBLE_PRESS_SECONDS else None
        if first is None:
            entry = state.keys[key]
            if entry is not None:
                _LAST_PRESS[key] = (now, entry)
                target = entry.open
                _PENDING_OPEN[key] = clock.call_later(_DOUBLE_PRESS_SECONDS, lambda: _open(target))

    if first is not None and dismiss is not None:
        dismiss(first)


_HANDLERS: dict[Mode, Callable[[State, int, Dismiss | None, Clock], None]] = {
    Mode.HOME: _dispatch_home,
    Mode.CLAUDE: _dispatch_claude,
}


def dispatch(
    state: State, key: int, *, dismiss: Dismiss | None = None, clock: Clock = REAL_CLOCK
) -> None:
    handler = _HANDLERS.get(state.mode)
    if handler is not None:
        handler(state, key, dismiss, clock)
