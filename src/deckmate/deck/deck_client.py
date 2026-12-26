from __future__ import annotations

import logging
import socket
import threading
from collections.abc import Callable
from pathlib import Path

from deckmate.clock import REAL_CLOCK, Clock
from deckmate.tracker import lease
from deckmate.tracker.board import BoardEntry, parse_board_line

log = logging.getLogger("deckmate")

OUTAGE_SECONDS = 15.0
FIRST_BACKOFF_SECONDS = 0.25
MAX_BACKOFF_SECONDS = 30.0

_SOCKET_TIMEOUT_SECONDS = 0.25
_MAX_LINE_BYTES = 4 * 1024 * 1024
_RECV_BYTES = 64 * 1024
_LEASE = b"lease\n"


class TrackerClient:
    def __init__(
        self,
        socket_path: Path,
        *,
        on_board: Callable[[tuple[BoardEntry, ...] | None], None],
        clock: Clock = REAL_CLOCK,
    ) -> None:
        self._socket_path = socket_path
        self._on_board = on_board
        self._clock = clock
        self._stop = threading.Event()
        self._first_board = threading.Event()
        self._sock_lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._outage_since: float | None = None
        self._outage_reported = False

    def start(self) -> None:
        self._stop.clear()
        self._first_board.clear()
        self._thread = threading.Thread(target=self._run, name="deckmate-tracker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._sock_lock:
            if self._sock is not None:
                # shutdown, not close: closing an fd another thread reads can hit a reused fd.
                self._shutdown(self._sock)
        if self._thread is not None:
            self._thread.join()
            self._thread = None

    def wait_for_board(self, timeout: float) -> bool:
        return self._clock.wait(self._first_board, timeout)

    def dismiss(self, entry: BoardEntry) -> None:
        changed_at = "null" if entry.changed_at is None else repr(entry.changed_at)
        line = f"dismiss {entry.session_id} {changed_at}\n".encode()
        has_space = any(c.isspace() for c in entry.session_id)
        if has_space or len(line) > lease.MAX_LINE_BYTES:
            log.warning("Not dismissing %r: not sendable as one line", entry.session_id)
            return
        with self._sock_lock:
            sock = self._sock
            if sock is None:
                log.info("Not dismissing %s: no tracker connected", entry.session_id)
                return
            try:
                sock.sendall(line)
            # Half a line would garble the next one, so a timed-out send drops the connection.
            except TimeoutError:
                log.warning("Dismiss of %s timed out; reconnecting", entry.session_id)
                self._shutdown(sock)
                return
            except OSError as exc:
                log.info("Dismiss of %s not sent: %s", entry.session_id, exc)
                return
        log.info("Asked the tracker to dismiss %s", entry.session_id)

    def _run(self) -> None:
        self._outage_since = self._clock.monotonic()
        self._outage_reported = False
        backoff = FIRST_BACKOFF_SECONDS
        failure_logged = False
        while not self._stop.is_set():
            sock = self._connect()
            if sock is None:
                if not failure_logged:
                    log.info("No tracker at %s; retrying", self._socket_path)
                    failure_logged = True
            else:
                log.info("Holding the tracker's lease")
                delivered = self._follow(sock)
                with self._sock_lock:
                    self._sock = None
                sock.close()
                if self._stop.is_set():
                    return
                log.info("Tracker connection ended; reconnecting")
                if delivered:
                    backoff = FIRST_BACKOFF_SECONDS
                    failure_logged = False
                    self._outage_since = self._clock.monotonic()
                    self._outage_reported = False
            self._pause(backoff)
            backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)

    def _connect(self) -> socket.socket | None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(_SOCKET_TIMEOUT_SECONDS)
        with self._sock_lock:
            if self._stop.is_set():
                sock.close()
                return None
            self._sock = sock
        try:
            sock.connect(str(self._socket_path))
            sock.sendall(_LEASE)
        except OSError:
            with self._sock_lock:
                self._sock = None
            sock.close()
            return None
        return sock

    def _follow(self, sock: socket.socket) -> bool:
        delivered = False
        buffer = bytearray()
        while not self._stop.is_set():
            try:
                chunk = sock.recv(_RECV_BYTES)
            except TimeoutError:
                self._check_outage()
                continue
            except OSError:
                return delivered
            if not chunk:
                return delivered
            buffer += chunk
            lines: list[bytes] = []
            if b"\n" in chunk:
                *lines, rest = bytes(buffer).split(b"\n")
                buffer = bytearray(rest)
            for line in lines:
                entries = parse_board_line(line.rstrip(b"\r"))
                if entries is None:
                    log.debug("Ignoring a tracker line that is not a board")
                    continue
                delivered = True
                self._outage_since = None
                self._outage_reported = False
                self._first_board.set()
                self._on_board(entries)
            if len(buffer) > _MAX_LINE_BYTES:
                log.warning(
                    "Dropping the tracker connection: a line passed %d bytes", _MAX_LINE_BYTES
                )
                return delivered
            self._check_outage()
        return delivered

    def _pause(self, seconds: float) -> None:
        deadline = self._clock.monotonic() + seconds
        while not self._stop.is_set():
            now = self._clock.monotonic()
            if now >= deadline:
                return
            self._check_outage()
            wake = deadline
            if self._outage_since is not None and not self._outage_reported:
                wake = min(wake, self._outage_since + OUTAGE_SECONDS)
            self._clock.wait(self._stop, max(wake - now, 0.0))

    def _check_outage(self) -> None:
        if self._outage_since is None or self._outage_reported:
            return
        if self._clock.monotonic() - self._outage_since < OUTAGE_SECONDS:
            return
        self._outage_reported = True
        log.warning("No tracker for %.1fs; showing that it is gone", OUTAGE_SECONDS)
        self._on_board(None)

    @staticmethod
    def _shutdown(sock: socket.socket) -> None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            log.debug("tracker socket already down")
