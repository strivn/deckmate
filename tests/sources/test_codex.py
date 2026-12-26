from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from deckmate.install import codex as codex_install
from deckmate.install.codex import merge_settings, remove_settings
from deckmate.sources.agents import codex
from deckmate.sources.agents.codex_titles import ThreadMetadata
from deckmate.sources.parsing import process_start
from deckmate.state import Agent, AgentState, AttentionReason, Surface
from deckmate.tracker.tracker import board_snapshot, open_target
from hooks import codex as codex_hook
from hooks.codex import (
    ROLLOUT_SCAN_BYTES,
    RolloutTurn,
    proposes_plan,
    record_event,
    rollout_turn,
)

from ..conftest import dismiss_codex, make_session


@pytest.fixture(autouse=True)
def title_names(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:

    names: dict[str, str] = {}
    monkeypatch.setattr(
        codex._metadata,
        "get",
        lambda ids: {sid: ThreadMetadata(names.get(sid), False) for sid in ids},
    )
    return names


@pytest.fixture(autouse=True)
def _no_host_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TERM_PROGRAM", raising=False)
    monkeypatch.delenv("ITERM_SESSION_ID", raising=False)


def _event(folder: Path, name: str, sid: str = "chat", **fields: object) -> None:
    record_event({"session_id": sid, "hook_event_name": name, **fields}, folder)


def test_codex_title_reaches_the_board(tmp_path: Path, title_names: dict[str, str]) -> None:

    _event(tmp_path, "Stop", cwd="/projects/example")
    (unnamed,) = board_snapshot(codex.list_sessions(tmp_path))["sessions"]
    assert (unnamed["label"], unnamed["short"]) == ("example · chat", None)
    title_names["chat"] = "Plan Codex support and character art"
    board = board_snapshot(codex.list_sessions(tmp_path))
    assert board["sessions"][0]["label"] == title_names["chat"]
    assert board["sessions"][0]["status"] == "done"
    assert board["sessions"][0]["open"] == {"url": "codex://threads/chat"}


def test_codex_hook_lifecycle(tmp_path: Path) -> None:

    payload = {"session_id": "chat-1", "cwd": "/projects/example", "permission_mode": "plan"}
    for event, state, reason in [
        ("SessionStart", AgentState.IDLE, None),
        ("UserPromptSubmit", AgentState.PLANNING, None),
        ("PermissionRequest", AgentState.ATTENTION, AttentionReason.PERMISSION),
        ("PostToolUse", AgentState.PLANNING, None),
        ("Stop", AgentState.ATTENTION, AttentionReason.DONE),
        ("Interrupt", AgentState.IDLE, None),
    ]:
        record_event({**payload, "hook_event_name": event}, tmp_path)
        (session,) = codex.list_sessions(tmp_path)
        assert (session.agent, session.state, session.reason) == (Agent.CODEX, state, reason)
        assert (session.project, session.label_id) == ("example", "at-1")
        assert session.session_id == "codex-chat-1"
    record_event({**payload, "hook_event_name": "SessionEnd"}, tmp_path)
    assert codex.list_sessions(tmp_path) == ()


def test_missing_fields_and_unsafe_ids_are_ignored(tmp_path: Path) -> None:

    for payload in [{}, {"session_id": "../escape", "hook_event_name": "Stop"}]:
        record_event(payload, tmp_path)
    assert codex.list_sessions(tmp_path) == ()
    (tmp_path / "broken.json").write_text("[")
    (tmp_path / "scalar.json").write_text("null")
    assert codex.list_sessions(tmp_path) == ()


@pytest.mark.parametrize("field", ["state", "reason"])
def test_a_state_or_reason_from_a_later_version_hides_the_session(
    tmp_path: Path, field: str
) -> None:
    _event(tmp_path, "Stop")
    path = tmp_path / "chat.json"
    path.write_text(json.dumps(json.loads(path.read_text()) | {field: "later"}))

    assert codex.list_sessions(tmp_path) == ()


def test_permission_text_is_bounded_and_private(tmp_path: Path) -> None:

    command = {"command": "hello\nworld " * 30}
    _event(tmp_path, "PermissionRequest", tool_name="Bash", tool_input=command)
    (session,) = codex.list_sessions(tmp_path)
    assert session.ask and session.ask.startswith("Bash: hello world")
    assert len(session.ask) <= 120
    assert (tmp_path / "chat.json").stat().st_mode & 0o777 == 0o600


def test_dismiss_preserves_newer_work(tmp_path: Path) -> None:

    _event(tmp_path, "Stop")
    assert not dismiss_codex("codex-chat", AgentState.WORKING, None, tmp_path)
    assert codex.list_sessions(tmp_path)
    assert dismiss_codex("codex-chat", AgentState.ATTENTION, AttentionReason.DONE, tmp_path)
    assert codex.list_sessions(tmp_path)[0].dismissed
    _event(tmp_path, "UserPromptSubmit")
    assert not codex.list_sessions(tmp_path)[0].dismissed


@pytest.mark.parametrize(
    ("event", "hidden"),
    [
        ("PreToolUse", True),
        ("PostToolUse", True),
        ("Stop", True),
        ("Interrupt", True),
        ("UserPromptSubmit", False),
        ("PermissionRequest", False),
    ],
)
def test_a_hidden_chat_comes_back_only_for_a_request_or_a_prompt(
    event: str, hidden: bool, tmp_path: Path
) -> None:

    _event(tmp_path, "Stop")
    dismiss_codex("codex-chat", AgentState.ATTENTION, AttentionReason.DONE, tmp_path)

    _event(tmp_path, event, tool_name="Bash")

    assert codex.list_sessions(tmp_path)[0].dismissed is hidden


def test_the_end_of_a_chat_removes_its_mark(tmp_path: Path) -> None:

    _event(tmp_path, "Stop")
    dismiss_codex("codex-chat", AgentState.ATTENTION, AttentionReason.DONE, tmp_path)

    _event(tmp_path, "SessionEnd")

    assert list((tmp_path / "dismissed").iterdir()) == []


def test_sessionstart_during_compaction_keeps_working(tmp_path: Path) -> None:

    _event(tmp_path, "UserPromptSubmit")
    _event(tmp_path, "SessionStart", source="compact")
    (session,) = codex.list_sessions(tmp_path)
    assert session.state is AgentState.WORKING


@pytest.mark.parametrize("sid", ["chat-one", "chat-two"])
def test_codex_desktop_opens_its_own_chat(sid: str) -> None:

    session = make_session(f"codex-{sid}", agent=Agent.CODEX, surface=Surface.APP)
    assert open_target(session) == {"url": f"codex://threads/{sid}"}


@pytest.mark.parametrize(
    "sid", ["", "chat", "codex-", "codex-new", "codex-../new", "codex-x?prompt=hi"]
)
def test_codex_desktop_without_a_valid_chat_id_opens_the_app(sid: str) -> None:

    session = make_session(sid, agent=Agent.CODEX, surface=Surface.APP)
    assert open_target(session) == {"app": "com.openai.codex"}


@pytest.mark.parametrize(
    ("terminal", "tab", "expected"),
    [
        ("iTerm.app", "w0t1p0:tab-1", {"url": "iterm2:reveal?sessionid=tab-1"}),
        ("Apple_Terminal", None, {"app": "com.apple.Terminal"}),
        (None, None, None),
    ],
)
def test_codex_cli_keeps_its_terminal_target(
    terminal: str | None, tab: str | None, expected: dict[str, str] | None
) -> None:

    session = make_session(
        "codex-chat",
        agent=Agent.CODEX,
        surface=Surface.CLI,
        terminal=terminal,
        iterm_session_id=tab,
    )
    assert open_target(session) == expected


def test_the_installer_hooks_exactly_the_events_the_hook_handles() -> None:

    assert codex_install.HOOKED_EVENTS == codex_hook.HOOKED_EVENTS


def test_codex_install_preserves_other_hooks() -> None:

    other = {"hooks": [{"type": "command", "command": "my-formatter"}]}
    original = {"hooks": {"PostToolUse": [other]}, "custom": True}
    merged = merge_settings(original)
    assert merge_settings(merged) == merged
    assert remove_settings(merged) == original
    assert other in merged["hooks"]["PostToolUse"]
    assert all(
        hook.get("statusMessage", "").startswith("Deckmate:")
        for event in merged["hooks"].values()
        for group in event
        for hook in group["hooks"]
        if hook["command"] != "my-formatter"
    )


_OLD_PYTHON = "'/old/my deckmate/.venv/bin/python'"
_OLD_SCRIPT = "'/old/my deckmate/hooks/codex.py'"


@pytest.mark.parametrize(
    "command",
    [
        "exec /old/deckmate/.venv/bin/python /old/deckmate/hooks/codex.py",
        f"exec {_OLD_PYTHON} {_OLD_SCRIPT}",
        f"[ -x {_OLD_PYTHON} ] && [ -f {_OLD_SCRIPT} ] || exit 0; "
        f"exec {_OLD_PYTHON} -I {_OLD_SCRIPT}",
    ],
    ids=["first form", "first form with a space", "current form"],
)
def test_reinstall_replaces_hooks_from_previous_checkout(command: str) -> None:

    old = {"type": "command", "command": command, "statusMessage": "Deckmate: Stop"}
    user = {"type": "command", "command": "my-hook"}
    settings = {"hooks": {"Stop": [{"hooks": [old, user]}]}}
    merged = merge_settings(settings)
    assert all(old not in group["hooks"] for group in merged["hooks"]["Stop"])
    assert remove_settings(merged) == {"hooks": {"Stop": [{"hooks": [user]}]}}


def test_dismiss_keeps_a_newer_completion(tmp_path: Path) -> None:

    _event(tmp_path, "Stop")
    (old,) = codex.list_sessions(tmp_path)
    _event(tmp_path, "Stop")
    assert not dismiss_codex("codex-chat", old.state, old.reason, tmp_path, old.changed_at)
    assert codex.list_sessions(tmp_path)


def test_session_end_removes_only_one_chat_on_shared_host(tmp_path: Path) -> None:

    for sid in ["first", "second"]:
        _event(tmp_path, "UserPromptSubmit", sid)
    assert len(codex.list_sessions(tmp_path)) == 2
    _event(tmp_path, "SessionEnd", "first")
    (remaining,) = codex.list_sessions(tmp_path)
    assert remaining.session_id == "codex-second"


def test_desktop_filter_preserves_untitled_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    for sid in ("real", "temporary", "unresolved", "cli"):
        _event(tmp_path, "Stop", sid, cwd="/projects/example")
    path = tmp_path / "cli.json"
    payload = json.loads(path.read_text())
    payload["terminal"] = "Apple_Terminal"
    path.write_text(json.dumps(payload))
    monkeypatch.setattr(
        codex._metadata,
        "get",
        lambda ids: {
            "real": ThreadMetadata(None, False),
            "temporary": ThreadMetadata("Internal helper", True),
        },
    )
    sessions = codex.list_sessions(tmp_path)
    assert {session.session_id for session in sessions} == {"codex-real", "codex-cli"}
    assert (
        next(session for session in sessions if session.session_id == "codex-real").label_id
        == "real"
    )
    assert len(tuple(tmp_path.glob("*.json"))) == 4


def test_live_codex_waits_record_kind_and_mode_until_answered(tmp_path: Path) -> None:

    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "codex_hooks_tui.jsonl"
    looks = []
    for line in fixture.read_text().splitlines():
        payload = json.loads(line)
        record_event(payload, tmp_path)
        state_file = tmp_path / "chat-1.json"
        if state_file.exists():
            written = json.loads(state_file.read_text())
            looks.append((written["state"], written.get("kind"), written.get("mode")))
    assert looks == [
        ("idle", None, None),
        ("working", None, None),
        ("working", None, None),
        ("working", None, None),
        ("working", None, None),
        ("attention", "permission", "doing"),
        ("working", None, None),
        ("attention", None, None),
        ("working", None, None),
        ("attention", "question", "planning"),
        ("idle", None, None),
    ]


def test_codex_question_ends_on_its_answer(tmp_path: Path) -> None:

    for event in ("PreToolUse", "PostToolUse"):
        _event(tmp_path, event, permission_mode="default", tool_name="request_user_input")
    written = json.loads((tmp_path / "chat.json").read_text())
    assert (written["state"], written["reason"]) == ("working", None)
    assert "kind" not in written and "mode" not in written


def test_the_mode_is_read_from_the_end_of_the_rollout(tmp_path: Path) -> None:

    turn = {"type": "turn_context", "payload": {"collaboration_mode": {"mode": "plan"}}}
    path = tmp_path / "rollout.jsonl"
    filler = json.dumps({"type": "response_item", "payload": {"output": "x" * 1000}}) + "\n"
    path.write_text(
        json.dumps(turn) + "\n" + filler * ((ROLLOUT_SCAN_BYTES - 4096) // len(filler))
    )
    assert rollout_turn(str(path)).plans is True
    path.write_text(json.dumps(turn) + "\n" + filler * (ROLLOUT_SCAN_BYTES // len(filler) + 10))
    assert rollout_turn(str(path)).plans is False


@pytest.mark.parametrize("path", [None, "", 7, "/no/such/rollout.jsonl"])
def test_without_a_rollout_a_session_counts_as_doing(path: object) -> None:
    assert rollout_turn(path).plans is False


def test_rollout_reader_ignores_other_text_that_names_turn_context(tmp_path: Path) -> None:

    plan = {"type": "turn_context", "payload": {"collaboration_mode": {"mode": "plan"}}}
    mention = {"type": "turn_context", "collaboration_mode": {"mode": "default"}}
    noise = {"type": "response_item", "payload": mention}
    path = tmp_path / "rollout.jsonl"
    path.write_text(json.dumps(plan) + "\n" + json.dumps(noise) + "\n")
    assert rollout_turn(str(path)).plans is True


@pytest.mark.parametrize(
    ("message", "proposes"),
    [
        ("<proposed_plan>\n1. Boil water.\n</proposed_plan>", True),
        ("Plan:\r\n<proposed_plan>\r\nsteps\r\n</proposed_plan>\r\n", True),
        ("  <proposed_plan>  \nsteps\n</proposed_plan>", True),
        ("I will use <proposed_plan> next turn.", False),
        ("<proposed_plan>steps on the tag's own line</proposed_plan>", False),
        ("", False),
        (None, False),
        (42, False),
    ],
)
def test_only_a_proposed_plan_tag_on_its_own_line_is_a_proposal(
    message: object, proposes: bool
) -> None:

    assert proposes_plan(message) is proposes


def test_a_plan_proposal_is_read_from_the_latest_turn_of_the_rollout(tmp_path: Path) -> None:

    def turn(mode: str) -> str:
        return json.dumps(
            {"type": "turn_context", "payload": {"collaboration_mode": {"mode": mode}}}
        )

    def tagged(role: str, kind: str) -> str:
        content = [{"type": kind, "text": "<proposed_plan>\nx\n</proposed_plan>"}]
        payload = {"type": "message", "role": role, "content": content}
        return json.dumps({"type": "response_item", "payload": payload})

    item = {"type": "item_completed", "item": {"type": "Plan", "id": "p", "text": "x"}}
    plan = json.dumps({"type": "event_msg", "payload": item})
    said, quoted = tagged("assistant", "output_text"), tagged("user", "input_text")
    path = tmp_path / "rollout.jsonl"
    cases = {
        (turn("plan"), plan): RolloutTurn(plans=True, proposes=True),
        (turn("plan"), said): RolloutTurn(plans=True, proposes=True),
        (turn("plan"), quoted): RolloutTurn(plans=True, proposes=False),
        (turn("default"), said): RolloutTurn(plans=False, proposes=True),
        (said, turn("plan")): RolloutTurn(plans=True, proposes=False),
    }
    for lines, expected in cases.items():
        path.write_text("\n".join(lines) + "\n")
        assert rollout_turn(str(path)) == expected, lines
    assert rollout_turn(str(tmp_path / "missing.jsonl")) == RolloutTurn(
        plans=False, proposes=False
    )


@pytest.mark.parametrize(
    "deep",
    ['"turn_context"', '"Plan"'],
    ids=["turn-context", "plan-item"],
)
def test_a_rollout_line_nested_too_deep_is_skipped(tmp_path: Path, deep: str) -> None:
    turn = {"type": "turn_context", "payload": {"collaboration_mode": {"mode": "plan"}}}
    done = {"type": "event_msg", "payload": {"type": "item_completed", "item": {"type": "Plan"}}}
    nested = f'{{"type":{deep},"payload":' + "[" * 100_000 + "]" * 100_000 + "}"
    path = tmp_path / "rollout.jsonl"
    path.write_text("\n".join([json.dumps(turn), json.dumps(done), nested]) + "\n")

    assert rollout_turn(str(path)) == RolloutTurn(plans=True, proposes=True)


def test_codex_state_file_that_is_a_symlink_is_skipped(tmp_path: Path) -> None:
    state_dir, elsewhere = tmp_path / "state", tmp_path / "elsewhere"
    state_dir.mkdir()
    _event(elsewhere, "Stop", "linked")
    (state_dir / "linked.json").symlink_to(elsewhere / "linked.json")

    assert codex.list_sessions(state_dir) == ()


def test_no_recheck_without_codex_sessions(tmp_path: Path) -> None:
    (tmp_path / "empty").mkdir()
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "notes.txt").write_text("not a state file")

    assert codex.recheck_seconds(tmp_path / "empty") is None
    assert codex.recheck_seconds(tmp_path / "missing") is None
    assert codex.recheck_seconds(tmp_path / "other") is None


def test_recheck_while_a_codex_session_exists(tmp_path: Path) -> None:
    _event(tmp_path, "Stop", "live")

    assert codex.recheck_seconds(tmp_path) == 5.0


def _asked(tmp_path: Path, tool_input: object) -> dict[str, str]:
    _event(tmp_path, "PreToolUse", tool_name="request_user_input", tool_input=tool_input)
    written: dict[str, str] = json.loads((tmp_path / "chat.json").read_text())
    return written


def test_a_codex_question_asks_its_first_question(tmp_path: Path) -> None:
    questions = [{"question": "Tea or\ncoffee?"}, {"question": "Milk?"}]
    written = _asked(tmp_path, {"questions": questions})
    assert (written["kind"], written["ask"]) == ("question", "Tea or coffee?")


@pytest.mark.parametrize(
    "tool_input",
    [
        None,
        "questions",
        {},
        {"description": "Ask the user", "questions": "Tea?"},
        {"questions": []},
        {"questions": ["Tea?"]},
        {"questions": [{"question": 7}]},
        {"questions": [{"question": " \n "}]},
    ],
)
def test_a_codex_question_without_text_asks_nothing(tool_input: object, tmp_path: Path) -> None:
    written = _asked(tmp_path, tool_input)
    assert written["kind"] == "question"
    assert "ask" not in written


def _approval(tmp_path: Path, tool_input: object) -> str:
    _event(tmp_path, "PermissionRequest", tool_name="Bash", tool_input=tool_input)
    ask: str = json.loads((tmp_path / "chat.json").read_text())["ask"]
    return ask


@pytest.mark.parametrize(
    ("tool_input", "ask"),
    [
        ({"command": "rm -r out", "description": "List files"}, "Bash: rm -r out (List files)"),
        ({"command": "ls"}, "Bash: ls"),
        ({"description": "List files"}, "Bash: List files"),
        ({"command": ["rm", "a b"], "description": "List"}, "Bash: rm 'a b' (List)"),
        ({"command": {"x": 1}, "description": "List files"}, "Bash: List files"),
        ({"command": "ls", "description": 7}, "Bash: ls"),
        ({"command": "x" * 100, "description": "y" * 11}, f"Bash: {'x' * 100} ({'y' * 11})"),
        ({"command": "x" * 100, "description": "y" * 12}, f"Bash: {'x' * 100}"),
        ({"command": "x" * 114}, f"Bash: {'x' * 114}"),
        ({"command": "x" * 115}, f"Bash: {'x' * 113}…"),
        ({"description": "y" * 115}, f"Bash: {'y' * 113}…"),
    ],
)
def test_a_codex_request_shows_the_command_first(
    tool_input: object, ask: str, tmp_path: Path
) -> None:
    assert _approval(tmp_path, tool_input) == ask


def test_an_unnamed_codex_session_in_a_worktree_shows_the_repository(tmp_path: Path) -> None:

    admin = tmp_path / "shop" / ".git" / "worktrees" / "tree"
    admin.mkdir(parents=True)
    (admin / "commondir").write_text("../..\n")
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / ".git").write_text(f"gitdir: {admin}\n")
    state = tmp_path / "state"
    _event(state, "Stop", cwd=str(tree))

    (entry,) = board_snapshot(codex.list_sessions(state))["sessions"]

    assert (entry["group"], entry["label"], entry["short"]) == ("shop", "shop · chat", "chat")


def test_two_codex_sessions_of_a_long_project_name_differ_on_the_board(tmp_path: Path) -> None:

    for sid in ("chat-aaaa", "chat-bbbb"):
        _event(tmp_path, "Stop", sid, cwd=f"/x/{'p' * 200}")

    labels = {s["label"] for s in board_snapshot(codex.list_sessions(tmp_path))["sessions"]}
    project = "p" * 72 + "…"
    assert labels == {f"{project} · aaaa", f"{project} · bbbb"}


def test_the_hook_passes_when_deckmate_cannot_be_loaded() -> None:
    script = Path(__file__).resolve().parents[2] / "hooks" / "codex.py"

    result = subprocess.run(
        [sys.executable, "-I", "-S", str(script)], input="{}", capture_output=True, text=True
    )

    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")


def _edit_state(path: Path, **fields: object) -> None:
    path.write_text(json.dumps(json.loads(path.read_text()) | fields))


def test_a_killed_session_stays_away_when_its_process_number_is_reused(tmp_path: Path) -> None:
    _event(tmp_path, "Stop")
    with subprocess.Popen(["/bin/sleep", "30"]) as other:
        try:
            now = time.time()
            _edit_state(tmp_path / "chat.json", pid=other.pid, ts=now - 90)
            assert codex.list_sessions(tmp_path) == ()
            _edit_state(tmp_path / "chat.json", ts=now - 30)
            assert len(codex.list_sessions(tmp_path)) == 1
        finally:
            other.kill()


def test_a_subagents_hook_does_not_bring_a_killed_session_back(tmp_path: Path) -> None:
    _event(tmp_path, "Stop")
    _event(tmp_path, "PreToolUse", agent_id="a1")
    _edit_state(tmp_path / "chat.json", ts=1)
    assert codex.list_sessions(tmp_path) == ()


def test_the_start_of_a_process_is_read_from_macos() -> None:
    before = time.time()
    with subprocess.Popen(["/bin/sleep", "30"]) as process:
        try:
            started = process_start(process.pid)
        finally:
            process.kill()
    assert started is not None
    assert before - 1 < started < time.time() + 1
    assert process_start(process.pid) is None
