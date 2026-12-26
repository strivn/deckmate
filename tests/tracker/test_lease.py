from __future__ import annotations

import asyncio
import contextlib
import os
import socket
from collections.abc import AsyncGenerator, Callable, Coroutine
from pathlib import Path

import pytest

from deckmate.tracker import lease

_BOARD_LINE = b"board-1\n"


class _SkewedLoop(asyncio.SelectorEventLoop):
    skew = 0.0
    limit: asyncio.Timeout

    def time(self) -> float:
        return super().time() + self.skew

    def advance(self, seconds: float) -> None:
        self.skew += seconds
        self.limit.reschedule(self.time() + 10)


def _run(scenario: Callable[[_SkewedLoop], Coroutine[object, object, None]]) -> None:
    async def main() -> None:
        loop = asyncio.get_running_loop()
        assert isinstance(loop, _SkewedLoop)
        async with asyncio.timeout(10) as loop.limit:
            await scenario(loop)

    asyncio.run(main(), loop_factory=_SkewedLoop)


def _server(
    *,
    max_unread_bytes: int = lease.MAX_UNREAD_BYTES,
    on_dismiss: Callable[[str, float | None], None] = lambda *_: None,
    on_restore: Callable[[], None] = lambda: None,
) -> lease.LeaseServer:
    return lease.LeaseServer(
        idle_exit_seconds=1000,
        max_unread_bytes=max_unread_bytes,
        on_dismiss=on_dismiss,
        on_restore=on_restore,
    )


@contextlib.asynccontextmanager
async def _serving(
    folder: Path, server: lease.LeaseServer
) -> AsyncGenerator[tuple[Path, asyncio.Event]]:
    path = folder / "t.sock"
    stop = asyncio.Event()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(os.fspath(path))
        listener.listen()
        serving = asyncio.create_task(server.serve(listener, stop))
        try:
            yield path, stop
        finally:
            stop.set()
            await serving


async def _send(path: Path, data: bytes) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    reader, writer = await asyncio.open_unix_connection(path)
    writer.write(data)
    return reader, writer


async def _lease(path: Path) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    reader, writer = await _send(path, b"lease\n")
    assert await reader.readline() == _BOARD_LINE
    return reader, writer


async def _status(path: Path) -> bytes:
    reader, writer = await _send(path, b"status\n")
    reply = await reader.read()
    writer.close()
    return reply


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (b"dismiss s1 1.5", ("s1", 1.5)),
        (b"dismiss s1 7", ("s1", 7.0)),
        (b"dismiss s1 null", ("s1", None)),
    ],
)
def test_a_dismiss_line_names_the_session_and_its_time(
    line: bytes, expected: tuple[str, float | None]
) -> None:
    assert lease._parse_dismiss(line) == expected


@pytest.mark.parametrize(
    "line",
    [
        b"dismiss s1",
        b"dismiss s1 1.0 extra",
        b"hide s1 1.0",
        b"dismiss s1 NaN",
        b"dismiss s1 Infinity",
        b"dismiss s1 -Infinity",
        b"dismiss s1 true",
        b'dismiss s1 "1.0"',
        b"dismiss s1 [1]",
        b"dismiss s1 soon",
        b"dismiss s1 1" + b"0" * 400,
        b"dismiss \xff 1.0",
    ],
)
def test_a_malformed_dismiss_line_is_refused(line: bytes) -> None:
    assert lease._parse_dismiss(line) is None


@pytest.mark.parametrize(
    "first",
    [b"hello\n", b"x" * 600, b"dismiss s1 1.0\n", b"restore\n"],
    ids=["garbage", "overlong", "dismiss", "restore"],
)
def test_a_first_line_that_is_no_command_closes_the_connection(
    socket_root: Path, monkeypatch: pytest.MonkeyPatch, first: bytes
) -> None:
    monkeypatch.setattr(lease, "_FIRST_LINE_SECONDS", 60)
    calls: list[str] = []

    async def scenario(_: _SkewedLoop) -> None:
        server = _server(
            on_dismiss=lambda *_: calls.append("dismiss"),
            on_restore=lambda: calls.append("restore"),
        )
        async with _serving(socket_root, server) as (path, _stop):
            reader, writer = await _send(path, first)
            with contextlib.suppress(ConnectionResetError):
                assert await reader.read() == b""
            writer.close()
            assert await _status(path) == b"clients=0\n"

    _run(scenario)

    assert calls == []


