from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import os
import socket
import stat
import subprocess
import threading
import time
from collections.abc import AsyncGenerator, Callable, Generator
from pathlib import Path
from typing import Any

import pytest
from watchdog.events import FileModifiedEvent, FileSystemEventHandler
from watchdog.observers import fsevents

from deckmate.sources.session import AgentSession
from deckmate.state import Agent, AgentState, AttentionReason
from deckmate.tracker import lease, tracker
from deckmate.tracker.tracker import Tracker, watch_sessions

from ..conftest import FakeSource, make_session


@contextlib.contextmanager
def _listening(socket_root: Path) -> Generator[tuple[socket.socket, Path]]:
    path = socket_root / "t.sock"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(os.fspath(path))
        listener.listen()
        yield listener, path


async def _serve(source: FakeSource, listener: socket.socket, stop: asyncio.Event) -> None:
    await Tracker(source, debounce_seconds=0.01).serve(
        stop, listener=listener, idle_exit_seconds=30, max_unread_bytes=65536
    )


async def _run_tracker(
    socket_root: Path, watch_dir: Path, list_sessions: Callable[[], tuple[AgentSession, ...]]
) -> None:
    source = FakeSource(list_sessions=list_sessions, WATCH_DIRS=(watch_dir,))
    with _listening(socket_root) as (listener, _):
        await _serve(source, listener, asyncio.Event())


@contextlib.asynccontextmanager
async def _leased(
    socket_root: Path, source: FakeSource
) -> AsyncGenerator[
    tuple[asyncio.StreamWriter, asyncio.Event, asyncio.Task[None], dict[str, Any]]
]:
    stop = asyncio.Event()
    with _listening(socket_root) as (listener, path):
        tracking = asyncio.create_task(_serve(source, listener, stop))
        reader, writer = await asyncio.open_unix_connection(path)
        writer.write(b"lease\n")
        yield writer, stop, tracking, json.loads(await reader.readline())
        stop.set()
        await tracking
        writer.close()


