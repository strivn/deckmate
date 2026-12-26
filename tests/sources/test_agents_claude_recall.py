from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

import pytest

from deckmate.sources.agents import claude as sessions
from deckmate.sources.agents.claude import list_sessions

CWD = "/x/deckmate"


class Folders(NamedTuple):
    registry: Path
    state: Path
    projects: Path


@pytest.fixture(autouse=True)
def _clear_rename_cache() -> Iterator[None]:
    sessions._RENAME_CACHE.clear()
    yield
    sessions._RENAME_CACHE.clear()


@pytest.fixture
def folders(tmp_path: Path) -> Folders:
    made = Folders(tmp_path / "reg", tmp_path / "state", tmp_path / "projects")
    for folder in made:
        folder.mkdir()
    return made


@pytest.fixture
def chat(folders: Folders) -> Folders:
    _open(folders)
    return folders


@pytest.fixture
def scans(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    scanned: list[Path] = []
    scan = sessions._last_agent_name

    def counting(path: Path) -> str:
        scanned.append(path)
        return scan(path)

    monkeypatch.setattr(sessions, "_last_agent_name", counting)
    return scanned


def _open(
    folders: Folders,
    sid: str = "sid",
    cwd: str = CWD,
    name: str = "deckmate-7c",
    name_source: str = "derived",
) -> None:
    entry = {
        "pid": os.getpid(),
        "sessionId": sid,
        "entrypoint": "claude-desktop",
        "cwd": cwd,
        "name": name,
        "nameSource": name_source,
        "startedAt": 100,
    }
    (folders.registry / f"{sid}.json").write_text(json.dumps(entry))
    (folders.state / f"{sid}.json").write_text(json.dumps({"state": "idle", "ts": 100}))


def _named(name: str) -> dict[str, str]:
    return {"type": "agent-name", "agentName": name}


def _events(*events: dict[str, str]) -> str:
    return "".join(json.dumps(event) + "\n" for event in events)


def _write(folders: Folders, text: str, sid: str = "sid") -> None:
    project = folders.projects / "-x-deckmate"
    project.mkdir(exist_ok=True)
    (project / f"{sid}.jsonl").write_text(text)


def _label(folders: Folders) -> str:
    (session,) = list_sessions(*folders)
    return session.label_id


def _recalled(folders: Folders) -> str | None:
    return sessions._renamed_label(folders.projects, folders.state, CWD, "sid")


def _flag(folders: Folders) -> Path:
    flag = folders.state.parent / "renamed" / "sid"
    flag.parent.mkdir(exist_ok=True)
    flag.touch()
    return flag


def test_derived_name_is_replaced_by_the_renamed_one(chat: Folders) -> None:
    _write(chat, _events(_named("renamed-chat")))

    (session,) = list_sessions(*chat)

    assert (session.project, session.label_id) == (None, "renamed-chat")


@pytest.mark.parametrize(
    ("in_repository", "name", "name_source", "shown"),
    [
        (True, "tree-7c", "derived", ("deckmate", "7c")),
        (False, "tree-7c", "derived", ("tree", "7c")),
        (True, "tree", "derived", (None, "tree")),
        (True, "tree-7c", "custom", (None, "tree-7c")),
    ],
    ids=["worktree", "no repository", "no short id", "named"],
)
def test_an_unnamed_session_names_its_project(
    folders: Folders,
    tmp_path: Path,
    in_repository: bool,
    name: str,
    name_source: str,
    shown: tuple[str | None, str],
) -> None:
    tree = tmp_path / "tree"
    tree.mkdir()
    if in_repository:
        admin = tmp_path / "deckmate" / ".git" / "worktrees" / "tree"
        admin.mkdir(parents=True)
        (admin / "commondir").write_text("../..")
        (tree / ".git").write_text(f"gitdir: {admin}")
    _open(folders, cwd=str(tree), name=name, name_source=name_source)

    (session,) = list_sessions(*folders)

    assert (session.project, session.label_id) == shown


@pytest.mark.parametrize(
    ("transcript", "shown"),
    [
        pytest.param(
            _events(_named("first"), {"type": "user"}, _named("second")),
            "second",
            id="the last rename wins",
        ),
        pytest.param(
            _events({"type": "custom-title", "customTitle": "Some Drifting Title"}),
            "7c",
            id="the app's custom-title is ignored",
        ),
        pytest.param(_events(_named("   ")), "7c", id="blank name"),
        pytest.param("", "7c", id="empty transcript"),
        pytest.param("not json\n{broken\n", "7c", id="malformed transcript"),
        pytest.param(
            _events(_named("deep"), *[{"type": "user", "message": "x" * 2000}] * 50),
            "deep",
            id="rename deep inside the tail",
        ),
        pytest.param(
            _events(_named("ancient"), *[{"type": "user", "message": "x" * 2000}] * 200),
            "7c",
            id="rename older than the tail",
        ),
        pytest.param(
            # Written raw: json.dumps would escape the quotes that the scan looks for.
            _events(_named("real")) + '{"type":"user","message":"see the "agent-name" event"}\n',
            "real",
            id="a message that quotes the marker",
        ),
        pytest.param(json.dumps(_named("cut")), "cut", id="no final newline"),
        pytest.param(
            _events(_named("日本語-🎌"), {"type": "user", "message": "日本語 🎌" * 200}),
            "日本語-🎌",
            id="multibyte text",
        ),
    ],
)
def test_the_name_read_from_a_transcript(chat: Folders, transcript: str, shown: str) -> None:
    _write(chat, transcript)

    assert _label(chat) == shown


def test_custom_registry_name_is_not_overridden(folders: Folders) -> None:
    _open(folders, name="live-name", name_source="custom")
    _write(folders, _events(_named("stale-name")))

    assert _label(folders) == "live-name"


def test_missing_transcript_falls_back_to_derived(chat: Folders) -> None:
    assert _label(chat) == "7c"


def test_a_growing_transcript_alone_does_not_trigger_a_rescan(chat: Folders) -> None:
    _write(chat, _events(_named("the-name")))
    assert _label(chat) == "the-name"

    _write(chat, _events(_named("not-read")))

    assert _label(chat) == "the-name"


def test_a_rename_flag_forces_one_rescan_and_is_consumed(chat: Folders) -> None:
    _write(chat, _events(_named("old-name")))
    assert _label(chat) == "old-name"

    _write(chat, _events(_named("new-name")))
    flag = _flag(chat)

    assert _label(chat) == "new-name"
    assert not flag.exists(), "flag must be consumed, not left to re-fire"


def test_the_slug_replaces_non_ascii_the_way_the_hook_does() -> None:
    assert sessions._project_slug("/x/café") == "-x-caf-"
    assert sessions._project_slug("/x/项目") == "-x---"
    assert sessions._project_slug("/x/deckmate") == "-x-deckmate"


def test_a_flag_seen_before_the_event_lands_still_recalls_the_name(folders: Folders) -> None:
    _write(folders, _events({"type": "user"}))
    _flag(folders)
    assert _recalled(folders) is None

    _write(folders, _events(_named("renamed-late")))

    assert _recalled(folders) == "renamed-late"


def test_a_rename_whose_event_never_lands_stops_rescanning(
    folders: Folders, scans: list[Path]
) -> None:
    _write(folders, _events({"type": "user"}))
    flag = _flag(folders)
    assert _recalled(folders) is None
    assert flag.exists(), "the flag must survive while the event could still land"

    stale = time.time() - sessions._RENAME_FLAG_GRACE_SECONDS - 1
    os.utime(flag, (stale, stale))
    scans.clear()

    assert _recalled(folders) is None
    assert not flag.exists(), "an expired flag must be cleared"
    for _ in range(10):
        assert _recalled(folders) is None
    assert len(scans) == 1, "one final scan, then a cached miss"


def test_a_session_that_was_never_renamed_is_not_rescanned_forever(
    folders: Folders, scans: list[Path]
) -> None:
    _write(folders, _events({"type": "user"}))

    assert _recalled(folders) is None
    assert _recalled(folders) is None

    assert len(scans) == 1, "an unflagged miss must stay cached"


def test_an_unremovable_flag_still_forces_a_reread(folders: Folders) -> None:
    _write(folders, _events(_named("old-name")))
    assert _recalled(folders) == "old-name"

    _write(folders, _events(_named("new-name")))
    flags = _flag(folders).parent
    flags.chmod(0o555)
    try:
        first, second = _recalled(folders), _recalled(folders)
    finally:
        flags.chmod(0o755)

    assert first == "new-name", "an undeletable flag must still invalidate the cache"
    assert second == "new-name", "and must keep doing so while it cannot be cleared"


def test_names_are_kept_for_every_listed_session_and_no_other(
    folders: Folders, scans: list[Path]
) -> None:
    for number in range(40):
        sid = f"sid-{number}"
        _open(folders, sid)
        _write(folders, _events(_named(sid)), sid)

    for _ in range(3):
        assert {s.label_id for s in list_sessions(*folders)} == {f"sid-{n}" for n in range(40)}
    assert len(scans) == 40, "a listed session's transcript is read once"

    for number in range(1, 40):
        (folders.registry / f"sid-{number}.json").unlink()
    list_sessions(*folders)
    assert "sid-0" in sessions._RENAME_CACHE
    assert len(sessions._RENAME_CACHE) == 17


def test_a_recalled_name_survives_one_unreadable_registry_file(chat: Folders) -> None:
    _write(chat, _events(_named("mine")))
    assert _label(chat) == "mine"

    entry = chat.registry / "sid.json"
    text = entry.read_text()
    entry.write_text("")
    _write(chat, _events({"type": "user"}))
    assert list_sessions(*chat) == ()

    entry.write_text(text)
    assert _label(chat) == "mine"


def test_a_line_is_parsed_once_however_often_it_holds_the_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "chat.jsonl"
    events = [_named("mine"), {"type": "user", "message": ["agent-name"] * 50}]
    path.write_text("".join(json.dumps(event) + "\n" for event in events))
    parsed: list[bytes] = []
    parse = sessions.parse_json_object

    def counting(raw: bytes) -> dict[str, object] | None:
        parsed.append(raw)
        return parse(raw)

    monkeypatch.setattr(sessions, "parse_json_object", counting)

    assert sessions._last_agent_name(path) == "mine"
    assert len(parsed) == 2
