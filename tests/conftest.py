from __future__ import annotations

import io
import json
import platform
import plistlib
import shutil
import signal
import stat
import struct
import subprocess
import tempfile
import threading
import zlib
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from PIL import Image, ImageDraw
from StreamDeck.Transport.Transport import TransportError

from deckmate import cli, identity
from deckmate.clock import Clock
from deckmate.deck import character_keys, home, main, style
from deckmate.deck.keys import KeyOrder, State
from deckmate.install import claude as claude_install
from deckmate.install import installer
from deckmate.sources import dismissed
from deckmate.sources.agents import codex
from deckmate.sources.session import AgentSession
from deckmate.state import (
    KEY_COUNT,
    Agent,
    AgentState,
    AttentionReason,
    Status,
    Surface,
)
from deckmate.tracker.board import BoardEntry

from .plugin_machine import Plugin

if TYPE_CHECKING:
    from StreamDeck.DeviceManager import DeviceManager as _ManagerType
    from StreamDeck.Devices.StreamDeck import StreamDeck as _DeckType
else:
    _DeckType = _ManagerType = object

_MINI_FORMAT = {
    "size": (80, 80),
    "format": "BMP",
    "rotation": 90,
    "flip": (False, True),
}


class FakeMini(_DeckType):
    def __init__(self) -> None:
        self.opened = False
        self.closed = False
        self.reset_count = 0
        self.brightness: float | None = None
        self.poll_hz: int | None = None
        self.callback: object = None
        self._connected = True

    def key_count(self) -> int:
        return 6

    def key_image_format(self) -> dict[str, Any]:
        return dict(_MINI_FORMAT)

    def deck_type(self) -> str:
        return "Stream Deck Mini"

    def open(self) -> None:
        self.opened = True

    def close(self) -> None:
        self.closed = True

    def reset(self) -> None:
        self.reset_count += 1

    def set_brightness(self, percent: float) -> None:
        self.brightness = percent

    def set_poll_frequency(self, hz: int) -> None:
        self.poll_hz = hz

    def set_key_callback(self, callback: object) -> None:
        self.callback = callback

    def connected(self) -> bool:
        return self._connected

    def set_key_image(self, key: int, image: bytes) -> None:
        if not self._connected:
            raise TransportError("Failed to write out report (-1)")

    def __enter__(self) -> None:
        return None

    def __exit__(self, type: object, value: object, traceback: object) -> None:
        return None


class FakeDeviceManager(_ManagerType):
    def __init__(self, enumerate_results: list[list[FakeMini]]) -> None:
        self._results = list(enumerate_results)

    def enumerate(self) -> list[_DeckType]:
        return [*self._results.pop(0)] if self._results else []


@pytest.fixture
def deck() -> FakeMini:
    return FakeMini()


def dismiss_codex(
    session_id: str,
    state: AgentState,
    reason: AttentionReason | None,
    state_dir: Path,
    expected_changed_at: float | None = None,
) -> bool:
    target = codex.dismissal(session_id, state_dir)
    return dismissed.dismiss(target, state, reason, expected_changed_at)


def make_session(sid: str = "s1", **overrides: object) -> AgentSession:
    fields: dict[str, object] = {
        "agent": Agent.CLAUDE,
        "session_id": sid,
        "pid": 1,
        "surface": Surface.CLI,
        "label_id": sid,
        "state": AgentState.IDLE,
        "last_active": 1.0,
    }
    fields.update(overrides)
    return AgentSession(**fields)  # type: ignore[arg-type]


def make_entry(sid: str = "s1", **overrides: object) -> BoardEntry:
    fields: dict[str, object] = {
        "session_id": sid,
        "label_id": sid,
        "surface": Surface.CLI,
        "status": Status.IDLE,
        "changed_at": None,
        "active_at": 1.0,
        "open": None,
    }
    fields.update(overrides)
    return BoardEntry(**fields)  # type: ignore[arg-type]


