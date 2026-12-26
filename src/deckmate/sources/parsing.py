from __future__ import annotations

import ctypes
import enum
import math
import os
import re
import struct


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False
    return True


# sysctl KERN_PROC_PID: a 648-byte kinfo_proc that begins with the start time.
_PROCESS_BY_PID = (1, 14, 1)
_KINFO_PROC_BYTES = 648


def process_start(pid: int) -> float | None:
    name = (ctypes.c_int * 4)(*_PROCESS_BY_PID, pid)
    info = ctypes.create_string_buffer(_KINFO_PROC_BYTES)
    size = ctypes.c_size_t(_KINFO_PROC_BYTES)
    failed = ctypes.CDLL(None).sysctl(name, 4, info, ctypes.byref(size), None, ctypes.c_size_t(0))
    if failed or size.value != _KINFO_PROC_BYTES:
        return None
    seconds, microseconds = struct.unpack_from("=qi", info.raw)
    return float(seconds + microseconds / 1e6)


def enum_value[E: enum.Enum](kind: type[E], value: object) -> E | None:
    try:
        return kind(value)
    except ValueError:
        return None


def nonempty_str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def finite_float(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return 0.0
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return 0.0
    return number if math.isfinite(number) else 0.0


# The first character is no "-", so a bundle id is never read as an option.
_BUNDLE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,254}")


def bundle_id(value: object) -> str | None:
    return value if isinstance(value, str) and _BUNDLE_ID.fullmatch(value) else None


_UNSEEN = re.compile(
    "[\x00-\x08\x0e-\x1b\x7f-\x84\x86-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u206f]"
)


def clean_text(text: str, limit: int) -> str:
    whole = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    line = " ".join(_UNSEEN.sub("", whole).split())
    return line if len(line) <= limit else line[: limit - 1] + "…"
