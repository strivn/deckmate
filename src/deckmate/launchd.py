from __future__ import annotations

import ctypes
import errno
import logging
import os
import plistlib
import re
import socket
import subprocess
from pathlib import Path
from typing import Protocol

from deckmate.clock import REAL_CLOCK, Clock

logger = logging.getLogger(__name__)

_LIBSYSTEM = "/usr/lib/libSystem.B.dylib"


def activate_socket(name: str) -> list[socket.socket]:
    libsystem = ctypes.CDLL(_LIBSYSTEM)
    activate = libsystem.launch_activate_socket
    activate.argtypes = [
        ctypes.c_char_p,
        ctypes.POINTER(ctypes.POINTER(ctypes.c_int)),
        ctypes.POINTER(ctypes.c_size_t),
    ]
    activate.restype = ctypes.c_int
    libsystem.free.argtypes = [ctypes.c_void_p]
    libsystem.free.restype = None

    fds = ctypes.POINTER(ctypes.c_int)()
    count = ctypes.c_size_t(0)
    # An fd array from launchd is ours to free, on every path.
    error = activate(name.encode(), ctypes.byref(fds), ctypes.byref(count))
    try:
        if error == errno.ESRCH:
            logger.debug("launch_activate_socket(%r): not started by launchd", name)
            return []
        if error != 0:
            raise OSError(error, os.strerror(error))
        return [socket.socket(fileno=fds[i]) for i in range(count.value)]
    finally:
        if fds:
            libsystem.free(ctypes.cast(fds, ctypes.c_void_p))


def agents_dir() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def plist_path(folder: Path, label: str) -> Path:
    return folder / f"{label}.plist"


def agent_plist(label: str, arguments: list[str], log_path: Path, **keys: object) -> bytes:
    return plistlib.dumps(
        {
            "Label": label,
            "ProgramArguments": arguments,
            "StandardOutPath": str(log_path),
            "StandardErrorPath": str(log_path),
            **keys,
        }
    )


_BOOTOUT_TIMEOUT_S = 5.0
_BOOTOUT_POLL_S = 0.1

_PID_LINE = re.compile(r"^\tpid = \d+$", re.MULTILINE)


class Launchctl(Protocol):
    def bootstrap(self, plist_path: Path) -> None: ...

    def bootout(self, label: str) -> None: ...

    def is_loaded(self, label: str) -> bool: ...

    def is_running(self, label: str) -> bool: ...


class SubprocessLaunchctl:
    def __init__(self, *, clock: Clock = REAL_CLOCK) -> None:
        self._domain = f"gui/{os.getuid()}"
        self._clock = clock

    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=False)

    def bootstrap(self, plist_path: Path) -> None:
        result = self._run("bootstrap", self._domain, str(plist_path))
        if result.returncode == 0:
            return
        label = plistlib.loads(plist_path.read_bytes())["Label"]
        raise SystemExit(
            f"launchctl bootstrap {label} failed ({result.returncode}): {result.stderr.strip()}"
        )

    def bootout(self, label: str) -> None:
        result = self._run("bootout", f"{self._domain}/{label}")

        # Poll, not the exit code: 36 (EINPROGRESS) means teardown is under way.
        deadline = self._clock.monotonic() + _BOOTOUT_TIMEOUT_S
        while self.is_loaded(label):
            if self._clock.monotonic() >= deadline:
                raise SystemExit(
                    f"launchctl bootout {label}: still loaded after {_BOOTOUT_TIMEOUT_S:g} s "
                    f"(exit {result.returncode}): {result.stderr.strip()}"
                )
            self._clock.sleep(_BOOTOUT_POLL_S)

    def _print(self, label: str) -> subprocess.CompletedProcess[str]:
        return self._run("print", f"{self._domain}/{label}")

    def is_loaded(self, label: str) -> bool:
        return self._print(label).returncode == 0

    def is_running(self, label: str) -> bool:
        result = self._print(label)
        return result.returncode == 0 and _PID_LINE.search(result.stdout) is not None
