from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest

from deckmate.sources.project import OTHERS, Repository
from deckmate.sources.session import AgentSession
from deckmate.state import AgentState, AttentionReason, Status, Surface
from deckmate.tracker import board
from deckmate.tracker.board import BOARD_VERSION, BoardEntry, parse_board_line
from deckmate.tracker.tracker import board_line, board_snapshot

from ..conftest import make_session

_SAMPLE = Path(__file__).parents[1] / "fixtures" / "board_v4.json"


def _entry(sid: str, **fields: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": sid,
        "label": sid,
        "surface": "cli",
        "status": "idle",
        "open": None,
        "started_at": None,
        "changed_at": None,
        "active_at": None,
    }
    entry.update(fields)
    return entry


def _line(*sessions: dict[str, Any], version: int = BOARD_VERSION) -> bytes:
    return board_line({"version": version, "sessions": list(sessions)})


def _entries(*sessions: dict[str, Any]) -> tuple[BoardEntry, ...]:
    entries = parse_board_line(_line(*sessions))
    assert entries is not None
    return entries


def _round_trip(*sessions: AgentSession) -> tuple[BoardEntry, ...]:
    entries = parse_board_line(board_line(board_snapshot(sessions)))
    assert entries is not None
    return entries


def _written(session: AgentSession) -> dict[str, Any]:
    (entry,) = board_snapshot((session,))["sessions"]
    return dict(entry)


def test_the_shared_sample_parses_in_board_order() -> None:
    entries = parse_board_line(_SAMPLE.read_bytes())
    assert entries == (
        BoardEntry(
            session_id="11111111-1111-4111-8111-111111111111",
            label_id="deckmate",
            surface=Surface.APP,
            status=Status.PLAN_QUESTION,
            changed_at=1792040000.0,
            active_at=1792040012.25,
            open=board.OpenUrl(
                "claude://code/continue?session=local_22222222-2222-4222-8222-222222222222"
            ),
        ),
        BoardEntry(
            session_id="33333333-3333-4333-8333-333333333333",
            label_id="lab-train",
            surface=Surface.CLI,
            status=Status.WORKING,
            changed_at=1792040150.0,
            active_at=1792040155.5,
            open=board.OpenUrl("iterm2:reveal?sessionid=6F3A1C2E"),
        ),
    )


def test_a_line_the_tracker_writes_round_trips() -> None:
    entries = _round_trip(
        make_session(
            "old", surface=Surface.APP, started_at=1.0, last_active=5000.0, changed_at=4.0
        ),
        make_session(
            "new",
            started_at=2.0,
            last_active=9000.0,
            state=AgentState.ATTENTION,
            reason=AttentionReason.DONE,
            changed_at=8.5,
        ),
    )
    assert [(e.session_id, e.active_at, e.changed_at) for e in entries] == [
        ("old", 5.0, 4.0),
        ("new", 9.0, 8.5),
    ]
    assert entries[1].status is Status.DONE


def test_the_open_target_the_tracker_writes_round_trips() -> None:
    entries = _round_trip(
        make_session("app", surface=Surface.APP, host_session_id="local_ab12", started_at=1.0),
        make_session(
            "tab", terminal="iTerm.app", iterm_session_id="w0t1p0:6F3C-AA", started_at=2.0
        ),
        make_session("term", terminal="Apple_Terminal", started_at=3.0),
    )
    assert {e.session_id: e.open for e in entries} == {
        "app": board.OpenUrl("claude://code/continue?session=local_ab12"),
        "tab": board.OpenUrl("iterm2:reveal?sessionid=6F3C-AA"),
        "term": board.OpenApp("com.apple.Terminal"),
    }


def test_an_integer_changed_at_is_read_as_the_board_wrote_it() -> None:
    entries = _entries(_entry("a", changed_at=100))

    assert repr(entries[0].changed_at) == "100"


