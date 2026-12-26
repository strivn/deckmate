from __future__ import annotations

import asyncio
import json
import logging
import re
import select
import signal
import socket
import urllib.parse
from collections.abc import Callable, Mapping
from functools import partial
from pathlib import Path
from typing import Any, Protocol, override

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from deckmate import launchd
from deckmate.sources import sessions as sessions_source
from deckmate.sources.editor import VSCODE_BUNDLE_ID
from deckmate.sources.parsing import clean_text
from deckmate.sources.project import group_names
from deckmate.sources.session import (
    ASK_MAX_CHARS,
    CODEX_ID_PREFIX,
    NAME_MAX_CHARS,
    SESSION_ID,
    AgentSession,
)
from deckmate.state import Agent, AgentState, AskKind, AskMode, AttentionReason, Surface
from deckmate.tracker import lease
from deckmate.tracker.board import BOARD_VERSION

logger = logging.getLogger(__name__)

DEBOUNCE_SECONDS = 0.15
_GONE_RETRY_FIRST_SECONDS = 0.1
_GONE_RETRY_MAX_SECONDS = 8.0
IDLE_EXIT_SECONDS = 20.0
CLAUDE_APP_BUNDLE_ID = "com.anthropic.claudefordesktop"
CODEX_APP_BUNDLE_ID = "com.openai.codex"
ITERM_BUNDLE_ID = "com.googlecode.iterm2"
TERMINAL_BUNDLE_ID = "com.apple.Terminal"


class SessionSource(Protocol):
    WATCH_DIRS: tuple[Path, ...]

    def list_sessions(self) -> tuple[AgentSession, ...]: ...

    def recheck_seconds(self) -> float | None: ...

    def dismiss(
        self,
        agent: Agent,
        session_id: str,
        state: AgentState,
        reason: AttentionReason | None,
        expected_changed_at: float | None = None,
    ) -> bool: ...

    def restore(self) -> None: ...


class _Timer:
    def __init__(self, loop: asyncio.AbstractEventLoop, call: Callable[[], None]) -> None:
        self._loop = loop
        self._call = call
        self._handle: asyncio.TimerHandle | None = None

    def after(self, delay: float | None) -> None:
        self.cancel()
        self._handle = None if delay is None else self._loop.call_later(delay, self._call)

    def cancel(self) -> None:
        if self._handle is not None:
            self._handle.cancel()


def _make_private_dir(directory: Path) -> None:
    missing: list[Path] = []
    folder = directory
    while not folder.exists():
        missing.append(folder)
        folder = folder.parent
    for folder in reversed(missing):
        try:
            folder.mkdir(mode=0o700)
        except FileExistsError:
            continue
        folder.chmod(0o700)
    if not directory.is_dir():
        raise FileExistsError(f"{directory} exists and is not a folder")


def watch_sessions(
    on_change: Callable[[], None], *, watch_dirs: tuple[Path, ...]
) -> Callable[[], None]:
    for directory in watch_dirs:
        _make_private_dir(directory)

    class _Handler(FileSystemEventHandler):
        @override
        def on_any_event(self, event: FileSystemEvent) -> None:
            on_change()

    observer = Observer()
    handler = _Handler()
    for directory in watch_dirs:
        observer.schedule(handler, str(directory), recursive=False)
    observer.start()

    def _teardown() -> None:
        observer.stop()
        observer.join()

    return _teardown


class _ExitWatch:
    def __init__(self, loop: asyncio.AbstractEventLoop, on_exit: Callable[[], None]) -> None:
        self._loop = loop
        self._on_exit = on_exit
        self._kq = select.kqueue()
        self._watched: set[int] = set()
        self._gone: dict[int, int] = {}
        self._retry = _Timer(loop, on_exit)
        loop.add_reader(self._kq.fileno(), self._drain)

    def watch(self, pids: set[int]) -> None:
        for pid in self._watched - pids:
            try:
                self._kq.control(
                    [select.kevent(pid, select.KQ_FILTER_PROC, select.KQ_EV_DELETE)], 0, 0
                )
            except FileNotFoundError:
                logger.debug("exit watch for pid %d already fired", pid)
        self._watched &= pids
        gone: dict[int, int] = {}
        # One pid per call: a batched control() stops at the first ESRCH.
        for pid in pids - self._watched:
            try:
                self._kq.control(
                    [
                        select.kevent(
                            pid,
                            select.KQ_FILTER_PROC,
                            select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                            select.KQ_NOTE_EXIT,
                        )
                    ],
                    0,
                    0,
                )
            except ProcessLookupError:
                gone[pid] = self._gone.get(pid, 0) + 1
                continue
            self._watched.add(pid)
        self._gone = gone
        delay = None
        if gone:
            times = min(gone.values())
            delay = (
                0.0
                if times == 1
                else min(
                    _GONE_RETRY_FIRST_SECONDS * 2 ** min(times - 2, 7), _GONE_RETRY_MAX_SECONDS
                )
            )
        self._retry.after(delay)

    def _drain(self) -> None:
        events = self._kq.control(None, max(len(self._watched), 1), 0)
        self._watched.difference_update(event.ident for event in events)
        if events:
            self._on_exit()

    def close(self) -> None:
        self._retry.cancel()
        self._loop.remove_reader(self._kq.fileno())
        self._kq.close()