def on_keys(*entries: BoardEntry) -> tuple[BoardEntry | None, ...]:
    return entries + (None,) * (KEY_COUNT - len(entries))


def pose_frame() -> Image.Image:
    frame = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
    ImageDraw.Draw(frame).rectangle((40, 40, 51, 51), fill="#c47")
    return frame


def seed_frames(asset_dir: Path, frames: dict[str, list[Image.Image]]) -> None:
    frames_dir = asset_dir / "frames"
    for stem, images in frames.items():
        (frames_dir / stem).mkdir(parents=True, exist_ok=True)
        for i, image in enumerate(images):
            image.save(frames_dir / stem / f"frame_{i:02d}.png")
    (frames_dir / "frames.json").write_text(
        json.dumps({stem: len(images) for stem, images in frames.items()})
    )


def _png(size: tuple[int, int], *chunks: tuple[bytes, bytes]) -> bytes:
    header = struct.pack(">IIBBBBB", *size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + b"".join(
        struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
        for name, data in ((b"IHDR", header), *chunks)
    )


def _encoded(size: tuple[int, int], file_format: str) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, "red").save(out, file_format)
    return out.getvalue()


BROKEN_PICTURES = {
    "not a picture": b"not a png",
    "cut off": _encoded((80, 80), "PNG")[:-60],
    "short header": b"\x89PNG\r\n\x1a\n\0\0\0\4IHDR\0\0\0\1"
    + struct.pack(">I", zlib.crc32(b"IHDR\0\0\0\1")),
    "damaged chunk": _png((80, 80), (b"IDAT", zlib.compress(b"\0")), (b"\x81\xb9\xfc{", b"")),
    "billions of pixels": _png((100_000, 100_000), (b"IDAT", zlib.compress(b"\0"))),
    "too wide": _encoded((2049, 1), "PNG"),
    "damaged colour profile": _encoded((80, 80), "PNG")[:-12]
    + _png((80, 80), (b"iCCP", b""), (b"IEND", b""))[33:],
    "a GIF": _encoded((80, 80), "GIF"),
}


def hex_rgb(colour: str) -> tuple[int, int, int]:
    assert len(colour) == 7 and colour[0] == "#", f"not a #RRGGBB colour: {colour!r}"
    return (int(colour[1:3], 16), int(colour[3:5], 16), int(colour[5:7], 16))


def real_style_json() -> dict[str, Any]:
    style_file = Path(__file__).resolve().parents[1] / "shared" / "style.json"
    data: dict[str, Any] = json.loads(style_file.read_text())
    return data


def write_style(
    directory: Path,
    *,
    poses: dict[str, dict[str, str]] | None = None,
    deck_colours: dict[str, str] | None = None,
    marquee_gap: int | None = None,
) -> Path:
    data = real_style_json()
    for character, by_status in (poses or {}).items():
        data["poses"][character].update(by_status)
    data["colours"]["deck"].update(deck_colours or {})
    if marquee_gap is not None:
        data["marquee_gap"] = marquee_gap
    path = directory / "style.json"
    path.write_text(json.dumps(data))
    return path


def reset_style_caches() -> None:
    style.resolve_style.cache_clear()
    character_keys.cache_clear()