@pytest.mark.parametrize(
    ("sent", "target"),
    [
        (
            {"url": "claude://code/continue?session=local_ab12"},
            board.OpenUrl("claude://code/continue?session=local_ab12"),
        ),
        ({"app": "com.apple.Terminal"}, board.OpenApp("com.apple.Terminal")),
    ],
    ids=["url", "app"],
)
def test_an_open_target_reads_as_its_kind(sent: dict[str, str], target: object) -> None:
    assert _entries(_entry("a", open=sent))[0].open == target


_NO_TARGET = object()


@pytest.mark.parametrize(
    "target",
    [
        None,
        _NO_TARGET,
        {"path": "/Applications/Claude.app"},
        {"url": "claude://code/continue?session=local_ab12", "app": "com.apple.Terminal"},
        {"url": 5},
        {"app": ["com.apple.Terminal"]},
        {"url": None},
        {"url": ""},
        {"app": ""},
        {},
        "claude://code/continue?session=local_ab12",
        ["com.apple.Terminal"],
        {"url": "/Applications/Claude.app"},
        {"url": "-n"},
    ],
    ids=[
        "null",
        "absent",
        "unknown-key",
        "both-keys",
        "url-not-a-string",
        "app-not-a-string",
        "url-null",
        "url-empty",
        "app-empty",
        "empty-object",
        "bare-string",
        "array",
        "url-without-scheme",
        "url-that-is-a-flag",
    ],
)
def test_any_other_open_reads_as_none_and_keeps_the_entry(target: object) -> None:
    raw = _entry("a", active_at=1.0)
    if target is _NO_TARGET:
        del raw["open"]
    else:
        raw["open"] = target
    entries = _entries(raw)
    assert [e.session_id for e in entries] == ["a"]
    assert entries[0].open is None


def test_open_targets_are_frozen_and_hashable() -> None:
    url, app = board.OpenUrl("iterm2:reveal?sessionid=1"), board.OpenApp("com.apple.Terminal")
    with pytest.raises(dataclasses.FrozenInstanceError):
        url.url = "other"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        app.bundle_id = "other"  # type: ignore[misc]
    assert {url: 1, app: 2}[board.OpenUrl("iterm2:reveal?sessionid=1")] == 1
    assert board.OpenUrl("x") != board.OpenApp("x")


def test_with_or_without_its_newline() -> None:
    line = _line(_entry("a", active_at=1.0))
    assert parse_board_line(line) == parse_board_line(line.rstrip(b"\n"))
    assert parse_board_line(line) is not None


def test_an_empty_board_is_no_entries_not_none() -> None:
    assert parse_board_line(_line()) == ()


@pytest.mark.parametrize(
    "line",
    [
        b"not json\n",
        b"\n",
        b"lease\n",
        b"[]\n",
        b'"a string"\n',
        b"42\n",
        b'{"sessions": []}\n',
        json.dumps({"version": BOARD_VERSION + 1, "sessions": []}).encode() + b"\n",
        json.dumps({"version": str(BOARD_VERSION), "sessions": []}).encode() + b"\n",
        json.dumps({"version": 1, "sessions": []}).encode() + b"\n",
    ],
    ids=[
        "not-json",
        "blank",
        "a-word",
        "array",
        "string",
        "number",
        "no-version",
        "other-version",
        "version-as-string",
        "version-1",
    ],
)
def test_anything_that_is_not_a_board_is_none(line: bytes) -> None:
    assert parse_board_line(line) is None


@pytest.mark.parametrize("status", list(Status))
def test_the_status_string_reads_as_its_status(status: Status) -> None:
    assert _entries(_entry("a", status=status.value))[0].status is status


@pytest.mark.parametrize("status", ["sleeping", None, 3, True, ["working"], "WORKING"])
def test_an_unknown_status_reads_as_idle(status: object) -> None:
    assert _entries(_entry("a", status=status))[0].status is Status.IDLE


def test_a_missing_status_reads_as_idle_and_keeps_the_entry() -> None:
    raw = _entry("a", active_at=1.0)
    raw.pop("status", None)
    entries = _entries(raw)
    assert [(e.session_id, e.status) for e in entries] == [("a", Status.IDLE)]