def test_a_watch_that_cannot_start_ends_the_tracker(
    tmp_path: Path, socket_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class BrokenStream:
        def __init__(self, *_: object, **__: object) -> None: ...

        def run(self, *_: object) -> None:
            raise SystemError("cannot start the stream")

        def stop(self) -> None: ...

    monkeypatch.setattr(fsevents._fsevents, "Stream", BrokenStream)

    with pytest.raises(SystemError, match="cannot start the stream"):
        asyncio.run(asyncio.wait_for(_run_tracker(socket_root, tmp_path, tuple), 5))


def test_missing_watch_folders_are_created_private(tmp_path: Path) -> None:
    watched = tmp_path / "state" / "sessions"
    umask = os.umask(0o022)
    try:
        teardown = watch_sessions(lambda: None, watch_dirs=(watched,))
        teardown()
    finally:
        os.umask(umask)

    assert [stat.S_IMODE(p.stat().st_mode) for p in (watched.parent, watched)] == [0o700] * 2


def test_a_dismiss_that_does_not_match_the_board_is_ignored(
    tmp_path: Path, socket_root: Path
) -> None:
    session = make_session(
        "s1",
        pid=os.getpid(),
        state=AgentState.ATTENTION,
        reason=AttentionReason.DONE,
        changed_at=100.0,
    )
    dismissed: list[tuple[object, ...]] = []
    restored = threading.Event()

    def dismiss(*args: object) -> bool:
        dismissed.append(args)
        return True

    async def scenario() -> None:
        source = FakeSource(
            list_sessions=lambda: (session,),
            WATCH_DIRS=(tmp_path / "watched",),
            dismiss=dismiss,
            restore=restored.set,
        )
        async with _leased(socket_root, source) as (writer, _, _, board):
            (entry,) = board["sessions"]
            shown = entry["changed_at"]

            writer.write(f"dismiss s1 {shown - 1}\ndismiss gone {shown}\n".encode())
            writer.write(f"dismiss s1 {shown}\nrestore\n".encode())
            assert await asyncio.to_thread(restored.wait, 5)

    asyncio.run(asyncio.wait_for(scenario(), 10))

    assert dismissed == [(Agent.CLAUDE, "s1", AgentState.ATTENTION, AttentionReason.DONE, 100.0)]


def test_a_refresh_that_fails_ends_the_tracker(tmp_path: Path, socket_root: Path) -> None:
    def list_sessions() -> tuple[AgentSession, ...]:
        raise RuntimeError("cannot list the sessions")

    with pytest.raises(RuntimeError, match="cannot list the sessions"):
        asyncio.run(asyncio.wait_for(_run_tracker(socket_root, tmp_path, list_sessions), 5))


def test_a_dismiss_carries_the_newest_hook_time(socket_root: Path) -> None:
    shown = make_session(
        "s1",
        pid=os.getpid(),
        state=AgentState.ATTENTION,
        reason=AttentionReason.DONE,
        changed_at=100.0,
    )
    listed = [shown]
    reads = threading.Semaphore(0)
    dismissed: list[object] = []
    called = threading.Event()

    def list_sessions() -> tuple[AgentSession, ...]:
        reads.release()
        return (listed[0],)

    def dismiss(*args: object) -> bool:
        dismissed.append(args[-1])
        called.set()
        return True

    async def scenario() -> None:
        source = FakeSource(
            list_sessions=list_sessions, recheck_seconds=lambda: 0.01, dismiss=dismiss
        )
        async with _leased(socket_root, source) as (writer, _, _, _):
            listed[0] = dataclasses.replace(shown, changed_at=200.0)
            while reads.acquire(blocking=False):
                pass
            for _ in range(2):
                assert await asyncio.to_thread(reads.acquire, timeout=5)
            writer.write(b"dismiss s1 100.0\n")
            assert await asyncio.to_thread(called.wait, 5)

    asyncio.run(asyncio.wait_for(scenario(), 10))

    assert dismissed == [200.0]


class _SlowWatcherLoop(asyncio.SelectorEventLoop):
    handing_over = threading.Event()

    def call_soon_threadsafe(self, *args: Any, **kwargs: Any) -> asyncio.Handle:
        handle = super().call_soon_threadsafe(*args, **kwargs)
        if not threading.current_thread().name.startswith("asyncio_"):
            self.handing_over.set()
            time.sleep(0.5)
        return handle


def test_publish_leaves_no_watcher_thread_behind(tmp_path: Path) -> None:
    before = set(threading.enumerate())

    async def scenario() -> list[threading.Thread]:
        stop = asyncio.Event()
        published = asyncio.Event()
        source = FakeSource(WATCH_DIRS=(tmp_path,))
        publishing = asyncio.create_task(
            Tracker(source, debounce_seconds=0.01).publish(stop, lambda _: published.set())
        )
        await published.wait()
        (tmp_path / "s1.json").write_text("{}")
        assert await asyncio.to_thread(_SlowWatcherLoop.handing_over.wait, 5)
        stop.set()
        await publishing
        return [
            t for t in set(threading.enumerate()) - before if not t.name.startswith("asyncio_")
        ]

    assert asyncio.run(scenario(), loop_factory=_SlowWatcherLoop) == []


def test_a_restore_under_way_finishes_before_the_tracker_returns(socket_root: Path) -> None:
    running = threading.Event()
    release = threading.Event()

    def restore() -> None:
        running.set()
        release.wait(5)

    async def scenario() -> None:
        async with _leased(socket_root, FakeSource(restore=restore)) as (
            writer,
            stop,
            tracking,
            _,
        ):
            writer.write(b"restore\n")
            assert await asyncio.to_thread(running.wait, 5)
            stop.set()
            returned, _ = await asyncio.wait({tracking}, timeout=0.5)
            release.set()
            assert not returned

    asyncio.run(asyncio.wait_for(scenario(), 10))


def test_a_restore_that_fails_is_logged(
    socket_root: Path, caplog: pytest.LogCaptureFixture
) -> None:
    ran = threading.Event()

    def restore() -> None:
        ran.set()
        raise OSError("disk full")

    async def scenario() -> None:
        async with _leased(socket_root, FakeSource(restore=restore)) as (writer, _, _, _):
            writer.write(b"restore\n")
            assert await asyncio.to_thread(ran.wait, 5)

    asyncio.run(asyncio.wait_for(scenario(), 10))

    assert [
        (r.getMessage(), r.exc_info and str(r.exc_info[1]))
        for r in caplog.records
        if r.levelname == "ERROR"
    ] == [("dismiss or restore failed", "disk full")]


class _StillObserver:
    handler: FileSystemEventHandler

    def schedule(self, handler: FileSystemEventHandler, path: str, *, recursive: bool) -> None:
        _StillObserver.handler = handler

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def join(self) -> None: ...


@pytest.fixture
def no_file_events(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tracker, "Observer", _StillObserver)


@pytest.mark.usefixtures("no_file_events")
@pytest.mark.parametrize("reads_still_listed", [0, 3])
def test_a_killed_session_leaves_the_board(tmp_path: Path, reads_still_listed: int) -> None:
    agent = subprocess.Popen(["/bin/sleep", "60"])
    session = make_session("s1", pid=agent.pid)
    lingering = reads_still_listed

    def list_sessions() -> tuple[AgentSession, ...]:
        nonlocal lingering
        if agent.poll() is None:
            return (session,)
        if lingering:
            lingering -= 1
            return (session,)
        return ()

    async def scenario() -> None:
        stop = asyncio.Event()
        boards: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        source = FakeSource(list_sessions=list_sessions, WATCH_DIRS=(tmp_path / "watched",))
        publishing = asyncio.create_task(
            Tracker(source, debounce_seconds=0.01).publish(stop, boards.put_nowait)
        )
        assert [e["id"] for e in (await boards.get())["sessions"]] == ["s1"]

        agent.kill()

        assert (await boards.get())["sessions"] == []
        stop.set()
        await publishing

    try:
        asyncio.run(asyncio.wait_for(scenario(), 10))
    finally:
        agent.kill()
        agent.wait()


def test_a_gone_pid_does_not_leave_the_pids_after_it_unwatched() -> None:
    agents = [subprocess.Popen(["/bin/sleep", "60"]) for _ in range(4)]
    pids = {agent.pid for agent in agents}
    order = list(pids - set())
    by_pid = {agent.pid: agent for agent in agents}

    async def scenario() -> None:
        exited = asyncio.Event()
        watch = tracker._ExitWatch(asyncio.get_running_loop(), exited.set)
        try:
            watch.watch(pids)
            await exited.wait()
            exited.clear()

            by_pid[order[-1]].kill()

            await exited.wait()
        finally:
            watch.close()

    try:
        by_pid[order[0]].kill()
        by_pid[order[0]].wait()
        asyncio.run(asyncio.wait_for(scenario(), 10))
    finally:
        for agent in agents:
            agent.kill()
            agent.wait()


def _file_event(folder: Path) -> None:
    _StillObserver.handler.dispatch(FileModifiedEvent(os.fspath(folder / "s1.json")))


async def _reads_after_events(tmp_path: Path, events: int, *, stop_at_once: bool) -> int:
    reads: list[None] = []
    published = asyncio.Event()

    def list_sessions() -> tuple[AgentSession, ...]:
        reads.append(None)
        return ()

    source = FakeSource(list_sessions=list_sessions, WATCH_DIRS=(tmp_path,))
    stop = asyncio.Event()
    publishing = asyncio.create_task(
        Tracker(source, debounce_seconds=0.5).publish(stop, lambda _: published.set())
    )
    await published.wait()
    for _ in range(events):
        _file_event(tmp_path)
        await asyncio.sleep(0.1)
    if stop_at_once:
        stop.set()
        await publishing
        _file_event(tmp_path)
    await asyncio.sleep(1.0)
    stop.set()
    await publishing
    return len(reads) - 1


@pytest.mark.usefixtures("no_file_events")
def test_a_burst_longer_than_the_debounce_calls_for_one_refresh(tmp_path: Path) -> None:
    assert asyncio.run(_reads_after_events(tmp_path, 8, stop_at_once=False)) == 1


@pytest.mark.usefixtures("no_file_events")
def test_no_file_event_around_the_stop_reads_the_sessions_again(tmp_path: Path) -> None:
    assert asyncio.run(_reads_after_events(tmp_path, 1, stop_at_once=True)) == 0


class _SkewedLoop(asyncio.SelectorEventLoop):
    skew = 0.0

    def time(self) -> float:
        return super().time() + self.skew


@pytest.mark.usefixtures("no_file_events")
def test_the_board_is_read_again_when_a_recheck_is_due(tmp_path: Path) -> None:
    reads = threading.Semaphore(0)

    def list_sessions() -> tuple[AgentSession, ...]:
        reads.release()
        return ()

    async def scenario() -> None:
        loop = asyncio.get_running_loop()
        assert isinstance(loop, _SkewedLoop)
        stop = asyncio.Event()
        published = asyncio.Event()
        source = FakeSource(
            list_sessions=list_sessions,
            WATCH_DIRS=(tmp_path / "watched",),
            recheck_seconds=lambda: 1000.0,
        )
        publishing = asyncio.create_task(
            Tracker(source, debounce_seconds=0.01).publish(stop, lambda _: published.set())
        )
        await published.wait()
        assert reads.acquire(blocking=False)

        loop.skew += 1001

        assert await asyncio.to_thread(reads.acquire, timeout=5)
        stop.set()
        await publishing

    asyncio.run(scenario(), loop_factory=_SkewedLoop)


def _lease_server(max_unread_bytes: int) -> lease.LeaseServer:
    return lease.LeaseServer(
        idle_exit_seconds=30,
        max_unread_bytes=max_unread_bytes,
        on_dismiss=lambda *_: None,
        on_restore=lambda: None,
    )


@pytest.mark.parametrize("command", [b"lease\n", b"board\n"])
def test_a_client_that_stops_reading_does_not_keep_the_tracker(
    socket_root: Path, monkeypatch: pytest.MonkeyPatch, command: bytes
) -> None:
    monkeypatch.setattr(lease, "_LAST_BYTES_SECONDS", 0.2)
    board = b"x" * 4_000_000 + b"\n"

    async def scenario() -> None:
        with (
            _listening(socket_root) as (listener, path),
            socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stuck,
        ):
            server = _lease_server(len(board))
            server.publish(board)
            stop = asyncio.Event()
            serving = asyncio.create_task(server.serve(listener, stop))
            stuck.connect(os.fspath(path))
            stuck.sendall(command)
            while not server._handlers:
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.1)
            stop.set()
            await asyncio.wait_for(serving, 5)

    asyncio.run(scenario())


def test_a_client_still_gets_its_last_bytes(socket_root: Path) -> None:
    board = b"x" * 1_000_000 + b"\n"

    async def scenario() -> bytes:
        with _listening(socket_root) as (listener, path):
            server = _lease_server(len(board))
            server.publish(board)
            stop = asyncio.Event()
            serving = asyncio.create_task(server.serve(listener, stop))
            reader, writer = await asyncio.open_unix_connection(path)
            writer.write(b"lease\n")
            first = await reader.read(10)
            stop.set()
            rest = await reader.read()
            writer.close()
            await serving
            return first + rest

    assert asyncio.run(scenario()) == board
