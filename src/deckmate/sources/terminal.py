from __future__ import annotations

import re
import subprocess
from functools import lru_cache

TERMINAL_TTY = re.compile(r"/dev/ttys[0-9]{3,5}")


def terminal_tty(pid: int, started_at: float) -> str | None:
    try:
        return _read_tty(pid, started_at)
    except (OSError, subprocess.SubprocessError):
        return None


@lru_cache(maxsize=64)
def _read_tty(pid: int, _started_at: float) -> str | None:
    found = subprocess.run(
        ["/bin/ps", "-o", "tty=", "-p", str(pid)],
        capture_output=True,
        text=True,
        timeout=2,
        check=False,
    )
    tty = f"/dev/{found.stdout.strip()}"
    return tty if TERMINAL_TTY.fullmatch(tty) else None
