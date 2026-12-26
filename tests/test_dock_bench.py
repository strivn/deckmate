from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

import pytest

from scripts.bench_dock import (
    CHARACTERS,
    FPS,
    SPRITES,
    Cell,
    Sample,
    dock_command,
    fake_tracker,
    parse_top,
    plan_cells,
    write_style,
)

_TOP = """\
Processes: 590 total, 13 running, 577 sleeping, 4657 threads
2026/10/27 23:46:40
CPU usage: 64.0% user, 28.6% sys, 7.93% idle

PID    COMMAND      %CPU MEM
14629  deckmate-doc 0.0  1616K
449    WindowServer 0.0  523M
Processes: 594 total, 8 running, 586 sleeping, 4617 threads
2026/10/27 23:46:41
CPU usage: 62.86% user, 25.51% sys, 11.61% idle

PID    COMMAND      %CPU MEM
449    WindowServer 40.0 532M+
14629  deckmate-doc 1.5  33M-
"""


def test_the_full_matrix_has_every_cell_once() -> None:
    cells = plan_cells(list(FPS), list(SPRITES), list(CHARACTERS))
    assert len(cells) == 5 * 5 * 3
    assert len(set(cells)) == len(cells)
    assert cells[0] == Cell(3, 0, "kit")
    assert cells[-1] == Cell(15, 10, "mixed")


def test_top_parsing_drops_the_first_reading() -> None:
    samples = parse_top(_TOP, {449: "WindowServer", 14629: "deckmate-dock"})
    assert samples == [
        Sample("WindowServer", 40.0, 532.0),
        Sample("deckmate-dock", 1.5, 33.0),
    ]


@pytest.mark.parametrize(
    ("mem", "megabytes"), [("1616K", 1616 / 1024), ("33M-", 33.0), ("1.5G", 1536.0), ("512B", 0.0)]
)
def test_top_memory_units(mem: str, megabytes: float) -> None:
    text = f"PID COMMAND %CPU MEM\n1 x 0 0K\nPID COMMAND %CPU MEM\n1 x 2.0 {mem}\n"
    [sample] = parse_top(text, {1: "x"})
    assert sample.mem_mb == pytest.approx(megabytes, abs=0.001)


def test_the_style_file_gets_the_cells_frame_rate(tmp_path: Path) -> None:
    base = Path(__file__).resolve().parent.parent / "shared" / "style.json"
    out = write_style(base, 15, tmp_path / "style.json")
    written = json.loads(out.read_text())
    assert written["dock_fps"] == 15
    assert {k: v for k, v in written.items() if k != "dock_fps"} == {
        k: v for k, v in json.loads(base.read_text()).items() if k != "dock_fps"
    }


def test_the_dock_command_names_socket_style_and_assets() -> None:
    command = dock_command(
        Path("/d/deckmate-dock"), Path("/t/s.sock"), Path("/t/st.json"), Path("/a")
    )
    assert command[0] == "/d/deckmate-dock"
    assert command[command.index("--tracker-socket") + 1] == "/t/s.sock"
    assert command[command.index("--style") + 1] == "/t/st.json"
    assert command[command.index("--assets") + 1] == "/a"


def test_the_fake_tracker_answers_every_lease_while_it_holds_the_others(socket_root: Path) -> None:
    socket_path = socket_root / "tracker.sock"
    board = {"version": 1, "sessions": [{"id": "s1"}]}
    tracker = fake_tracker(socket_path, board)
    with socket.socket(socket.AF_UNIX) as first, socket.socket(socket.AF_UNIX) as second:
        tracker.__enter__()
        try:
            for client in (first, second):
                client.settimeout(5)
                client.connect(str(socket_path))
                client.sendall(b"lea")
                time.sleep(0.2)
                client.sendall(b"se\n")
                assert json.loads(client.makefile("rb").readline()) == board
            first.sendall(b"lease\n")
            assert json.loads(first.makefile("rb").readline()) == board
        finally:
            leaving = threading.Thread(target=tracker.__exit__, args=(None, None, None))
            leaving.daemon = True
            leaving.start()
            leaving.join(5)
        assert not leaving.is_alive()
        assert not socket_path.exists()