@pytest.fixture(autouse=True)
def user_characters(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    folder = tmp_path / "user-characters"
    monkeypatch.setattr(style, "USER_STYLE_PATH", folder / "style.json")
    monkeypatch.setattr(character_keys, "_USER_CHARACTERS_DIR", folder)
    reset_style_caches()
    yield folder
    reset_style_caches()


@pytest.fixture
def use_style() -> Iterator[Callable[[Path], None]]:
    with pytest.MonkeyPatch.context() as patch:

        def point_at(path: Path) -> None:
            patch.setattr(style, "STYLE_PATH", path)
            reset_style_caches()

        yield point_at
    reset_style_caches()


@dataclass
class DaemonStart:
    returned: object = None
    device_managers: int = 0
    acquires: int = 0
    signals: list[int] = field(default_factory=list)


def one_mini() -> int:
    return 1


def start_daemon(monkeypatch: pytest.MonkeyPatch, *, home: bool = False) -> DaemonStart:
    started = DaemonStart()

    class _RecordedDeviceManager:
        def __init__(self) -> None:
            started.device_managers += 1

    def _recorded_acquire(_dm: object, _stop: object) -> None:
        started.acquires += 1

    def _recorded_signal(signum: int, _handler: object) -> None:
        started.signals.append(signum)

    monkeypatch.setattr(main, "DeviceManager", _RecordedDeviceManager)
    monkeypatch.setattr(main, "_acquire", _recorded_acquire)
    monkeypatch.setattr(signal, "signal", _recorded_signal)
    started.returned = main.main(home=home)
    return started


@dataclass
class RenderLog:
    colours: list[tuple[int, int, int]] = field(default_factory=list)
    stems: list[str] = field(default_factory=list)
    paths: list[Path] = field(default_factory=list)

    def note_path(self, path: Path) -> None:
        frames = path.parent.parent
        roots = {Path(character_keys._ASSETS_DIR), Path(character_keys._USER_CHARACTERS_DIR)}
        if frames.name == "frames" and frames.parent.parent in roots:
            self.stems.append(path.parent.name)
            self.paths.append(path)


def record_render(monkeypatch: pytest.MonkeyPatch) -> RenderLog:
    from deckmate.deck import render

    log = RenderLog()
    real_ring, real_open = render.apply_ring, Image.open

    def ring(img: Any, color: tuple[int, int, int], *args: Any, **kwargs: Any) -> Any:
        log.colours.append(tuple(color))
        return real_ring(img, color, *args, **kwargs)

    def open_image(fp: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(fp, str | Path):
            log.note_path(Path(fp))
        return real_open(fp, *args, **kwargs)

    monkeypatch.setattr(render, "apply_ring", ring)
    monkeypatch.setattr(character_keys, "apply_ring", ring, raising=False)
    monkeypatch.setattr(Image, "open", open_image)
    character_keys.cache_clear()
    return log


DOCK_LAUNCHD_LABEL = "com.strivn.deckmate.dock"


@dataclass
class FakeLaunchctl:
    socket_dir: Path
    launch_agents_dir: Path | None = None
    calls: list[tuple[str, str]] = field(default_factory=list)
    loaded: set[str] = field(default_factory=set)
    running: set[str] = field(default_factory=set)
    load_count: Counter[str] = field(default_factory=Counter)
    socket_dir_mode_at_load: dict[str, int | None] = field(default_factory=dict)
    bootstrapped_while_loaded: list[str] = field(default_factory=list)
    plist_at_bootout: dict[str, bytes | None] = field(default_factory=dict)
    stuck: set[str] = field(default_factory=set)

    def bootstrap(self, plist_path: Path) -> None:
        label = plistlib.loads(plist_path.read_bytes())["Label"]
        self.calls.append(("bootstrap", label))
        self.socket_dir_mode_at_load[label] = (
            stat.S_IMODE(self.socket_dir.stat().st_mode) if self.socket_dir.is_dir() else None
        )
        if label in self.loaded:
            self.bootstrapped_while_loaded.append(label)
            return
        self.loaded.add(label)
        self.load_count[label] += 1

    def bootout(self, label: str) -> None:
        self.calls.append(("bootout", label))
        if self.launch_agents_dir is not None:
            plist_path = self.launch_agents_dir / f"{label}.plist"
            self.plist_at_bootout[label] = plist_path.read_bytes() if plist_path.exists() else None
        if label in self.stuck:
            raise SystemExit(f"{label} is still loaded 5 s after launchctl bootout")
        self.loaded.discard(label)
        self.running.discard(label)

    def is_loaded(self, label: str) -> bool:
        return label in self.loaded

    def is_running(self, label: str) -> bool:
        return label in self.running


@dataclass
class FakeBuildDock:
    calls: list[Path] = field(default_factory=list)

    def __call__(self, repo_dir: Path) -> None:
        self.calls.append(repo_dir)


@dataclass
class FakeExtractIcons:
    calls: int = 0

    def __call__(self, _layout: cli.Layout) -> None:
        self.calls += 1


@dataclass
class FakeQueryStatus:
    clients: int | None
    calls: list[Path] = field(default_factory=list)

    def __call__(self, socket_path: Path) -> int | None:
        self.calls.append(socket_path)
        return self.clients


def agents_in(launch_agents_dir: Path) -> dict[str, dict[str, Any]]:
    agents: dict[str, dict[str, Any]] = {}
    for plist_path in launch_agents_dir.glob("*.plist"):
        plist = plistlib.loads(plist_path.read_bytes())
        agents[plist["Label"]] = plist
    return agents


def call_index(launchctl: FakeLaunchctl, verb: str, label: str) -> int:
    positions = [i for i, call in enumerate(launchctl.calls) if call == (verb, label)]
    assert len(positions) == 1, f"expected one {verb} {label}, got calls {launchctl.calls}"
    return positions[0]


OLD_MARKER = "DeckmateTestOlderAgent"


def mark_agent_as_older(layout: cli.Layout, label: str) -> None:
    plist_path = layout.launch_agents_dir / f"{label}.plist"
    plist = plistlib.loads(plist_path.read_bytes())
    plist[OLD_MARKER] = True
    plist_path.write_bytes(plistlib.dumps(plist))


def socket_path_of_length(socket_root: Path, length: int) -> Path:
    padding = length - len(str(socket_root / "tracker.sock").encode()) - 1
    assert padding > 0, "socket_root is too long for the requested length"
    path = socket_root / ("d" * padding) / "tracker.sock"
    assert len(str(path).encode()) == length
    return path


@pytest.fixture
def socket_root() -> Iterator[Path]:
    root = Path(tempfile.mkdtemp(dir="/tmp"))
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def layout(tmp_path: Path, socket_root: Path) -> cli.Layout:
    repo_dir = tmp_path / "repo"
    (repo_dir / "assets").mkdir(parents=True)
    (repo_dir / ".venv" / "bin").mkdir(parents=True)
    for name in ("deckmate-tracker", "deckmate"):
        script = repo_dir / ".venv" / "bin" / name
        script.write_text("#!/bin/sh\n")
        script.chmod(0o755)
    launch_agents_dir = tmp_path / "LaunchAgents"
    launch_agents_dir.mkdir()
    return cli.Layout(
        repo_dir=repo_dir,
        launch_agents_dir=launch_agents_dir,
        lease_socket_path=socket_root / "sub" / "tracker.sock",
    )


@pytest.fixture
def launchctl(layout: cli.Layout) -> FakeLaunchctl:
    return FakeLaunchctl(
        socket_dir=layout.lease_socket_path.parent, launch_agents_dir=layout.launch_agents_dir
    )


@pytest.fixture
def build_dock() -> FakeBuildDock:
    return FakeBuildDock()


@pytest.fixture
def extract_icons() -> FakeExtractIcons:
    return FakeExtractIcons()


PRINT_LISTED = "gui/501/{label} = {{\n\tactive count = 0\n\tstate = not running\n}}\n"
PRINT_NOT_LISTED = 'Bad request.\nCould not find service "{label}" in domain for user gui: 501\n'
BOOTOUT_IN_PROGRESS = (36, "Boot-out failed: 36: Operation now in progress\n")
BOOTOUT_NO_SUCH_PROCESS = (3, "Boot-out failed: 3: No such process\n")

_RUNAWAY_CALLS = 10_000

_CLOCK_START = 1000.0

TEST_AGENT = "com.strivn.deckmate.test-agent"


@dataclass
class FakeSource:
    list_sessions: Callable[[], tuple[AgentSession, ...]] = tuple
    WATCH_DIRS: tuple[Path, ...] = ()
    recheck_seconds: Callable[[], float | None] = lambda: None
    dismiss: Callable[..., bool] = lambda *_: True
    restore: Callable[[], None] = lambda: None


class FakeClock(Clock):
    def __init__(self, *, waits_advance: bool = False) -> None:
        self._waits_advance = waits_advance
        self.waited: list[float] = []
        self._now = _CLOCK_START
        self._cond = threading.Condition()
        self._calls: list[tuple[float, int, Callable[[], None]]] = []
        self._order = 0
        self._waits: list[float] = []

    def monotonic(self) -> float:
        with self._cond:
            return self._now

    def elapsed(self) -> float:
        return self.monotonic() - _CLOCK_START

    def sleep(self, seconds: float) -> None:
        self.advance(seconds)

    def wait(self, event: threading.Event, seconds: float) -> bool:
        self.waited.append(seconds)
        if self._waits_advance:
            if not event.is_set():
                self.advance(seconds)
            return event.is_set()
        with self._cond:
            deadline = self._now + seconds
            self._waits.append(deadline)
            try:
                while not event.is_set() and self._now < deadline:
                    self._cond.wait(0.005)
            finally:
                self._waits.remove(deadline)
        return event.is_set()

    def call_later(self, seconds: float, fn: Callable[[], None]) -> Callable[[], None]:
        with self._cond:
            self._order += 1
            call = (self._now + seconds, self._order, fn)
            self._calls.append(call)

        def cancel() -> None:
            with self._cond:
                if call in self._calls:
                    self._calls.remove(call)

        return cancel

    def advance(self, seconds: float) -> None:
        with self._cond:
            self._now += seconds
            due = sorted(c for c in self._calls if c[0] <= self._now)
            for call in due:
                self._calls.remove(call)
            self._cond.notify_all()
        for _, _, fn in due:
            fn()

    def parked(self) -> int:
        with self._cond:
            return sum(deadline > self._now for deadline in self._waits)


@dataclass
class ScriptedLaunchctl:
    label: str
    loaded: bool = True
    listed_polls: int | None = 0
    bootout_answer: tuple[int, str] = (0, "")
    bootstrap_answer: tuple[int, str] = (0, "")
    verbs: list[str] = field(default_factory=list)
    booted_out: bool = False
    prints_after_bootout: int = 0

    def _listed_now(self) -> bool:
        if not self.loaded:
            return False
        if not self.booted_out or self.listed_polls is None:
            return True
        return self.prints_after_bootout < self.listed_polls

    def __call__(self, command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        assert command[0] == "launchctl", f"unexpected command {command}"
        verb = command[1]
        self.verbs.append(verb)
        assert len(self.verbs) < _RUNAWAY_CALLS, "launchctl was polled without end"

        if verb in ("print", "bootout"):
            assert command[2].endswith(f"/{self.label}"), f"unexpected agent in {command}"

        if verb == "print":
            listed = self._listed_now()
            if self.booted_out:
                self.prints_after_bootout += 1
            if listed:
                stdout = PRINT_LISTED.format(label=self.label)
                return subprocess.CompletedProcess(command, 0, stdout, "")
            stderr = PRINT_NOT_LISTED.format(label=self.label)
            return subprocess.CompletedProcess(command, 113, "", stderr)

        if verb == "bootout":
            code, stderr = self.bootout_answer if self._listed_now() else BOOTOUT_NO_SUCH_PROCESS
            self.booted_out = True
            return subprocess.CompletedProcess(command, code, "", stderr)

        if verb == "bootstrap":
            code, stderr = self.bootstrap_answer
            return subprocess.CompletedProcess(command, code, "", stderr)

        raise AssertionError(f"unexpected launchctl verb in {command}")

    def prints_since_first_bootout(self) -> int:
        assert "bootout" in self.verbs, f"no bootout in {self.verbs}"
        return self.verbs[self.verbs.index("bootout") :].count("print")


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def _reset_state() -> None:
    main._state = State()
    main._key_order = KeyOrder()
    main._current_session_stop = None


def write_transcript(projects: Path, cwd: str, sid: str, *events: Mapping[str, object]) -> None:
    slug = "".join(c if c.isalnum() else "-" for c in cwd)
    project_dir = projects / slug
    project_dir.mkdir(parents=True, exist_ok=True)
    body = "\n".join(json.dumps(e) for e in events)
    (project_dir / f"{sid}.jsonl").write_text(body + "\n" if body else "")


def scripted_launchctl(
    monkeypatch: pytest.MonkeyPatch, label: str = TEST_AGENT, **script: Any
) -> ScriptedLaunchctl:
    fake = ScriptedLaunchctl(label=label, **script)
    monkeypatch.setattr(subprocess, "run", fake)
    return fake


def agent_plist(directory: Path, label: str = TEST_AGENT) -> Path:
    path = directory / f"{label}.plist"
    path.write_bytes(plistlib.dumps({"Label": label, "ProgramArguments": ["/usr/bin/true"]}))
    return path


@pytest.fixture(autouse=True)
def home_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    path = tmp_path / "home.json"
    monkeypatch.setattr(identity, "HOME_LAYOUT_PATH", path)
    home.layout.cache_clear()
    yield path
    home.layout.cache_clear()


REAL_STATE_ROOT = identity.STATE_ROOT
REAL_LEGACY_TMP_PATHS = identity.LEGACY_TMP_PATHS


@pytest.fixture(autouse=True)
def private_dirs_in_tmp(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(identity, "STATE_ROOT", tmp_path / "private" / "state")
    monkeypatch.setattr(identity, "LOG_DIR", tmp_path / "private" / "logs")
    legacy = tmp_path / "private" / "legacy"
    monkeypatch.setattr(identity, "LEGACY_TMP_PATHS", (legacy / "deckmate", legacy / "deck.log"))


@pytest.fixture
def real_state_root(monkeypatch: pytest.MonkeyPatch, private_dirs_in_tmp: None) -> None:
    monkeypatch.setattr(identity, "STATE_ROOT", REAL_STATE_ROOT)


@pytest.fixture
def sandbox(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, socket_root: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(identity, "LOG_PATH", tmp_path / "deckmate.log")
    monkeypatch.setattr(identity, "DOCK_LOG_PATH", tmp_path / "deckmate.dock.log")
    monkeypatch.setattr(identity, "TRACKER_LOG_PATH", tmp_path / "deckmate.tracker.log")
    monkeypatch.setattr(identity, "STATE_ROOT", tmp_path / "deck")
    # Under a short folder: an AF_UNIX path is limited to 104 bytes.
    monkeypatch.setattr(identity, "LEASE_SOCKET_PATH", socket_root / "app" / "tracker.sock")

    monkeypatch.setattr(platform, "mac_ver", lambda: ("26.0", ("", "", ""), ""))
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(installer, "_launchctl", lambda *args: None)
    real_run = subprocess.run

    def refuse_launchctl(command: Any, *args: Any, **kwargs: Any) -> Any:
        assert not (isinstance(command, list) and command[:1] == ["launchctl"]), (
            f"a test reached the real launchctl: {command}"
        )
        return real_run(command, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", refuse_launchctl)
    monkeypatch.setattr(claude_install, "claude_has_interrupt", lambda: False)
    return home


@pytest.fixture
def install_launchctl(sandbox: Path) -> FakeLaunchctl:
    return FakeLaunchctl(
        socket_dir=identity.LEASE_SOCKET_PATH.parent,
        launch_agents_dir=sandbox / "Library" / "LaunchAgents",
    )


@pytest.fixture
def ctx() -> Iterator[Plugin]:
    scratch = Path(tempfile.mkdtemp(dir="/tmp")).resolve()
    (scratch / "home").mkdir()
    yield Plugin(scratch=scratch)
    shutil.rmtree(scratch, ignore_errors=True)
