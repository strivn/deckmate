from __future__ import annotations

import contextlib
import socket
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Self

from deckmate.clock import REAL_CLOCK, Clock
from deckmate.sources.session import AgentSession
from deckmate.state import AgentState, Surface
from deckmate.tracker.tracker import board_line, board_snapshot

from .conftest import make_session

THREAD_PREFIX = "fake-tracker-"
_POLL_SECONDS = 0.02


def board_of(*sessions: AgentSession) -> bytes:
    return board_line(board_snapshot(sessions))


EMPTY_BOARD = board_of()


def desktop_session(
    sid: str, *, changed_at: float = 100.0, active_ms: float = 1000.0
) -> AgentSession:
    return make_session(
        sid,
        surface=Surface.APP,
        label_id=sid,
        state=AgentState.IDLE,
        changed_at=changed_at,
        last_active=active_ms,
        started_at=1.0,
    )


def eventually(predicate: Callable[[], bool], timeout: float, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        if predicate():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(interval)


@dataclass
class Connection:
    sock: socket.socket
    accepted_at: float
    lines: list[bytes] = field(default_factory=list)
    closed: threading.Event = field(default_factory=threading.Event)

    @property
    def is_lease(self) -> bool:
        return bool(self.lines) and self.lines[0] == b"lease"

    def lines_after_first(self) -> list[bytes]:
        return list(self.lines[1:])


class FakeTracker:
    def __init__(
        self,
        path: Path,
        *,
        board_on_lease: bytes | None = EMPTY_BOARD,
        delay: float = 0.0,
        clock: Clock = REAL_CLOCK,
    ) -> None:
        self.path = path
        self.board_on_lease = board_on_lease
        self.delay = delay
        self.connections: list[Connection] = []
        self._clock = clock
        self._lock = threading.Lock()
        self._closing = threading.Event()
        self._threads: list[threading.Thread] = []
        self._timers: list[Callable[[], None]] = []
        self._listener: socket.socket | None = None

    def start(self) -> Self:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.unlink(missing_ok=True)
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(self.path))
        listener.listen(64)
        listener.settimeout(_POLL_SECONDS)
        self._listener = listener
        self._spawn(self._accept_loop)
        return self

    def close(self) -> None:
        self._closing.set()
        with self._lock:
            timers = list(self._timers)
            connections = list(self.connections)
        for cancel in timers:
            cancel()
        for connection in connections:
            _shut(connection.sock)
        for thread in list(self._threads):
            thread.join(2.0)
        if self._listener is not None:
            self._listener.close()
        self.path.unlink(missing_ok=True)

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def leases(self) -> list[Connection]:
        with self._lock:
            return [c for c in self.connections if c.is_lease and not c.closed.is_set()]

    def lease_count(self) -> int:
        return len(self.leases())

    def all_lines_after_lease(self) -> list[bytes]:
        with self._lock:
            connections = list(self.connections)
        return [line for c in connections if c.is_lease for line in c.lines_after_first()]

    def dismiss_lines(self) -> list[bytes]:
        return [line for line in self.all_lines_after_lease() if line.startswith(b"dismiss")]

    def send(self, line: bytes) -> None:
        for connection in self.leases():
            _send(connection.sock, line)

    def send_sessions(self, *sessions: AgentSession) -> None:
        self.send(board_of(*sessions))

    def _spawn(self, target: Callable[..., None], *args: Any) -> None:
        thread = threading.Thread(
            target=target, args=args, daemon=True, name=f"{THREAD_PREFIX}{target.__name__}"
        )
        self._threads.append(thread)
        thread.start()

    def _accept_loop(self) -> None:
        assert self._listener is not None
        while not self._closing.is_set():
            try:
                sock, _ = self._listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            sock.settimeout(_POLL_SECONDS)
            connection = Connection(sock=sock, accepted_at=time.monotonic())
            with self._lock:
                self.connections.append(connection)
            self._spawn(self._read_loop, connection)

    def _read_loop(self, connection: Connection) -> None:
        buffer = bytearray()
        try:
            while not self._closing.is_set():
                try:
                    chunk = connection.sock.recv(4096)
                except TimeoutError:
                    continue
                except OSError:
                    return
                if not chunk:
                    return
                buffer.extend(chunk)
                while b"\n" in buffer:
                    line, _, rest = bytes(buffer).partition(b"\n")
                    buffer = bytearray(rest)
                    self._on_line(connection, line)
        finally:
            connection.closed.set()
            connection.sock.close()

    def _on_line(self, connection: Connection, line: bytes) -> None:
        with self._lock:
            connection.lines.append(line)
            first = len(connection.lines) == 1
        if not (first and line == b"lease" and self.board_on_lease is not None):
            return
        if self.delay <= 0:
            _send(connection.sock, self.board_on_lease)
            return
        sock, board = connection.sock, self.board_on_lease
        cancel = self._clock.call_later(self.delay, lambda: _send(sock, board))
        with self._lock:
            self._timers.append(cancel)


def _send(sock: socket.socket, line: bytes) -> None:
    with contextlib.suppress(OSError):
        sock.sendall(line)


def _shut(sock: socket.socket) -> None:
    with contextlib.suppress(OSError):
        sock.shutdown(socket.SHUT_RDWR)


def threads_besides_the_fake() -> set[threading.Thread]:
    return {t for t in threading.enumerate() if not t.name.startswith(THREAD_PREFIX)}


def sessions_ids(entries: Iterable[Any]) -> list[str]:
    return [entry.session_id for entry in entries]
