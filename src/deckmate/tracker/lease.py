from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import socket
import sys
from collections.abc import Callable
from pathlib import Path

logger = logging.getLogger(__name__)

_FIRST_LINE_SECONDS = 1.0
_LAST_BYTES_SECONDS = 1.0
MAX_LINE_BYTES = 256
_LEASE = b"lease"
_STATUS = b"status"
_BOARD = b"board"
_DISMISS = b"dismiss"
_RESTORE = b"restore"
MAX_UNREAD_BYTES = 64 * 1024


async def _read_command(
    reader: asyncio.StreamReader, rest: bytearray | None = None
) -> bytes | None:
    buffer = bytearray()
    while True:
        chunk = await reader.read(MAX_LINE_BYTES)
        buffer += chunk
        # A known word needs no newline: none is a prefix of another.
        line, newline, after = bytes(buffer).partition(b"\n")
        command = line.strip()
        if newline or command in (_LEASE, _STATUS, _BOARD):
            if rest is not None:
                rest += after
            return command
        if not chunk or len(buffer) > MAX_LINE_BYTES:
            return None


def finite_number(value: object) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        finite = math.isfinite(value)
    except OverflowError:
        return None
    return value if finite else None


def _parse_dismiss(line: bytes) -> tuple[str, float | None] | None:
    parts = line.split()
    if len(parts) != 3 or parts[0] != _DISMISS:
        return None
    try:
        session_id = parts[1].decode()
        changed_at = json.loads(parts[2])
    except ValueError:
        return None
    if changed_at is None:
        return session_id, None
    number = finite_number(changed_at)
    return None if number is None else (session_id, float(number))


class LeaseServer:
    def __init__(
        self,
        *,
        idle_exit_seconds: float,
        max_unread_bytes: int = MAX_UNREAD_BYTES,
        on_dismiss: Callable[[str, float | None], None],
        on_restore: Callable[[], None],
    ) -> None:
        self._idle_exit_seconds = idle_exit_seconds
        self._max_unread_bytes = max_unread_bytes
        self._on_dismiss = on_dismiss
        self._on_restore = on_restore
        self._leases: set[asyncio.StreamWriter] = set()
        self._handlers: set[asyncio.Task[None]] = set()
        self._idle_timer: asyncio.TimerHandle | None = None
        self._stop: asyncio.Event | None = None
        self._closing = False
        self._latest: bytes | None = None

    def publish(self, line: bytes) -> None:
        self._latest = line
        for writer in list(self._leases):
            self._send(writer, line)

    def _send(self, writer: asyncio.StreamWriter, line: bytes) -> None:
        # No drain(): a holder that stops reading builds up unread output, not a stall.
        transport = writer.transport
        if transport.is_closing():
            return
        writer.write(line)
        unread = transport.get_write_buffer_size()
        if unread <= self._max_unread_bytes:
            return
        logger.warning("Dropping a lease holder with %d bytes unread", unread)
        # abort(), not close(): close() waits for a flush that a stuck holder never allows.
        transport.abort()
        self._release(writer)

    async def serve(self, listener: socket.socket, stop: asyncio.Event) -> None:
        self._stop = stop
        self._closing = False
        # A dup, since asyncio closes what it serves; 3.13+ would also unlink the path.
        sock = listener.dup()
        if sys.version_info >= (3, 13):
            server = await asyncio.start_unix_server(self._handle, sock=sock, cleanup_socket=False)
        else:
            server = await asyncio.start_unix_server(self._handle, sock=sock)
        self._arm_idle_exit()
        try:
            await stop.wait()
        finally:
            self._closing = True
            self._disarm_idle_exit()
            server.close()
            handlers = list(self._handlers)
            for handler in handlers:
                handler.cancel()
            if handlers:
                await asyncio.wait(handlers)
            await server.wait_closed()

    def _arm_idle_exit(self) -> None:
        loop = asyncio.get_running_loop()
        self._idle_timer = loop.call_later(self._idle_exit_seconds, self._idle_exit)

    def _disarm_idle_exit(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None

    def _idle_exit(self) -> None:
        self._idle_timer = None
        logger.info("No lease for %.1fs; stopping", self._idle_exit_seconds)
        if self._stop is not None:
            self._stop.set()

    def _release(self, writer: asyncio.StreamWriter) -> None:
        if writer not in self._leases:
            return
        self._leases.discard(writer)
        if not self._leases and not self._closing:
            logger.info("Last lease released; idle exit in %.1fs", self._idle_exit_seconds)
            self._arm_idle_exit()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self._closing:
            writer.close()
            return
        task = asyncio.current_task()
        assert task is not None
        self._handlers.add(task)
        try:
            await self._converse(reader, writer)
        finally:
            self._handlers.discard(task)
            self._release(writer)
            writer.close()
            try:
                async with asyncio.timeout(_LAST_BYTES_SECONDS):
                    await writer.wait_closed()
            except ConnectionError:
                logger.debug("client left before its connection closed")
            except TimeoutError:
                logger.warning("Dropping a client that does not read its last bytes")
            finally:
                writer.transport.abort()

    async def _converse(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        buffer = bytearray()
        try:
            async with asyncio.timeout(_FIRST_LINE_SECONDS):
                command = await _read_command(reader, buffer)
        except (TimeoutError, ConnectionError):
            return
        if command in (_STATUS, _BOARD):
            if command == _STATUS:
                writer.write(f"clients={len(self._leases)}\n".encode())
            elif self._latest is not None:
                writer.write(self._latest)
            try:
                await writer.drain()
            except ConnectionError:
                logger.debug("%s client left before its reply", command.decode())
            return
        if command != _LEASE:
            return

        self._leases.add(writer)
        self._disarm_idle_exit()
        logger.info("Lease taken; %d held", len(self._leases))
        if self._latest is not None:
            self._send(writer, self._latest)
        with contextlib.suppress(ConnectionError):
            while True:
                line, newline, after = bytes(buffer).partition(b"\n")
                if newline:
                    buffer = bytearray(after)
                    self._on_line(line)
                    continue
                if len(buffer) > MAX_LINE_BYTES:
                    logger.warning("Dropping a lease holder that sent an overlong line")
                    return
                chunk = await reader.read(MAX_LINE_BYTES)
                if not chunk:
                    return
                buffer += chunk

    def _on_line(self, line: bytes) -> None:
        if line.split() == [_RESTORE]:
            self._on_restore()
            return
        parsed = _parse_dismiss(line)
        if parsed is None:
            logger.debug("Ignoring a lease holder's line %r", line[:MAX_LINE_BYTES])
            return
        self._on_dismiss(*parsed)


def query_status(socket_path: Path, *, timeout: float) -> int | None:
    reply = bytearray()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(timeout)
            conn.connect(str(socket_path))
            conn.sendall(_STATUS + b"\n")
            while b"\n" not in reply and len(reply) <= MAX_LINE_BYTES:
                chunk = conn.recv(MAX_LINE_BYTES)
                if not chunk:
                    break
                reply += chunk
    except OSError:
        return None
    key, sep, value = bytes(reply).partition(b"\n")[0].strip().partition(b"=")
    if key != b"clients" or not sep or not value.isdigit():
        return None
    return int(value)