@pytest.mark.parametrize(
    ("state", "reason", "status"),
    [
        (AgentState.WORKING, None, Status.WORKING),
        (AgentState.PLANNING, None, Status.PLANNING),
        (AgentState.ATTENTION, AttentionReason.PERMISSION, Status.PERMISSION),
        (AgentState.ATTENTION, AttentionReason.DONE, Status.DONE),
        (AgentState.ATTENTION, AttentionReason.ERROR, Status.ERROR),
        (AgentState.ATTENTION, None, Status.PERMISSION),
        (AgentState.IDLE, None, Status.IDLE),
    ],
)
def test_the_status_the_tracker_writes_round_trips(
    state: AgentState, reason: AttentionReason | None, status: Status
) -> None:
    assert _round_trip(make_session("a", state=state, reason=reason))[0].status is status


@pytest.mark.parametrize("missing", ["id", "label", "surface"])
def test_an_entry_missing_a_required_field_is_skipped(missing: str) -> None:
    broken = _entry("broken", active_at=9.0)
    del broken[missing]
    entries = _entries(broken, _entry("kept", active_at=1.0))
    assert [e.session_id for e in entries] == ["kept"]


def test_entries_are_frozen_and_hashable() -> None:
    entries = _entries(
        _entry("a", active_at=1.0, open={"url": "iterm2:reveal?sessionid=1"}),
        _entry("b", active_at=2.0, open={"app": "com.apple.Terminal"}),
    )
    entry = entries[0]
    with pytest.raises(dataclasses.FrozenInstanceError):
        entry.status = Status.WORKING  # type: ignore[misc]
    assert {entries: "page"}[entries] == "page"
    assert hash(entry) == hash(dataclasses.replace(entry))


def test_an_entry_holds_only_what_the_deck_draws_and_acts_on() -> None:
    names = {f.name for f in dataclasses.fields(BoardEntry)}
    assert names == {
        "session_id",
        "label_id",
        "surface",
        "status",
        "changed_at",
        "active_at",
        "open",
    }


def test_a_version_1_board_with_readable_sessions_is_none() -> None:
    v1 = {
        **_entry("a", active_at=1.0, status="working"),
        "pid": 1,
        "project": "p",
        "agent": "claude",
        "state": "working",
        "reason": None,
    }
    assert parse_board_line(_line(v1, version=1)) is None


@pytest.mark.parametrize(
    ("label", "read"),
    [
        ("evil\nrepo · ab12", "evil repo · ab12"),
        ("tab\there", "tab here"),
        ("wide  gap \r\n next", "wide gap next"),
    ],
)
def test_whitespace_in_a_label_reads_as_single_spaces(label: str, read: str) -> None:
    assert [entry.label_id for entry in _entries(_entry("a", label=label))] == [read]


_FAMILY = "\U0001f468\u200d\U0001f469\u200d\U0001f467"


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("touch \u202ecba-rekram\u202c", "touch cba-rekram"),
        ("a\u2066b\u2069c\u200ed\u061ce", "abcde"),
        ("a\x00b\x1b[31mc\x7f\x9b", "ab[31mc"),
        (" two\r\n lines\u2028\tmore ", "two lines more"),
        ("half \ud83d and \ude00", "half \ufffd and \ufffd"),
        ("pair \ud83d\ude00", "pair \U0001f600"),
        (_FAMILY, _FAMILY),
        ("שלום مرحبا café", "שלום مرحبا café"),
    ],
    ids=["override", "isolates", "controls", "lines", "halves", "pair", "joined", "scripts"],
)
def test_every_free_text_on_the_board_is_clean(text: str, shown: str) -> None:
    repository = Repository(text, "/x")
    session = make_session("s1", label_id=text, repository=repository, said=text, ask=text)
    (entry,) = json.loads(board_line(board_snapshot((session,))))["sessions"]
    assert [entry[key] for key in ("label", "group", "said", "ask")] == [shown] * 4


