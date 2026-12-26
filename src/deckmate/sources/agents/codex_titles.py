from __future__ import annotations

import json
import logging
import os
import selectors
import shutil
import signal
import subprocess
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass

logger = logging.getLogger(__name__)

_INVALID_REQUEST = -32600


@dataclass(frozen=True)
class ThreadMetadata:
    name: str | None
    ephemeral: bool


def _launch_environment() -> dict[str, str]:
    return os.environ | {
        "PATH": os.pathsep.join(
            (os.environ.get("PATH", os.defpath), "/opt/homebrew/bin", "/usr/local/bin")
        )
    }


def _send(process: subprocess.Popen[bytes], message: dict[str, object]) -> None:
    assert process.stdin is not None
    data = json.dumps(message).encode() + b"\n"
    if os.write(process.stdin.fileno(), data) != len(data):
        raise OSError("App Server is not accepting metadata requests")


def _thread_metadata(result: object, session_id: str) -> ThreadMetadata | None:
    thread = result.get("thread") if isinstance(result, dict) else None
    if not isinstance(thread, dict) or thread.get("id") != session_id:
        return None
    name = thread.get("name")
    ephemeral = thread.get("ephemeral")
    if not isinstance(ephemeral, bool):
        return None
    return ThreadMetadata(
        name.strip() if isinstance(name, str) and name.strip() else None, ephemeral
    )


def _handle_reply(
    process: subprocess.Popen[bytes],
    message: dict[str, object],
    session_ids: tuple[str, ...],
    pending: dict[int, str],
    threads: dict[str, ThreadMetadata | None],
) -> bool:
    request_id = message.get("id")
    if request_id == 1:
        if "error" in message:
            return True
        _send(process, {"method": "initialized", "params": {}})
        for number, session_id in enumerate(session_ids, start=2):
            pending[number] = session_id
            _send(
                process,
                {
                    "id": number,
                    "method": "thread/read",
                    "params": {"threadId": session_id, "includeTurns": False},
                },
            )
        return False
    if isinstance(request_id, int) and request_id in pending:
        session_id = pending.pop(request_id)
        error = message.get("error")
        if isinstance(error, dict) and error.get("code") == _INVALID_REQUEST:
            threads[session_id] = None
        elif thread := _thread_metadata(message.get("result"), session_id):
            threads[session_id] = thread
        return not pending
    return False


def _converse(
    process: subprocess.Popen[bytes],
    session_ids: tuple[str, ...],
    deadline: float,
    threads: dict[str, ThreadMetadata | None],
) -> None:
    assert process.stdin is not None and process.stdout is not None
    os.set_blocking(process.stdin.fileno(), False)
    buffer = b""
    pending: dict[int, str] = {}
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        _send(
            process,
            {
                "id": 1,
                "method": "initialize",
                "params": {"clientInfo": {"name": "deckmate", "version": "0.1.0"}},
            },
        )
        while remaining := max(0.0, deadline - time.monotonic()):
            if not selector.select(remaining):
                return
            chunk = os.read(process.stdout.fileno(), 65536)
            if not chunk:
                return
            buffer += chunk
            while b"\n" in buffer:
                line, _, buffer = buffer.partition(b"\n")
                message = json.loads(line)
                if isinstance(message, dict) and _handle_reply(
                    process, message, session_ids, pending, threads
                ):
                    return


def _stop_server(process: subprocess.Popen[bytes]) -> None:
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    with suppress(subprocess.TimeoutExpired):
        process.wait(timeout=0.2)
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


def read_threads(
    session_ids: tuple[str, ...], *, timeout: float = 2.0
) -> dict[str, ThreadMetadata | None]:
    threads: dict[str, ThreadMetadata | None] = {}
    if not session_ids:
        return threads
    environment = _launch_environment()
    executable = shutil.which("codex", path=environment["PATH"])
    if executable is None:
        return threads
    try:
        with subprocess.Popen(
            [executable, "app-server", "--listen", "stdio://", "-c", "analytics.enabled=false"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=environment,
            start_new_session=True,
        ) as process:
            deadline = time.monotonic() + timeout
            try:
                _converse(process, session_ids, deadline, threads)
            finally:
                _stop_server(process)
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        pass
    return threads


_KNOWN_SECONDS = 30.0
_RETRY_FIRST_SECONDS = 5.0
_RETRY_MAX_SECONDS = 300.0
_UNKNOWN_MAX_SECONDS = _KNOWN_SECONDS

_UNANSWERED = ThreadMetadata(None, False)


@dataclass(frozen=True)
class _Check:
    due: float
    wait: float


class MetadataCache:
    def __init__(self) -> None:
        self._threads: dict[str, ThreadMetadata | None] = {}
        self._checks: dict[str, _Check] = {}
        self._lookup: Future[dict[str, ThreadMetadata | None]] | None = None
        self._asked: tuple[str, ...] = ()
        self._outage = False

    @property
    def looking_up(self) -> bool:
        return self._lookup is not None

    def get(
        self, session_ids: tuple[str, ...], *, now: float | None = None
    ) -> dict[str, ThreadMetadata | None]:
        now = time.monotonic() if now is None else now
        if self._lookup is not None and self._lookup.done():
            self._take(self._lookup.result(), now)
            self._lookup = None
        ids = tuple(sorted(set(session_ids)))
        self._threads = {sid: value for sid, value in self._threads.items() if sid in ids}
        self._checks = {sid: value for sid, value in self._checks.items() if sid in ids}
        if self._lookup is None and any(self._is_due(sid, now) for sid in ids):
            self._asked = ids
            worker = ThreadPoolExecutor(1, thread_name_prefix="codex-names")
            self._lookup = worker.submit(read_threads, ids)
            worker.shutdown(wait=False)
        return self._threads

    def _is_due(self, sid: str, now: float) -> bool:
        return sid not in self._checks or now >= self._checks[sid].due

    def _take(self, found: dict[str, ThreadMetadata | None], now: float) -> None:
        outage = any(sid not in found for sid in self._asked)
        if outage and not self._outage:
            logger.warning(
                "No answer from `codex app-server`: Codex sessions show without their chat names. "
                "Is codex in /opt/homebrew/bin or /usr/local/bin?"
            )
        self._outage = outage
        for sid in self._asked:
            thread = found.get(sid)
            if thread is not None:
                self._threads[sid] = thread
                self._checks[sid] = _Check(now + _KNOWN_SECONDS, _KNOWN_SECONDS)
                continue
            if sid not in found:
                self._threads.setdefault(sid, _UNANSWERED)
            elif sid not in self._threads or self._threads[sid] is _UNANSWERED:
                self._threads[sid] = None
            if self._is_due(sid, now):
                last = self._checks.get(sid)
                longest = _UNKNOWN_MAX_SECONDS if sid in found else _RETRY_MAX_SECONDS
                wait = min(last.wait * 2, longest) if last else _RETRY_FIRST_SECONDS
                self._checks[sid] = _Check(now + wait, wait)