def board_status(
    state: AgentState,
    reason: AttentionReason | None,
    kind: AskKind | None = None,
    mode: AskMode | None = None,
) -> str:
    if state is not AgentState.ATTENTION:
        return str(state.value)
    if reason is not None and reason is not AttentionReason.PERMISSION:
        return str(reason.value)
    ask = "question" if kind is AskKind.QUESTION else "permission"
    return f"plan-{ask}" if mode is AskMode.PLANNING else ask


def open_target(session: AgentSession) -> dict[str, str] | None:
    if session.surface is Surface.APP:
        if session.agent is Agent.CODEX:
            chat = re.fullmatch(f"{CODEX_ID_PREFIX}({SESSION_ID.pattern})", session.session_id)
            if chat and chat[1] != "new":
                return {"url": f"codex://threads/{chat[1]}"}
            return {"app": CODEX_APP_BUNDLE_ID}
        if session.host_session_id:
            return {"url": _link("claude://code/continue", "session", session.host_session_id)}
        return {"app": CLAUDE_APP_BUNDLE_ID}
    # The bundle id comes first: editors built on VS Code call themselves "vscode" too.
    match session.terminal:
        case "iTerm.app":
            if not session.iterm_session_id:
                return {"app": ITERM_BUNDLE_ID}
            _, colon, after = session.iterm_session_id.partition(":")
            tab_id = after if colon else session.iterm_session_id
            return {"url": _link("iterm2:reveal", "sessionid", tab_id)}
        case _ if session.terminal_app:
            return {"app": session.terminal_app}
        case "Apple_Terminal":
            return {"app": TERMINAL_BUNDLE_ID}
        case "vscode":
            return {"app": VSCODE_BUNDLE_ID}
        case _:
            return None


def open_place(session: AgentSession) -> dict[str, str] | None:
    if session.surface is not Surface.CLI:
        return None
    if session.folder:
        return {"folder": session.folder}
    return {"tty": session.tty} if session.tty else None


def _link(base: str, name: str, value: str) -> str:
    return f"{base}?{name}={urllib.parse.quote(value, safe='')}"


def board_snapshot(
    sessions: tuple[AgentSession, ...],
    *,
    entered_at: Mapping[str, float | None] | None = None,
) -> dict[str, Any]:
    shown = [s for s in sessions if not s.dismissed]
    groups = group_names({s.repository for s in shown})
    ordered = sorted(shown, key=lambda s: (s.started_at != 0.0, s.started_at))
    return {
        "version": BOARD_VERSION,
        "sessions": [
            {
                "id": s.session_id,
                "label": _full_label(s),
                "short": _short_label(s),
                "surface": s.surface.value,
                "status": board_status(s.state, s.reason, s.ask_kind, s.ask_mode),
                "active_at": _known(s.last_active / 1000),
                "started_at": _known(s.started_at),
                "changed_at": _known(
                    entered_at[s.session_id]
                    if entered_at is not None and s.session_id in entered_at
                    else s.changed_at
                ),
                "open": open_target(s),
                "place": open_place(s),
                "said": clean_text(s.said or "", ASK_MAX_CHARS) or None,
                "ask": clean_text(s.ask or "", ASK_MAX_CHARS) or None,
                "group": clean_text(groups[s.repository], NAME_MAX_CHARS) or "—",
                "parent": s.parent,
            }
            for s in ordered
        ],
        "dismissed": sum(s.dismissed for s in sessions),
    }


def _full_label(session: AgentSession) -> str:
    name = clean_text(session.label_id, NAME_MAX_CHARS) or "—"
    room = NAME_MAX_CHARS - len(name) - 3
    project = clean_text(session.project, room) if session.project and room > 0 else ""
    return f"{project} · {name}" if project else name


def _short_label(session: AgentSession) -> str | None:
    if session.project is None or not session.repository.folder:
        return None
    return clean_text(session.label_id, NAME_MAX_CHARS) or None


def _known(seconds: float | None) -> float | None:
    return seconds or None


_Entered = tuple[tuple[object, ...], float]


def _status_key(session: AgentSession) -> tuple[object, ...]:
    status = (session.state, session.reason)
    if session.reason is AttentionReason.PERMISSION:
        return (*status, session.changed_at)
    return status


class _Board:
    def __init__(self) -> None:
        self._entered: dict[str, _Entered] = {}
        self.latest: dict[str, Any] | None = None
        self.sessions: dict[str, AgentSession] = {}

    def update(self, sessions: tuple[AgentSession, ...]) -> dict[str, Any] | None:
        entered: dict[str, _Entered] = {}
        for s in sessions:
            status = _status_key(s)
            record = self._entered.get(s.session_id)
            if record is None or record[0] != status:
                record = (status, s.changed_at)
            entered[s.session_id] = record
        self._entered = entered
        self.sessions = {s.session_id: s for s in sessions}
        snapshot = board_snapshot(
            sessions, entered_at={sid: at for sid, (_, at) in entered.items()}
        )
        if snapshot == self.latest:
            return None
        self.latest = snapshot
        return snapshot