def test_a_client_that_sends_nothing_is_dropped(
    socket_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lease, "_FIRST_LINE_SECONDS", 0.05)

    async def scenario(_: _SkewedLoop) -> None:
        server = _server()
        async with _serving(socket_root, server) as (path, _stop):
            reader, writer = await _send(path, b"")
            assert await reader.read() == b""
            writer.close()

    _run(scenario)


def test_a_holder_whose_line_runs_past_the_limit_is_dropped(socket_root: Path) -> None:
    async def scenario(_: _SkewedLoop) -> None:
        server = _server()
        server.publish(_BOARD_LINE)
        async with _serving(socket_root, server) as (path, _stop):
            reader, writer = await _lease(path)

            writer.write(b"x" * (lease.MAX_LINE_BYTES + 1))

            assert await reader.read() == b""
            writer.close()
            assert await _status(path) == b"clients=0\n"

    _run(scenario)


def test_a_holders_malformed_lines_are_ignored_and_it_stays(socket_root: Path) -> None:
    async def scenario(_: _SkewedLoop) -> None:
        dismissed: asyncio.Queue[tuple[str, float | None]] = asyncio.Queue()
        server = _server(
            on_dismiss=lambda sid, changed_at: dismissed.put_nowait((sid, changed_at))
        )
        server.publish(_BOARD_LINE)
        async with _serving(socket_root, server) as (path, _stop):
            reader, writer = await _lease(path)

            writer.write(b"dismiss s1 NaN\nnonsense\ndismiss s2 2.0\n")

            assert await dismissed.get() == ("s2", 2.0)
            assert dismissed.empty()
            server.publish(b"board-2\n")
            assert await reader.readline() == b"board-2\n"
            writer.close()

    _run(scenario)


@pytest.mark.parametrize("word", [b"lease", b"status", b"board"])
def test_a_known_command_needs_no_newline(word: bytes) -> None:
    async def read() -> bytes | None:
        reader = asyncio.StreamReader()
        reader.feed_data(word)
        return await asyncio.wait_for(lease._read_command(reader), 1)

    assert asyncio.run(read()) == word


def test_the_server_stops_once_no_lease_arrives_in_time(socket_root: Path) -> None:
    async def scenario(loop: _SkewedLoop) -> None:
        server = _server()
        async with _serving(socket_root, server) as (path, stop):
            await _status(path)
            assert not stop.is_set()

            loop.advance(1001)

            await stop.wait()

    _run(scenario)


def test_a_lease_holds_off_the_idle_exit_until_it_is_released(socket_root: Path) -> None:
    async def scenario(loop: _SkewedLoop) -> None:
        server = _server()
        server.publish(_BOARD_LINE)
        async with _serving(socket_root, server) as (path, stop):
            _reader, writer = await _lease(path)
            loop.advance(1001)
            assert await _status(path) == b"clients=1\n"
            assert not stop.is_set()

            writer.close()
            while await _status(path) != b"clients=0\n":
                pass
            loop.advance(1001)

            await stop.wait()

    _run(scenario)


def test_releasing_one_of_two_leases_keeps_the_server_running(socket_root: Path) -> None:
    async def scenario(loop: _SkewedLoop) -> None:
        server = _server()
        server.publish(_BOARD_LINE)
        async with _serving(socket_root, server) as (path, stop):
            _reader, released = await _lease(path)
            _reader, held = await _lease(path)

            released.close()
            while await _status(path) != b"clients=1\n":
                pass
            loop.advance(1001)

            assert await _status(path) == b"clients=1\n"
            assert not stop.is_set()
            held.close()

    _run(scenario)


def test_a_holder_over_the_unread_limit_is_dropped(socket_root: Path) -> None:
    async def scenario(_: _SkewedLoop) -> None:
        server = _server(max_unread_bytes=1024)
        server.publish(_BOARD_LINE)
        async with _serving(socket_root, server) as (path, _stop):
            _reader, writer = await _lease(path)
            assert await _status(path) == b"clients=1\n"

            server.publish(b"x" * 8_000_000 + b"\n")

            assert await _status(path) == b"clients=0\n"
            writer.close()

    _run(scenario)


def test_status_answers_with_the_lease_count(socket_root: Path) -> None:
    async def scenario(_: _SkewedLoop) -> None:
        server = _server()
        server.publish(_BOARD_LINE)
        async with _serving(socket_root, server) as (path, _stop):
            assert await _status(path) == b"clients=0\n"
            _reader, writer = await _lease(path)

            assert await _status(path) == b"clients=1\n"
            assert await asyncio.to_thread(lease.query_status, path, timeout=5) == 1
            writer.close()

    _run(scenario)
