from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import wait
from contextlib import suppress
from pathlib import Path

import pytest

from deckmate.sources.agents import codex, codex_titles
from deckmate.sources.agents.codex_titles import MetadataCache, ThreadMetadata, read_threads
from hooks.codex import record_event

from ..plugin_machine import project_version


@pytest.fixture(scope="module")
def codex_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    bin_dir = tmp_path_factory.mktemp("codex-bin")
    script = bin_dir / "codex"
    server = bin_dir / "codex_server.py"
    script.write_text(
        f'#!/bin/sh\necho $$ > "$TITLE_REQUESTS.pid"\nexec {sys.executable} {server} "$@"\n'
    )
    server.write_text(
        "import json, os, signal, subprocess, sys, time\n"
        "for line in sys.stdin:\n"
        "    request = json.loads(line)\n"
        "    with open(os.environ['TITLE_REQUESTS'], 'a') as log:\n"
        "        log.write(line)\n"
        "    method = request['method']\n"
        "    if method == 'initialized':\n"
        "        continue\n"
        "    result = {}\n"
        "    if method == 'thread/read':\n"
        "        mode = os.environ.get('TITLE_MODE', '')\n"
        "        if mode == 'ignoreterm':\n"
        "            signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "        if mode in ('timeout', 'ignoreterm'):\n"
        "            time.sleep(10)\n"
        "        if mode == 'child':\n"
        '            child = \'echo $$ > "$TITLE_REQUESTS.child"; trap "" TERM; \'\n'
        "            child += 'exec /bin/sleep 10'\n"
        "            subprocess.Popen(['/bin/sh', '-c', child]).wait()\n"
        "        if mode == 'broken':\n"
        "            print('invalid json', flush=True)\n"
        "            continue\n"
        "        if mode == 'nested':\n"
        "            print('[' * 100_000 + ']' * 100_000, flush=True)\n"
        "            continue\n"
        "        sid = request['params']['threadId']\n"
        "        if sid in ('unavailable', 'broken'):\n"
        "            code = -32600 if sid == 'unavailable' else -32603\n"
        "            error = {'id': request['id'], 'error': {'code': code}}\n"
        "            print(json.dumps(error), flush=True)\n"
        "            continue\n"
        "        name = None if sid == 'untitled' else os.environ.get('TITLE_PREFIX', '') + sid\n"
        "        result = {'thread': {'id': sid, 'name': name, 'ephemeral': sid == 'temporary'}}\n"
        "        if sid == 'bad':\n"
        "            if mode == 'missing':\n"
        "                result['thread'].pop('ephemeral')\n"
        "            elif mode == 'wrong-id':\n"
        "                result['thread']['id'] = 'different'\n"
        "            else:\n"
        "                result['thread']['ephemeral'] = json.loads(mode)\n"
        "    print(json.dumps({'id': request['id'], 'result': result}), flush=True)\n"
        "    if method == 'initialize' and os.environ.get('TITLE_MODE') == 'blocked':\n"
        "        time.sleep(10)\n"
    )
    script.chmod(0o700)
    warm = bin_dir / "warm.jsonl"
    subprocess.run(
        [script], stdin=subprocess.DEVNULL, env={"TITLE_REQUESTS": str(warm)}, check=True
    )
    return bin_dir