def board_line(snapshot: dict[str, Any]) -> bytes:
    return json.dumps(snapshot, separators=(",", ":")).encode() + b"\n"


class Tracker:
    def __init__(self, source: SessionSource, *, debounce_seconds: float) -> None:
        self._source = source
        self._debounce_seconds = debounce_seconds
        self._board = _Board()
        self._changes: set[asyncio.Task[object]] = set()

    async def publish(
        self, stop: asyncio.Event, on_board: Callable[[dict[str, Any]], None]
    ) -> None:
        loop = asyncio.get_running_loop()
        dirty = asyncio.Event()
        dirty.set()
        debounce = _Timer(loop, dirty.set)
        recheck = _Timer(loop, dirty.set)
        exits = _ExitWatch(loop, dirty.set)

        def on_change() -> None:
            loop.call_soon_threadsafe(debounce.after, self._debounce_seconds)

        try:
            teardown = watch_sessions(on_change, watch_dirs=self._source.WATCH_DIRS)
            refresher = asyncio.create_task(self._refresh(dirty, on_board, exits, recheck))
            refresher.add_done_callback(lambda _: stop.set())
            try:
                await stop.wait()
            finally:
                stop.set()
                teardown()
                refresher.cancel()
                debounce.cancel()
                recheck.cancel()
            if refresher.done():
                refresher.result()
            else:
                await asyncio.wait({refresher})
        finally:
            # Close only once the worker is done, so no refresh watches a closed kqueue.
            exits.close()

    async def _refresh(
        self,
        dirty: asyncio.Event,
        on_board: Callable[[dict[str, Any]], None],
        exits: _ExitWatch,
        recheck: _Timer,
    ) -> None:
        def read() -> tuple[tuple[AgentSession, ...], float | None]:
            return self._source.list_sessions(), self._source.recheck_seconds()

        while True:
            await dirty.wait()
            dirty.clear()
            sessions, delay = await asyncio.to_thread(read)
            if (snapshot := self._board.update(sessions)) is not None:
                on_board(snapshot)
            exits.watch({s.pid for s in sessions})
            recheck.after(delay)

    async def serve(
        self,
        stop: asyncio.Event,
        *,
        listener: socket.socket,
        idle_exit_seconds: float,
        max_unread_bytes: int,
    ) -> None:
        server = lease.LeaseServer(
            idle_exit_seconds=idle_exit_seconds,
            max_unread_bytes=max_unread_bytes,
            on_dismiss=self._dismiss,
            on_restore=partial(self._run, self._source.restore),
        )
        publisher = asyncio.create_task(
            self.publish(stop, lambda snapshot: server.publish(board_line(snapshot)))
        )
        publisher.add_done_callback(lambda _: stop.set())
        try:
            await server.serve(listener, stop)
        finally:
            stop.set()
            if self._changes:
                await asyncio.wait(set(self._changes))
        await publisher

    def _dismiss(self, session_id: str, changed_at: float | None) -> None:
        # Only the current board's changed_at counts, so a stale board dismisses nothing.
        entries = self._board.latest["sessions"] if self._board.latest is not None else []
        on_board_now = any(
            e["id"] == session_id and e["changed_at"] == changed_at for e in entries
        )
        session = self._board.sessions.get(session_id)
        if not on_board_now or session is None:
            logger.info("Ignoring dismiss of %r at %s: not on the board", session_id, changed_at)
            return
        self._run(
            self._source.dismiss,
            session.agent,
            session_id,
            session.state,
            session.reason,
            session.changed_at,
        )

    def _run(self, change: Callable[..., object], *args: object) -> None:
        task = asyncio.create_task(asyncio.to_thread(change, *args))
        self._changes.add(task)
        task.add_done_callback(self._changed)

    def _changed(self, task: asyncio.Task[object]) -> None:
        self._changes.discard(task)
        if not task.cancelled() and (exc := task.exception()) is not None:
            logger.error("dismiss or restore failed", exc_info=exc)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(_track())


async def _track() -> None:
    listeners = launchd.activate_socket("Lease")
    if not listeners:
        raise SystemExit(
            "deckmate-tracker serves the board on the socket launchd opens for it; "
            "start it with `deckmate start deck` or `deckmate start dock`."
        )
    stop = asyncio.Event()

    def shutdown(signum: int) -> None:
        logger.info("Signal %d received, shutting down", signum)
        stop.set()

    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, shutdown, signum)

    logger.info("Serving leases; idle exit after %.1fs", IDLE_EXIT_SECONDS)
    try:
        await Tracker(sessions_source, debounce_seconds=DEBOUNCE_SECONDS).serve(
            stop,
            listener=listeners[0],
            idle_exit_seconds=IDLE_EXIT_SECONDS,
            max_unread_bytes=lease.MAX_UNREAD_BYTES,
        )
    finally:
        for listener in listeners:
            listener.close()
