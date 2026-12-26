from __future__ import annotations

import inspect
import json
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from deckmate.sources.agents import claude as sessions
from deckmate.sources.agents.claude import list_sessions
from deckmate.sources.session import AgentSession
from deckmate.state import Agent, AgentState, Surface
from deckmate.tracker.tracker import CLAUDE_APP_BUNDLE_ID, open_target


@pytest.fixture(autouse=True)
def _hermetic_recall(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    replaced = {name: tmp_path / f"no-{name}" for name in ("projects_dir", "records_dir")}
    parameters = inspect.signature(sessions.list_sessions).parameters
    assert replaced.keys() <= parameters.keys(), "list_sessions renamed a folder parameter"
    defaults = tuple(
        replaced.get(name, parameter.default)
        for name, parameter in parameters.items()
        if parameter.default is not parameter.empty
    )
    monkeypatch.setattr(sessions.list_sessions, "__defaults__", defaults)
    sessions._RENAME_CACHE.clear()
    yield
    sessions._RENAME_CACHE.clear()


class Folders(NamedTuple):
    registry: Path
    state: Path


@pytest.fixture
def folders(tmp_path: Path) -> Folders:
    made = Folders(tmp_path / "reg", tmp_path / "state")
    for folder in made:
        folder.mkdir()
    return made


def _entry(folders: Folders, pid: int = os.getpid(), **fields: object) -> None:
    entry = {"pid": pid, "sessionId": "s1", "entrypoint": "cli", "cwd": "/x/deckmate", **fields}
    (folders.registry / f"{pid}.json").write_text(json.dumps(entry))


def _engage(folders: Folders, sid: str = "s1", **state: object) -> None:
    record = {"state": "idle", "ts": 1, **state}
    (folders.state / f"{sid}.json").write_text(json.dumps(record))


def _open(folders: Folders, sid: str, pid: int = os.getpid(), **fields: object) -> None:
    _entry(folders, pid, sessionId=sid, **fields)
    _engage(folders, sid)


def _dead_pid() -> int:
    p = subprocess.Popen(["/usr/bin/true"])
    p.wait()
    return p.pid


def test_filters_and_splits_source(folders: Folders) -> None:
    named = {"name": "deckmate-8a", "nameSource": "derived"}
    _entry(folders, sessionId="app1", entrypoint="claude-desktop", **named)
    _engage(folders, "app1", state="working")
    _open(folders, "cli1", _dead_pid())
    _open(folders, "sub1", os.getppid(), entrypoint="sdk-cli")

    (app,) = list_sessions(*folders)

    assert app.session_id == "app1"
    assert app.agent is Agent.CLAUDE
    assert app.surface is Surface.APP
    assert app.label_id == "8a"
    assert app.state is AgentState.WORKING


@pytest.mark.parametrize(
    ("registry_name", "label"),
    [
        ({"name": "deckmate-8a", "nameSource": "derived"}, "8a"),
        ({"name": "audit-system-prompt", "nameSource": "null"}, "audit-system-prompt"),
        ({"name": "audit-system-prompt", "nameSource": None}, "audit-system-prompt"),
        ({"name": "audit-system-prompt"}, "audit-system-prompt"),
    ],
    ids=["derived", "custom", "null source", "no source"],
)
def test_the_label_comes_from_the_registry_name(
    folders: Folders, registry_name: dict[str, Any], label: str
) -> None:
    _open(folders, "s1", **registry_name)

    (session,) = list_sessions(*folders)

    assert session.label_id == label


def test_session_without_state_file_is_hidden(folders: Folders) -> None:
    _entry(folders)

    assert list_sessions(*folders) == ()


def test_session_with_state_file_is_shown(folders: Folders) -> None:
    _open(folders, "engaged")

    (session,) = list_sessions(*folders)

    assert session.state is AgentState.IDLE


def test_missing_registry_dir_returns_empty(tmp_path: Path) -> None:
    assert list_sessions(registry_dir=tmp_path / "nope", state_dir=tmp_path) == ()


def test_null_cwd_is_skipped(folders: Folders) -> None:
    _entry(folders, sessionId="nullcwd1", cwd=None)
    _engage(folders, "nullcwd1")
    _open(folders, "ok1", os.getppid())

    assert [s.session_id for s in list_sessions(*folders)] == ["ok1"]


def test_non_numeric_timestamp_does_not_crash(folders: Folders) -> None:
    _open(folders, "iso1", updatedAt="not-a-number")

    (session,) = list_sessions(*folders)

    assert (session.session_id, session.last_active) == ("iso1", 0.0)


def test_pid_zero_is_dropped(folders: Folders) -> None:
    _open(folders, "phantom", 0)

    assert list_sessions(*folders) == ()


def test_sorted_by_last_active_desc(folders: Folders) -> None:
    _open(folders, "old1", startedAt=100)
    _open(folders, "new1", os.getppid(), startedAt=200)

    assert [s.session_id for s in list_sessions(*folders)] == ["new1", "old1"]


def test_state_file_that_is_a_symlink_hides_the_session(folders: Folders, tmp_path: Path) -> None:
    _entry(folders, sessionId="linked")
    (tmp_path / "linked.json").write_text(json.dumps({"state": "working", "ts": 1}))
    (folders.state / "linked.json").symlink_to(tmp_path / "linked.json")

    assert list_sessions(*folders) == ()


@pytest.mark.parametrize("session_id", ["../x", ".hidden", "a" * 129, 7, True])
def test_registry_session_id_with_a_path_separator_is_skipped(
    folders: Folders, session_id: object
) -> None:
    _entry(folders, sessionId=session_id)
    if isinstance(session_id, str):
        _engage(folders, session_id, state="working")

    assert list_sessions(*folders) == ()


def test_long_ask_is_cut_at_the_reader(folders: Folders) -> None:
    wide = "界" * 120
    for pid, sid, ask in [(os.getpid(), "long", "x" * 5000), (os.getppid(), "wide", wide)]:
        _entry(folders, pid, sessionId=sid)
        _engage(folders, sid, state="attention", reason="permission", ask=ask)

    asks = {s.session_id: s.ask for s in list_sessions(*folders)}

    assert asks == {"long": "x" * 120, "wide": wide}


def _desktop(root: Path, sid: str, host: object) -> None:
    for name in ("reg", "state"):
        (root / name).mkdir(exist_ok=True)
    entry = {
        "pid": os.getpid(),
        "sessionId": sid,
        "entrypoint": "claude-desktop",
        "cwd": "/x/p",
        "name": sid,
        "startedAt": 1,
        "hostSessionId": host,
    }
    (root / "reg" / f"{sid}.json").write_text(json.dumps(entry))
    (root / "state" / f"{sid}.json").write_text(json.dumps({"state": "idle", "ts": 1}))


def _listed(root: Path) -> dict[str, AgentSession]:
    listed = list_sessions(root / "reg", root / "state", root / "projects", root / "records")
    return {s.session_id: s for s in listed}


@pytest.mark.parametrize(
    ("spawned_by", "parents"),
    [
        ({"local_b": "local_a"}, {"b": "a"}),
        ({"local_b": "local_closed", "local_closed": "local_a"}, {"b": "a"}),
        ({"local_c": "local_b", "local_b": "local_a"}, {"b": "a", "c": "a"}),
        ({"local_a": "local_b", "local_b": "local_a"}, {}),
        ({"local_b": "local_closed", "local_closed": "local_b"}, {}),
    ],
    ids=["child", "through-a-closed-one", "oldest-open", "loop", "loop-of-a-closed-one"],
)
def test_a_sub_session_sits_under_the_oldest_open_session_that_started_it(
    tmp_path: Path, spawned_by: dict[str, str], parents: dict[str, str]
) -> None:
    for sid in "abc":
        _desktop(tmp_path, sid, f"local_{sid}")
    records = tmp_path / "records" / "org" / "user"
    records.mkdir(parents=True)
    for host, spawner in spawned_by.items():
        (records / f"{host}.json").write_text(json.dumps({"spawnedFrom": {"sessionId": spawner}}))

    listed = _listed(tmp_path)

    assert {sid: s.parent for sid, s in listed.items()} == dict.fromkeys("abc") | parents


def test_a_spawner_id_that_is_a_path_is_not_followed(tmp_path: Path) -> None:
    for sid in "ab":
        _desktop(tmp_path, sid, f"local_{sid}")
    records = tmp_path / "records" / "org" / "user"
    records.mkdir(parents=True)
    (records / "local_b.json").write_text(json.dumps({"spawnedFrom": {"sessionId": "../planted"}}))
    (records.parent / "planted.json").write_text(
        json.dumps({"spawnedFrom": {"sessionId": "local_a"}})
    )

    assert _listed(tmp_path)["b"].parent is None


def test_a_said_file_that_is_a_symlink_is_not_read(tmp_path: Path) -> None:
    _desktop(tmp_path, "a", "local_a")
    (tmp_path / "said").mkdir()
    (tmp_path / "elsewhere").write_bytes(b"Not a recap")
    (tmp_path / "said" / "a").symlink_to(tmp_path / "elsewhere")

    assert _listed(tmp_path)["a"].said is None


@pytest.mark.parametrize(
    ("saved", "said"),
    [(b"Fixed the login bug", "Fixed the login bug"), (b"\xff", None)],
    ids=["text", "not-utf-8"],
)
def test_a_saved_recap_is_shown(tmp_path: Path, saved: bytes, said: str | None) -> None:
    _desktop(tmp_path, "a", "local_a")
    (tmp_path / "said").mkdir()
    (tmp_path / "said" / "a").write_bytes(saved)

    assert _listed(tmp_path)["a"].said == said


@pytest.mark.parametrize(
    "host",
    [
        "local_a/../x",
        "local_a?x=1",
        "local_a&session=b",
        "local_a\n",
        "local_" + "a" * 65,
        "local_",
        "remote_a",
        7,
    ],
)
def test_a_bad_host_session_id_never_reaches_a_link(tmp_path: Path, host: object) -> None:
    _desktop(tmp_path, "a", host)

    assert open_target(_listed(tmp_path)["a"]) == {"app": CLAUDE_APP_BUNDLE_ID}


def test_a_good_host_session_id_is_linked(tmp_path: Path) -> None:
    _desktop(tmp_path, "a", "local_ab-1")

    link = open_target(_listed(tmp_path)["a"])

    assert link == {"url": "claude://code/continue?session=local_ab-1"}


def test_a_hostile_git_file_does_not_stop_the_session_list(
    folders: Folders, tmp_path: Path
) -> None:
    unpacked = tmp_path / "unpacked"
    unpacked.mkdir()
    (unpacked / ".git").write_bytes(b"gitdir: \0")
    _open(folders, "hostile", cwd=str(unpacked))
    _open(folders, "plain", os.getppid())

    out = list_sessions(*folders)

    assert {s.session_id: s.repository.name for s in out} == {
        "hostile": "unpacked",
        "plain": "Others",
    }