@pytest.fixture
def fake_codex(codex_bin: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    requests = tmp_path / "requests.jsonl"
    monkeypatch.setenv("PATH", str(codex_bin))
    monkeypatch.setenv("TITLE_REQUESTS", str(requests))
    return requests


def test_batches_only_requested_thread_metadata(fake_codex: Path) -> None:
    assert read_threads(("first", "unavailable", "second", "untitled", "temporary")) == {
        "first": ThreadMetadata("first", False),
        "unavailable": None,
        "second": ThreadMetadata("second", False),
        "untitled": ThreadMetadata(None, False),
        "temporary": ThreadMetadata("temporary", True),
    }
    requests = [json.loads(line) for line in fake_codex.read_text().splitlines()]
    assert [request["method"] for request in requests] == [
        "initialize",
        "initialized",
        "thread/read",
        "thread/read",
        "thread/read",
        "thread/read",
        "thread/read",
    ]
    assert all(request["params"]["includeTurns"] is False for request in requests[2:])


def test_codex_is_told_the_version_in_pyproject(fake_codex: Path) -> None:
    read_threads(("first",))

    handshake = json.loads(fake_codex.read_text().splitlines()[0])
    assert handshake["params"]["clientInfo"]["version"] == project_version()


@pytest.mark.parametrize("mode", ["timeout", "broken", "nested", "ignoreterm"])
def test_failed_server_falls_back(
    fake_codex: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    monkeypatch.setenv("TITLE_MODE", mode)
    assert read_threads(("first",), timeout=0.2) == {}
    pid = int(Path(str(fake_codex) + ".pid").read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_missing_cli_falls_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(
        "deckmate.sources.agents.codex_titles.shutil.which", lambda *args, **kwargs: None
    )
    assert read_threads(("first",)) == {}


def test_stalled_launcher_child_is_stopped(
    fake_codex: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TITLE_MODE", "child")
    assert read_threads(("first",), timeout=0.3) == {}
    pid = int(Path(str(fake_codex) + ".child").read_text())
    try:
        state = subprocess.run(
            ["/bin/ps", "-p", str(pid), "-o", "stat="],
            capture_output=True,
            text=True,
            timeout=1,
        ).stdout.strip()
        assert not state or state.startswith("Z"), f"CLI child still running: {state}"
    finally:
        with suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)


def test_server_that_stops_reading_cannot_block_a_large_batch(
    fake_codex: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TITLE_MODE", "blocked")
    started = time.monotonic()
    assert read_threads(tuple(f"{i:032x}" for i in range(3000)), timeout=0.2) == {}
    assert time.monotonic() - started < 1.5


def _looked_up(cache: MetadataCache, *ids: str, now: float) -> dict[str, ThreadMetadata | None]:
    cache.get(ids, now=now)
    if cache._lookup is not None:
        wait([cache._lookup])
    return dict(cache.get(ids, now=now))


def test_cache_refreshes_titles_and_new_sessions(
    fake_codex: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = MetadataCache()
    assert _looked_up(cache, "first", now=0) == {"first": ThreadMetadata("first", False)}
    monkeypatch.setenv("TITLE_PREFIX", "Renamed: ")
    assert _looked_up(cache, "first", now=29) == {"first": ThreadMetadata("first", False)}
    assert _looked_up(cache, "first", now=30) == {"first": ThreadMetadata("Renamed: first", False)}
    assert _looked_up(cache, "second", now=31) == {
        "second": ThreadMetadata("Renamed: second", False)
    }


def test_empty_sessions_do_not_start_server(fake_codex: Path) -> None:
    assert _looked_up(MetadataCache(), now=0) == {}
    assert not fake_codex.exists()


class Codex:
    def __init__(self) -> None:
        self.known: dict[str, ThreadMetadata | None] = {}
        self.asked: list[tuple[str, ...]] = []

    def __call__(self, ids: tuple[str, ...]) -> dict[str, ThreadMetadata | None]:
        self.asked.append(ids)
        return {sid: thread for sid, thread in self.known.items() if sid in ids}


@pytest.fixture
def stand_in(monkeypatch: pytest.MonkeyPatch) -> Codex:
    stand_in = Codex()
    monkeypatch.setattr(codex_titles, "read_threads", stand_in)
    return stand_in


def test_an_answer_outlives_an_outage_until_a_new_one_comes(stand_in: Codex) -> None:
    cache = MetadataCache()
    stand_in.known = {"chat": ThreadMetadata("Chat", False)}
    _looked_up(cache, "chat", now=0)

    stand_in.known = {}
    assert _looked_up(cache, "chat", now=30) == {"chat": ThreadMetadata("Chat", False)}
    stand_in.known = {"chat": ThreadMetadata(None, True)}
    assert _looked_up(cache, "chat", now=90) == {"chat": ThreadMetadata(None, True)}


def test_cache_prunes_disappeared_sessions(stand_in: Codex) -> None:
    cache = MetadataCache()
    stand_in.known = {"old": ThreadMetadata(None, False)}
    _looked_up(cache, "old", now=0)
    assert cache.get((), now=1) == {}

    stand_in.known = {"old": None}
    assert _looked_up(cache, "old", now=2) == {"old": None}


def test_a_desktop_session_stays_when_codex_gives_no_answer(
    tmp_path: Path, stand_in: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TERM_PROGRAM", raising=False)
    monkeypatch.setattr(codex, "_metadata", cache := MetadataCache())
    ids = ("chat", "helper")
    for sid in ids:
        record_event({"session_id": sid, "hook_event_name": "Stop", "cwd": "/x/shop"}, tmp_path)

    def shown(now: float) -> set[str]:
        known = _looked_up(cache, *ids, now=now)
        with monkeypatch.context() as patch:
            patch.setattr(cache, "get", lambda _: known)
            return {s.label_id for s in codex.list_sessions(tmp_path)}

    assert shown(now=0) == {"chat", "lper"}
    stand_in.known = {"chat": ThreadMetadata("My chat", False), "helper": None}
    assert shown(now=5) == {"My chat"}
    stand_in.known = {}
    assert shown(now=35) == {"My chat"}


def test_an_untitled_chat_stays_when_codex_loses_it(stand_in: Codex) -> None:
    cache = MetadataCache()
    stand_in.known = {"chat": ThreadMetadata(None, False)}
    _looked_up(cache, "chat", now=0)
    stand_in.known = {"chat": None}
    assert _looked_up(cache, "chat", now=30) == {"chat": ThreadMetadata(None, False)}


def test_a_desktop_session_waits_for_its_first_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TERM_PROGRAM", raising=False)
    monkeypatch.setattr(codex._metadata, "get", lambda _: {})
    record_event({"session_id": "helper", "hook_event_name": "Stop"}, tmp_path)
    assert codex.list_sessions(tmp_path) == ()


def test_an_outage_is_logged_once(stand_in: Codex, caplog: pytest.LogCaptureFixture) -> None:
    cache = MetadataCache()
    for now in (0, 5, 15):
        _looked_up(cache, "chat", now=now)
    assert len(caplog.records) == 1

    stand_in.known = {"chat": None}
    _looked_up(cache, "chat", now=35)
    stand_in.known = {}
    _looked_up(cache, "chat", now=75)
    assert len(caplog.records) == 2


def test_every_live_thread_goes_in_one_lookup(stand_in: Codex) -> None:
    cache = MetadataCache()
    stand_in.known = {sid: ThreadMetadata(sid, False) for sid in ("a", "b", "c")}
    _looked_up(cache, "a", now=0)
    _looked_up(cache, "a", "b", now=10)
    _looked_up(cache, "a", "b", "c", now=20)

    for now in range(21, 80):
        _looked_up(cache, "a", "b", "c", now=now)
    assert stand_in.asked == [("a",), ("a", "b"), *[("a", "b", "c")] * 2]


def test_a_thread_without_an_answer_is_asked_for_less_and_less(stand_in: Codex) -> None:
    cache = MetadataCache()
    lookups = []
    for now in range(0, 1300):
        before = len(stand_in.asked)
        _looked_up(cache, "helper", now=now)
        lookups += [now] * (len(stand_in.asked) - before)

    assert lookups == [0, 5, 15, 35, 75, 155, 315, 615, 915, 1215]


def test_a_chat_codex_does_not_know_yet_shows_within_30_seconds(stand_in: Codex) -> None:
    cache = MetadataCache()
    stand_in.known = {"chat": None}
    for now in range(0, 400):
        _looked_up(cache, "chat", now=now)
    stand_in.known = {"chat": ThreadMetadata("Chat", False)}
    for now in range(400, 430):
        _looked_up(cache, "chat", now=now)
    found = _looked_up(cache, "chat", now=430)
    assert found == {"chat": ThreadMetadata("Chat", False)}


def test_an_outage_of_a_known_thread_slows_its_lookups_until_an_answer(stand_in: Codex) -> None:
    cache = MetadataCache()
    stand_in.known = {"chat": ThreadMetadata("Chat", False)}
    lookups = []
    for now in range(0, 300):
        if now == 1:
            stand_in.known = {}
        if now == 200:
            stand_in.known = {"chat": ThreadMetadata("Chat", False)}
        before = len(stand_in.asked)
        _looked_up(cache, "chat", now=now)
        lookups += [now] * (len(stand_in.asked) - before)

    assert lookups == [0, 30, 90, 210, 240, 270]


def test_another_threads_lookup_does_not_lengthen_a_wait(stand_in: Codex) -> None:
    cache = MetadataCache()
    _looked_up(cache, "helper", now=0)
    _looked_up(cache, "helper", "a", now=1)
    _looked_up(cache, "a", "b", "helper", now=2)
    stand_in.asked.clear()

    _looked_up(cache, "helper", now=4)
    assert stand_in.asked == []
    _looked_up(cache, "helper", now=5)
    assert stand_in.asked == [("helper",)]


def test_a_slow_lookup_holds_no_board(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    answer = threading.Event()
    asked: list[tuple[str, ...]] = []

    def slow(ids: tuple[str, ...]) -> dict[str, ThreadMetadata]:
        asked.append(ids)
        answer.wait(10)
        return {"chat": ThreadMetadata("My chat", False)}

    monkeypatch.setattr(codex_titles, "read_threads", slow)
    monkeypatch.setattr(codex, "_metadata", MetadataCache())
    monkeypatch.setenv("TERM_PROGRAM", "Apple_Terminal")
    record_event({"session_id": "chat", "hook_event_name": "Stop", "cwd": "/x/shop"}, tmp_path)
    try:
        labels = [s.label_id for _ in range(3) for s in codex.list_sessions(tmp_path)]
        assert labels == ["chat"] * 3
        assert len(asked) <= 1, "one lookup at a time"
        assert codex.recheck_seconds(tmp_path) == 0.2
    finally:
        answer.set()
    assert codex._metadata._lookup is not None
    wait([codex._metadata._lookup])

    assert [s.label_id for s in codex.list_sessions(tmp_path)] == ["My chat"]
    assert codex.recheck_seconds(tmp_path) == 5.0


@pytest.mark.parametrize("mode", ["missing", "null", "0", '"false"', "wrong-id"])
def test_a_reply_that_cannot_be_read_is_no_answer(
    fake_codex: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    monkeypatch.setenv("TITLE_MODE", mode)
    assert read_threads(("bad", "real")) == {
        "real": ThreadMetadata("real", False),
    }


def test_an_error_inside_codex_is_no_answer(fake_codex: Path) -> None:
    assert read_threads(("broken", "real")) == {"real": ThreadMetadata("real", False)}
