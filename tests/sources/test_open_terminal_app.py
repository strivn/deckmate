from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from deckmate.sources.agents import claude, codex
from deckmate.state import AgentState
from deckmate.tracker.tracker import open_target
from hooks.codex import record_event

from ..conftest import make_session
from .test_hooks_deckmate import _run

Record = Callable[[dict[str, str]], str | None]

_EVENT = json.dumps({"session_id": "s1", "hook_event_name": "UserPromptSubmit"})


@pytest.fixture(params=["claude", "codex"])
def record(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Record:
    def with_claude(env: dict[str, str]) -> str | None:
        assert _run("working", _EVENT, tmp_path, extra_env=env).returncode == 0
        hook = claude._read_hook_state(tmp_path / "sessions", "s1")
        assert hook is not None and hook.state is AgentState.WORKING
        return hook.terminal_app

    def with_codex(env: dict[str, str]) -> str | None:
        monkeypatch.setattr(codex._metadata, "get", lambda _: {})
        monkeypatch.delenv("__CFBundleIdentifier", raising=False)
        for name, value in ({"TERM_PROGRAM": "ghostty"} | env).items():
            monkeypatch.setenv(name, value)
        record_event(json.loads(_EVENT), tmp_path)
        (session,) = codex.list_sessions(tmp_path)
        return session.terminal_app

    return with_claude if request.param == "claude" else with_codex


def test_the_hook_records_the_terminal_app(record: Record) -> None:
    assert record({"__CFBundleIdentifier": "com.mitchellh.ghostty"}) == "com.mitchellh.ghostty"
    assert record({}) is None


@pytest.mark.parametrize(
    "value",
    ["-a", "com.x;id", "com.x y", "../x", 'com.x"', "com.caf\u00e9", "com.x\n", "a" * 256, ""],
)
def test_a_value_that_is_no_bundle_id_names_no_app(record: Record, value: str) -> None:
    assert record({"__CFBundleIdentifier": value}) is None


@pytest.mark.parametrize(
    ("terminal", "app", "expected"),
    [
        ("ghostty", "com.mitchellh.ghostty", {"app": "com.mitchellh.ghostty"}),
        ("vscode", "com.todesktop.230313mzl4w4u92", {"app": "com.todesktop.230313mzl4w4u92"}),
        ("vscode", None, {"app": "com.microsoft.VSCode"}),
        (None, "net.kovidgoyal.kitty", {"app": "net.kovidgoyal.kitty"}),
        ("ghostty", None, None),
    ],
)
def test_a_cli_session_opens_its_terminal_app(
    terminal: str | None, app: str | None, expected: dict[str, str] | None
) -> None:
    assert open_target(make_session("s1", terminal=terminal, terminal_app=app)) == expected


def test_an_iterm_session_still_opens_its_tab() -> None:
    session = make_session(
        "s1",
        terminal="iTerm.app",
        iterm_session_id="w0t1p0:6F3C-AA",
        terminal_app="com.googlecode.iterm2",
    )
    assert open_target(session) == {"url": "iterm2:reveal?sessionid=6F3C-AA"}
