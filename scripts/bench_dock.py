"""Measure the side dock's CPU and memory across frame rates, sprite counts and characters.

Each cell launches the release dock against a fake tracker that serves a fixture board, samples
the dock and WindowServer with ``top -l``, and appends the means to ``bench/results.csv``.
Running a cell puts a dock on screen.

    uv run python scripts/bench_dock.py --dry-run
    uv run python scripts/bench_dock.py --fps 7 --sprites 3 --character mixed --seconds 30
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import shlex
import shutil
import socketserver
import statistics
import subprocess
import tempfile
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, override

from deckmate.tracker.board import BOARD_VERSION

FPS = (3, 5, 7, 10, 15)
SPRITES = (0, 1, 3, 6, 10)
CHARACTERS = ("kit", "miso", "mixed")

REPO = Path(__file__).resolve().parent.parent
RESULTS = REPO / "bench" / "results.csv"
DOCK = REPO / "dock" / ".build" / "release" / "deckmate-dock"
STYLE = REPO / "shared" / "style.json"

_MEM = re.compile(r"^([\d.]+)([BKMG])[+-]?$")
_MEGABYTES_PER_UNIT = {"B": 1 / 1024**2, "K": 1 / 1024, "M": 1.0, "G": 1024.0}
_COLUMNS = ["recorded_at", "commit", "fps", "sprites", "character", "process", "samples"]
_MEASURES = ["cpu_percent", "mem_mb"]
_CONTROL = ["control_cpu_percent", "control_cpu_stdev"]


@dataclass(frozen=True)
class Cell:
    fps: int
    sprites: int
    character: str


@dataclass(frozen=True)
class Sample:
    process: str
    cpu_percent: float
    mem_mb: float


def default_cells() -> list[Cell]:
    by_character = [Cell(7, 0, "kit"), *(Cell(7, 3, c) for c in CHARACTERS)]
    by_fps = [Cell(3, 3, "kit"), Cell(15, 3, "kit")]
    return by_character + by_fps


def plan_cells(fps: list[int], sprites: list[int], characters: list[str]) -> list[Cell]:
    return [Cell(f, n, c) for f in fps for n in sprites for c in characters]


def fixture_board(sprites: int, character: str, groups: int = 0) -> dict[str, Any]:
    now = time.time()
    sessions = []
    for index in range(sprites):
        codex = character == "miso" or (character == "mixed" and index % 2 == 1)
        sessions.append(
            {
                "id": f"codex-bench-{index}" if codex else f"bench-{index}",
                "label": f"bench {index}",
                "surface": "cli",
                "status": "working",
                "open": None,
                "started_at": now - sprites + index,
                "changed_at": now,
                "active_at": now,
                "said": None,
                "ask": None,
            }
        )
        if groups:
            sessions[-1].update(group=f"repo {index % groups}", parent=None)
    return {"version": BOARD_VERSION, "sessions": sessions}


@contextmanager
def fake_tracker(socket_path: Path, board: dict[str, Any]) -> Generator[None]:
    line = (json.dumps(board) + "\n").encode()

    class Lease(socketserver.BaseRequestHandler):
        @override
        def handle(self) -> None:
            received = b""
            while chunk := self.request.recv(4096):
                received += chunk
                if b"lease\n" in received:
                    self.request.sendall(line)
                    received = b""

    with socketserver.ThreadingUnixStreamServer(str(socket_path), Lease) as server:
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, args=(0.2,), daemon=True).start()
        try:
            yield
        finally:
            server.shutdown()
            socket_path.unlink(missing_ok=True)


def dock_command(
    dock_binary: Path, socket_path: Path, style_path: Path, assets_dir: Path
) -> list[str]:
    return [
        str(dock_binary),
        "--tracker-socket",
        str(socket_path),
        "--style",
        str(style_path),
        "--assets",
        str(assets_dir),
    ]


def write_style(base_style: Path, fps: int, out: Path) -> Path:
    style = json.loads(base_style.read_text())
    style["dock_fps"] = fps
    out.write_text(json.dumps(style, indent=2))
    return out


def parse_top(text: str, names: dict[int, str]) -> list[Sample]:
    samples = []
    reading = 0
    for line in text.splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "PID":
            reading += 1
            continue
        if reading < 2 or not parts[0].isdigit() or int(parts[0]) not in names:
            continue
        cpu, mem = parts[-2:]
        match = _MEM.match(mem)
        if match is None:
            continue
        megabytes = float(match[1]) * _MEGABYTES_PER_UNIT[match[2]]
        samples.append(Sample(names[int(parts[0])], float(cpu), megabytes))
    return samples


def append_results(
    path: Path, cell: Cell, samples: list[Sample], control: list[Sample], commit: str
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = _COLUMNS + _MEASURES + _CONTROL
    new = not path.exists()
    if not new and path.read_text().splitlines()[0] != ",".join(fields):
        raise SystemExit(f"{path} holds results in another layout; move it aside first")
    with path.open("a", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        if new:
            writer.writeheader()
        for process in sorted({s.process for s in samples}):
            mine = [s for s in samples if s.process == process]
            baseline = [s.cpu_percent for s in control if s.process == process]
            writer.writerow(
                {
                    "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "commit": commit,
                    "fps": cell.fps,
                    "sprites": cell.sprites,
                    "character": cell.character,
                    "process": process,
                    "samples": len(mine),
                    **{
                        m: round(statistics.fmean(getattr(s, m) for s in mine), 3)
                        for m in _MEASURES
                    },
                    "control_cpu_percent": round(statistics.fmean(baseline), 3)
                    if baseline
                    else "",
                    "control_cpu_stdev": round(statistics.pstdev(baseline), 3) if baseline else "",
                }
            )


def _sample(pids: dict[int, str], seconds: int) -> list[Sample]:
    flags = [arg for pid in pids for arg in ("-pid", str(pid))]
    stats = "pid,command,cpu,mem"
    command = ["top", "-l", str(seconds + 1), "-s", "1", "-stats", stats, *flags]
    top = subprocess.run(command, capture_output=True, text=True, check=True)
    return parse_top(top.stdout, pids)


def _run_cell(cell: Cell, args: argparse.Namespace, window_server: int, commit: str) -> None:
    control = _sample({window_server: "WindowServer"}, args.seconds)
    folder = Path(tempfile.mkdtemp(prefix="dmb-", dir="/tmp"))
    socket_path = folder / "tracker.sock"
    style = write_style(STYLE, cell.fps, folder / "style.json")
    try:
        with fake_tracker(socket_path, fixture_board(cell.sprites, cell.character, args.groups)):
            dock = subprocess.Popen(dock_command(args.dock, socket_path, style, args.assets))
            try:
                time.sleep(args.settle)
                if dock.poll() is not None:
                    raise SystemExit(f"the dock exited with {dock.returncode} during {cell}")
                samples = _sample(
                    {dock.pid: "deckmate-dock", window_server: "WindowServer"}, args.seconds
                )
            finally:
                dock.terminate()
                try:
                    dock.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    dock.kill()
                    dock.wait()
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    append_results(args.results, cell, samples, control, commit)


def _row_count(path: Path) -> int:
    if not path.exists():
        return 0
    with path.open(newline="") as handle:
        return sum(1 for _ in csv.DictReader(handle))


def table_lines(rows: list[dict[str, str]]) -> list[str]:
    lines = [
        f"{'fps':>4} {'sprites':>7} {'character':<9} {'process':<14} {'cpu%':>6} "
        f"{'vs ctl':>7} {'mem MB':>7}"
    ]
    for row in rows:
        cell = f"{row['fps']:>4} {row['sprites']:>7} {row['character']:<9} {row['process']:<14}"
        cpu, mem = float(row["cpu_percent"]), float(row["mem_mb"])
        line = f"{cell} {cpu:>6.2f}"
        if row["control_cpu_percent"]:
            effect = cpu - float(row["control_cpu_percent"])
            spread = float(row["control_cpu_stdev"])
            line += f" {effect:>+7.2f} {mem:>7.1f}"
            if spread > abs(effect):
                line += f"  ! control spread {spread:.1f} > effect {abs(effect):.1f}"
        else:
            line += f" {'':>7} {mem:>7.1f}"
        lines.append(line)
    return lines


def _print_table(path: Path, skip: int) -> None:
    with path.open(newline="") as handle:
        rows = list(csv.DictReader(handle))[skip:]
    print("\n".join(table_lines(rows)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--dry-run", action="store_true", help="print the cells, launch nothing")
    parser.add_argument("--fps", type=int, nargs="+")
    parser.add_argument("--sprites", type=int, nargs="+")
    parser.add_argument("--character", nargs="+", choices=CHARACTERS)
    parser.add_argument(
        "--seconds", type=int, default=20, help="sampling time per cell and control"
    )
    parser.add_argument("--settle", type=int, default=5, help="seconds before sampling starts")
    parser.add_argument(
        "--groups", type=int, default=0, help="deal every cell's sessions round this many groups"
    )
    parser.add_argument("--results", type=Path, default=RESULTS)
    parser.add_argument("--dock", type=Path, default=DOCK, help="the release dock binary")
    parser.add_argument("--assets", type=Path, default=REPO / "assets")
    args = parser.parse_args(argv)
    chosen = (args.fps, args.sprites, args.character)
    cells = (
        default_cells()
        if chosen == (None, None, None)
        else plan_cells(
            args.fps or list(FPS),
            args.sprites or list(SPRITES),
            args.character or list(CHARACTERS),
        )
    )

    if args.dry_run:
        placeholder = Path("/tmp/dmb-XXXX")
        for cell in cells:
            command = dock_command(
                args.dock,
                placeholder / "tracker.sock",
                placeholder / "style.json",
                args.assets,
            )
            name = f"fps={cell.fps} sprites={cell.sprites} character={cell.character}"
            print(f"{name}: {shlex.join(command)}")
        minutes = len(cells) * (2 * (args.seconds + 1) + args.settle) / 60
        print(f"{len(cells)} cells, about {minutes:.0f} minutes; results to {args.results}")
        return 0

    if not args.dock.exists():
        raise SystemExit(
            f"no dock at {args.dock}; build it with: cd dock && swift build -c release"
        )
    window_server = int(
        subprocess.run(
            ["pgrep", "-x", "WindowServer"], capture_output=True, text=True, check=True
        ).stdout.split()[0]
    )
    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=True,
    ).stdout.strip()
    earlier = _row_count(args.results)
    for index, cell in enumerate(cells, 1):
        print(f"[{index}/{len(cells)}] {cell}", flush=True)
        _run_cell(cell, args, window_server, commit)
    _print_table(args.results, earlier)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
