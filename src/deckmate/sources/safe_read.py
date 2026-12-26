from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

STATE_MAX_BYTES = 64 * 1024

RECORD_MAX_BYTES = 4 * 1024 * 1024


def read_regular(path: Path, max_bytes: int, *, only_mine: bool = False) -> bytes | None:
    try:
        # O_NOFOLLOW skips a link to /dev/zero, O_NONBLOCK never waits on a FIFO.
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode):
            return None
        if only_mine and not (_is_mine(opened) and _is_mine(path.parent.stat())):
            return None
        raw = os.read(fd, max_bytes + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    return raw if len(raw) <= max_bytes else None


def _is_mine(found: os.stat_result) -> bool:
    return found.st_uid == os.getuid() and not found.st_mode & (stat.S_IWGRP | stat.S_IWOTH)


def parse_json_object(raw: bytes) -> dict[str, Any] | None:
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None
