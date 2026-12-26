from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import pytest

from deckmate.sources.safe_read import parse_json_object, read_regular

_CAP = 64


def _symlink_to_regular(path: Path) -> None:
    target = path.parent / "target.json"
    target.write_bytes(b"{}")
    path.symlink_to(target)


_UNSAFE_PATHS: dict[str, Callable[[Path], object]] = {
    "symlink_to_regular": _symlink_to_regular,
    "symlink_to_dev_zero": lambda path: path.symlink_to("/dev/zero"),
    "fifo": os.mkfifo,
    "directory": Path.mkdir,
    "missing": lambda path: None,
    "oversized": lambda path: path.write_bytes(b"x" * (_CAP + 1)),
}


@pytest.mark.parametrize(
    "case",
    ["symlink_to_regular", "symlink_to_dev_zero", "fifo", "directory", "missing", "oversized"],
)
def test_read_regular_refuses(case: str, tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    _UNSAFE_PATHS[case](path)

    assert read_regular(path, _CAP) is None


def test_read_regular_reads_a_file_at_the_cap(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_bytes(b"x" * _CAP)

    assert read_regular(path, _CAP) == b"x" * _CAP


@pytest.mark.parametrize(
    ("file_mode", "folder_mode", "read"),
    [
        (0o600, 0o700, True),
        (0o644, 0o755, True),
        (0o620, 0o700, False),
        (0o602, 0o700, False),
        (0o600, 0o770, False),
        (0o600, 0o703, False),
    ],
)
def test_only_mine_refuses_what_another_account_can_write(
    tmp_path: Path, file_mode: int, folder_mode: int, read: bool
) -> None:
    folder = tmp_path / "folder"
    folder.mkdir()
    path = folder / "home.json"
    path.write_bytes(b"{}")
    path.chmod(file_mode)
    folder.chmod(folder_mode)

    assert read_regular(path, _CAP, only_mine=True) == (b"{}" if read else None)
    assert read_regular(path, _CAP) == b"{}"


def test_only_mine_refuses_a_file_of_another_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "home.json"
    path.write_bytes(b"{}")
    path.chmod(0o600)
    monkeypatch.setattr(os, "getuid", lambda: path.stat().st_uid + 1)

    assert read_regular(path, _CAP, only_mine=True) is None


@pytest.mark.parametrize("raw", [b"[" * 100_000, b"\xff\xfe", b"[]", b"1", b"null", b"{", b""])
def test_parse_json_object_refuses(raw: bytes) -> None:
    assert parse_json_object(raw) is None