@pytest.mark.parametrize(
    ("key", "limit"), [("label_id", 80), ("group", 80), ("said", 120), ("ask", 120)]
)
def test_a_free_text_on_the_board_is_limited(key: str, limit: int) -> None:
    name = "label" if key == "label_id" else key
    shown = {}
    for length in (limit, limit + 1, 100_000):
        text = "x" * length
        field = {"repository": Repository(text, "/x")} if key == "group" else {key: text}
        session = make_session("s1", **field)
        shown[length] = _written(session)[name]
    cut = "x" * (limit - 1) + "…"
    assert shown == {limit: "x" * limit, limit + 1: cut, 100_000: cut}


def test_a_text_with_nothing_to_show_is_absent_from_the_board() -> None:
    entry = _written(make_session("s1", said="\u202e", ask=" \n"))
    assert (entry["said"], entry["ask"]) == (None, None)


def test_a_name_with_nothing_to_show_is_a_dash_on_the_board() -> None:
    entry = _written(make_session("s1", label_id="\u202e", repository=Repository(" ", "/x")))
    assert (entry["label"], entry["group"]) == ("—", "—")


def _groups(*repositories: Repository, **overrides: object) -> list[str]:
    sessions = [
        make_session(str(n), repository=repository, **overrides)
        for n, repository in enumerate(repositories)
    ]
    return [entry["group"] for entry in board_snapshot(tuple(sessions))["sessions"]]


@pytest.mark.parametrize(
    ("folders", "groups"),
    [
        (["/u/work/api", "/u/play/api", "/u/work/web"], ["work/api", "play/api", "web"]),
        (["/u/work/api", "/u/work/api"], ["api", "api"]),
        (["/u/a/x/api", "/u/b/x/api", "/u/b/y/api"], ["a/x/api", "b/x/api", "y/api"]),
        (["/api", "/u/api"], ["api", "u/api"]),
        (["/u/Work/api", "/u/work/api"], ["api", "api"]),
        (["/u/Work/api", "/u/work/api", "/u/play/api"], ["work/api", "work/api", "play/api"]),
    ],
    ids=["two", "one", "deeper", "at the root", "one in two spellings", "and another"],
)
def test_repositories_with_one_name_stay_apart(folders: list[str], groups: list[str]) -> None:
    assert _groups(*(Repository(Path(f).name, f) for f in folders)) == groups


def test_a_bare_repository_and_a_checkout_beside_it_stay_apart() -> None:
    bare, checkout = Repository("shop", "/u/x/shop.git"), Repository("shop", "/u/x/shop")
    assert _groups(bare, checkout) == ["x/shop.git", "u/x/shop"]


def test_a_repository_called_others_is_not_the_group_of_loose_sessions() -> None:
    assert _groups(Repository("Others", "/u/Others"), OTHERS) == ["u/Others", "Others"]


def test_a_hidden_session_changes_no_group_name() -> None:
    work = make_session("a", repository=Repository("api", "/u/work/api"))
    play = make_session("b", repository=Repository("api", "/u/play/api"), dismissed=True)
    assert [e["group"] for e in board_snapshot((work, play))["sessions"]] == ["api"]


@pytest.mark.parametrize(
    ("project", "folder", "label", "short"),
    [
        ("deckmate", "/u/deckmate", "deckmate · 3f", "3f"),
        ("notes", "", "notes · 3f", None),
        ("", "/", "3f", "3f"),
        (None, "/u/deckmate", "3f", None),
        ("x" * 100, "/u/x", "x" * 74 + "… · 3f", "3f"),
    ],
    ids=["unnamed", "outside a repository", "no folder name", "named", "long"],
)
def test_an_unnamed_session_shows_its_project(
    project: str | None, folder: str, label: str, short: str | None
) -> None:
    repository = Repository("deckmate", folder) if folder else OTHERS
    session = make_session("a", project=project, repository=repository, label_id="3f")

    entry = _written(session)

    assert (entry["label"], entry["short"]) == (label, short)
    assert len(entry["label"]) <= 80
