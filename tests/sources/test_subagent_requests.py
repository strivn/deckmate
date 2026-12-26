from __future__ import annotations

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from deckmate.sources.agents import claude, codex
from hooks.codex import record_event

from ..conftest import dismiss_codex
from .test_hooks_deckmate import _bound_args, _run

Fire = Callable[..., None]
Show = Callable[[], tuple[str, str | None]]


def _payload(event: str, agent: str | None, command: str) -> dict[str, object]:
    payload: dict[str, object] = {
        "session_id": "s1",
        "hook_event_name": event,
        "tool_name": "Bash",
        "tool_input": {"command": command},
    }
    return payload | ({"agent_id": agent} if agent else {})


@pytest.fixture(params=["claude", "codex"])
def session(request: pytest.FixtureRequest, tmp_path: Path) -> tuple[Fire, Show]:
    def fire_claude(event: str, agent: str | None = None, command: str = "ls") -> None:
        payload = _payload(event, agent, command)
        args = _bound_args(event, payload)
        assert args is not None, event
        result = _run(args[0], json.dumps(payload), tmp_path, reason=(args[1:] or [None])[0])
        assert (result.returncode, result.stderr) == (0, "")

    def show_claude() -> tuple[str, str | None]:
        hook = claude._read_hook_state(tmp_path / "sessions", "s1")
        assert hook is not None
        return hook.state.value, hook.ask

    def fire_codex(event: str, agent: str | None = None, command: str = "ls") -> None:
        record_event(_payload(event, agent, command), tmp_path)

    def show_codex() -> tuple[str, str | None]:
        (shown,) = codex.list_sessions(tmp_path)
        return shown.state.value, shown.ask

    if request.param == "claude":
        return fire_claude, show_claude
    return fire_codex, show_codex


@pytest.fixture(autouse=True)
def _no_titles(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TERM_PROGRAM", "Apple_Terminal")
    monkeypatch.setattr(codex._metadata, "get", lambda _: {})


def test_a_subagents_tool_call_keeps_the_main_agents_request(session: tuple[Fire, Show]) -> None:
    fire, show = session
    fire("PermissionRequest", command="main")
    fire("PreToolUse", agent="a1")

    assert show() == ("attention", "Bash: main")


def test_the_main_agents_work_and_stop_keep_a_subagents_request(
    session: tuple[Fire, Show],
) -> None:
    fire, show = session
    fire("UserPromptSubmit")
    fire("PermissionRequest", agent="a1", command="sub")
    fire("PreToolUse")
    fire("Stop")

    assert show() == ("attention", "Bash: sub")


def test_an_older_request_shows_again_when_the_newest_ends(session: tuple[Fire, Show]) -> None:
    fire, show = session
    fire("UserPromptSubmit")
    fire("PermissionRequest", agent="a1", command="first")
    fire("PermissionRequest", agent="a2", command="second")
    assert show() == ("attention", "Bash: second")

    fire("PreToolUse", agent="a2")
    assert show() == ("attention", "Bash: first")

    fire("PreToolUse", agent="a1")
    assert show() == ("working", None)


def test_a_subagent_that_ends_takes_its_request_along(session: tuple[Fire, Show]) -> None:
    fire, show = session
    fire("UserPromptSubmit")
    fire("PermissionRequest", agent="a1")
    fire("SubagentStop", agent="a1")

    assert show() == ("working", None)


def test_a_subagents_work_still_shows_after_the_main_agent_stopped(
    session: tuple[Fire, Show],
) -> None:
    fire, show = session
    fire("Stop")
    fire("PreToolUse", agent="a1")

    assert show() == ("working", None)


@pytest.mark.parametrize("event", ["UserPromptSubmit", "SessionEnd"])
def test_a_prompt_and_the_end_clear_every_request(
    event: str, session: tuple[Fire, Show], tmp_path: Path
) -> None:
    fire, _ = session
    fire("UserPromptSubmit")
    for agent in ("a1", "a2"):
        fire("PermissionRequest", agent=agent)

    fire(event)

    assert list((tmp_path / "subagents").iterdir()) == []


def test_an_interrupt_ends_the_turn_and_every_request(session: tuple[Fire, Show]) -> None:
    fire, show = session
    fire("PermissionRequest", command="main")
    fire("PermissionRequest", agent="a1", command="sub")

    fire("Interrupt")

    assert show() == ("idle", None)


def test_a_codex_session_that_starts_again_drops_old_requests(tmp_path: Path) -> None:
    def fire(event: str, agent: str | None = None, **fields: str) -> None:
        record_event(_payload(event, agent, "ls") | fields, tmp_path)

    fire("UserPromptSubmit")
    fire("PermissionRequest", agent="a1")
    fire("SessionStart", source="compact")
    assert codex.list_sessions(tmp_path)[0].state.value == "attention"

    fire("SessionStart", source="resume")
    assert codex.list_sessions(tmp_path)[0].state.value == "idle"


def test_a_codex_dismiss_looks_up_no_titles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record_event(_payload("UserPromptSubmit", None, "ls"), tmp_path)
    (shown,) = codex.list_sessions(tmp_path)

    def looked_up(_: object) -> None:
        raise AssertionError("the title cache belongs to the refresh")

    monkeypatch.setattr(codex._metadata, "get", looked_up)
    assert dismiss_codex(shown.session_id, shown.state, shown.reason, tmp_path, shown.changed_at)


def test_hooks_at_the_same_moment_lose_no_request(session: tuple[Fire, Show]) -> None:
    fire, show = session
    fire("UserPromptSubmit")
    agents = [f"a{n}" for n in range(12)]
    with ThreadPoolExecutor(len(agents) + 1) as pool:
        asked = pool.submit(fire, "PermissionRequest", command="main")
        working = [pool.submit(fire, "PreToolUse", agent=agent) for agent in agents]
        for done in (asked, *working):
            done.result()

    assert show() == ("attention", "Bash: main")


def test_an_agent_id_that_is_no_file_name_counts_as_the_main_agent(
    session: tuple[Fire, Show], tmp_path: Path
) -> None:
    fire, show = session
    fire("PermissionRequest", agent="../../x", command="main")

    assert show() == ("attention", "Bash: main")
    assert not (tmp_path / "subagents").exists()


def test_a_notification_does_not_repeat_a_subagents_request(tmp_path: Path) -> None:
    _run("working", json.dumps(_payload("UserPromptSubmit", None, "")), tmp_path)
    request = json.dumps(_payload("PermissionRequest", "a1", "sub"))
    _run("attention", request, tmp_path, reason="permission")
    notification = {"session_id": "s1", "hook_event_name": "Notification", "message": "Waiting"}

    _run("attention", json.dumps(notification), tmp_path, reason="permission")

    main = json.loads((tmp_path / "sessions" / "s1.json").read_text())
    assert main["state"] == "working"
