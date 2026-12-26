from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from deckmate.install.claude import _HOOK_TIMEOUT_SECONDS

from ..conftest import write_transcript

_SH = Path(__file__).resolve().parents[2] / "hooks" / "deckmate-claude-hooks.sh"


_REAL_PATH = "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"


def _fake_launchctl(tmp_root: Path, *, running: bool, bin_dir: Path | None = None) -> str:
    bin_dir = bin_dir or tmp_root / "stub-bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    pid_line = '\t"PID" = 4242;\n' if running else ""
    stub = bin_dir / "launchctl"
    stub.write_text(f"#!/bin/sh\nprintf '{{\\n{pid_line}}};\\n'\nexit 0\n")
    stub.chmod(0o755)
    return f"{bin_dir}:{_REAL_PATH}"


def _run(
    state: str,
    stdin: str,
    tmp_root: Path,
    projects: Path | None = None,
    *,
    daemon: bool = True,
    reason: str | None = None,
    extra_env: dict[str, str] | None = None,
    bin_dir: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": _fake_launchctl(tmp_root, running=daemon, bin_dir=bin_dir),
        "DECK_STATE_DIR": str(tmp_root),
        **(extra_env or {}),
    }
    if projects is not None:
        env["DECK_PROJECTS_DIR"] = str(projects)
    argv = [str(_SH), state] if reason is None else [str(_SH), state, reason]
    return subprocess.run(
        argv,
        input=stdin,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def test_writes_per_session_file(tmp_path: Path) -> None:
    payload = json.dumps({"session_id": "abc123"})
    result = _run("working", payload, tmp_path)
    assert result.returncode == 0, result.stderr
    written = json.loads((tmp_path / "sessions" / "abc123.json").read_text())
    assert written["state"] == "working"


def test_concurrent_writes_for_one_session_all_land(tmp_path: Path) -> None:
    payload = json.dumps({"session_id": "race"})
    procs = [
        subprocess.Popen(
            [str(_SH), "working"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env={"PATH": _fake_launchctl(tmp_path, running=True), "DECK_STATE_DIR": str(tmp_path)},
        )
        for _ in range(24)
    ]
    for proc in procs:
        proc.communicate(input=payload)

    written = json.loads((tmp_path / "sessions" / "race.json").read_text())
    assert written["state"] == "working"
    leftovers = list((tmp_path / "sessions").glob("*.tmp*"))
    assert not leftovers, f"temp files left behind: {leftovers}"
    errors = tmp_path / "hook-errors.log"
    assert not errors.exists(), f"a concurrent write failed: {errors.read_text()}"


def test_every_state_the_hook_writes_parses_back_into_the_enum(tmp_path: Path) -> None:
    from deckmate.sources.agents.claude import _read_hook_state
    from deckmate.state import AgentState

    cases = {
        ("working", None): AgentState.WORKING,
        ("working", "plan"): AgentState.PLANNING,
        ("attention", None): AgentState.ATTENTION,
        ("idle", None): AgentState.IDLE,
    }
    for (state, perm), expected in cases.items():
        payload: dict[str, str] = {"session_id": "roundtrip"}
        if perm is not None:
            payload["permission_mode"] = perm
        _run(state, json.dumps(payload), tmp_path)

        hook = _read_hook_state(tmp_path / "sessions", "roundtrip")
        parsed = None if hook is None else hook.state
        assert parsed is expected, f"hook wrote {state!r} (perm={perm!r}); reader saw {parsed}"


@pytest.mark.parametrize(
    ("state", "permission_mode", "recorded"),
    [
        ("working", "plan", "planning"),
        ("attention", "plan", "attention"),
        ("working", "default", "working"),
    ],
    ids=["working in plan mode", "waiting in plan mode", "working otherwise"],
)
def test_only_working_in_plan_mode_is_recorded_as_planning(
    state: str, permission_mode: str, recorded: str, tmp_path: Path
) -> None:
    payload = json.dumps({"session_id": "abc123", "permission_mode": permission_mode})

    result = _run(state, payload, tmp_path)

    assert result.returncode == 0, result.stderr
    written = json.loads((tmp_path / "sessions" / "abc123.json").read_text())
    assert written["state"] == recorded


def test_session_end_removes_file(tmp_path: Path) -> None:
    payload = json.dumps({"session_id": "abc123"})
    _run("working", payload, tmp_path)
    _run("end", payload, tmp_path)
    assert not (tmp_path / "sessions" / "abc123.json").exists()


def test_missing_session_id_writes_nothing_and_exits_cleanly(tmp_path: Path) -> None:
    result = _run("working", "{}", tmp_path)

    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "sessions").exists()
    assert not (tmp_path / "claude-state.json").exists()


def test_path_traversal_session_id_does_not_crash_or_escape(tmp_path: Path) -> None:
    payload = json.dumps({"session_id": "../../etc/evil"})
    result = _run("working", payload, tmp_path)
    assert result.returncode == 0, result.stderr

    escaped = tmp_path.parent / "etc" / "evil.json"
    assert not escaped.exists()

    sessions_dir = tmp_path / "sessions"
    if sessions_dir.exists():
        for written in sessions_dir.iterdir():
            assert written.parent == sessions_dir


def test_missing_state_arg_is_a_safe_noop(tmp_path: Path) -> None:
    result = subprocess.run(
        [str(_SH)],
        input="{}",
        capture_output=True,
        text=True,
        env={
            "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
            "DECK_STATE_DIR": str(tmp_path),
        },
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "claude-state.json").exists()
    assert not (tmp_path / "sessions").exists()


def _prompt(sid: str, text: str, cwd: str = "/x/deckmate") -> str:
    return json.dumps({"session_id": sid, "prompt": text, "cwd": cwd})


def test_a_prompt_mentioning_rename_does_not_flag(tmp_path: Path) -> None:
    _run("working", _prompt("s2", "what does /rename do?"), tmp_path, tmp_path / "p")

    assert not (tmp_path / "renamed" / "s2").exists()


def test_no_prompt_prints(tmp_path: Path) -> None:
    projects = tmp_path / "p"
    write_transcript(projects, "/x/deckmate", "s5", {"type": "user", "message": "hi"})

    results = [
        _run("working", _prompt("s5", text), tmp_path, projects)
        for text in ("hello", "again", "and again")
    ]

    assert [r.stdout.strip() for r in results] == ["", "", ""]


def test_session_end_clears_the_rename_flag(tmp_path: Path) -> None:
    projects = tmp_path / "p"
    write_transcript(projects, "/x/deckmate", "s7", {"type": "user", "message": "hi"})
    _run("working", _prompt("s7", "/rename x"), tmp_path, projects)
    assert (tmp_path / "renamed" / "s7").exists()

    _run("end", json.dumps({"session_id": "s7"}), tmp_path, projects)

    assert not (tmp_path / "renamed" / "s7").exists()


def test_state_is_still_written_on_a_prompt(tmp_path: Path) -> None:
    projects = tmp_path / "p"
    write_transcript(projects, "/x/deckmate", "s8", {"type": "user", "message": "hi"})

    _run("working", _prompt("s8", "hello"), tmp_path, projects)

    written = json.loads((tmp_path / "sessions" / "s8.json").read_text())
    assert written["state"] == "working"


def _permission_request(session_id: str, permission_mode: str) -> str:
    return json.dumps(
        {
            "session_id": session_id,
            "hook_event_name": "PermissionRequest",
            "permission_mode": permission_mode,
            "cwd": "/a",
            "prompt": "hi",
            "tool_name": "Bash",
            "tool_input": {"command": "ls"},
        }
    )


def test_a_newline_in_permission_mode_changes_no_other_key(tmp_path: Path) -> None:
    result = _run(
        "attention",
        _permission_request("s1", "default\nx"),
        tmp_path,
        tmp_path / "p",
        reason="permission",
    )
    assert result.returncode == 0, result.stderr

    written = json.loads((tmp_path / "sessions" / "s1.json").read_text())
    assert written["state"] == "attention"
    assert written.get("reason") == "permission"
    assert written.get("ask") == "Bash: ls"


def test_a_newline_in_session_id_writes_no_invalid_state_file(tmp_path: Path) -> None:
    result = _run(
        "attention",
        _permission_request("s1\nzz", "default"),
        tmp_path,
        tmp_path / "p",
        reason="permission",
    )
    assert result.returncode == 0, result.stderr

    for state_file in (tmp_path / "sessions").rglob("*"):
        if state_file.is_file():
            json.loads(state_file.read_text())


_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _bound_args(event: str, payload: dict[str, object]) -> list[str] | None:
    from deckmate.install.claude import _SH as BOUND_SH
    from deckmate.install.claude import build_hooks

    for entry in build_hooks(interrupt=True).get(event, []):
        matcher = entry.get("matcher")
        if matcher not in (None, payload.get("tool_name"), payload.get("notification_type")):
            continue
        command: str = entry["hooks"][0]["command"]
        args = command.split(BOUND_SH, 1)[1].split()
        if args[0] != "said":
            return args
    return None


def test_a_delayed_notification_keeps_the_kind_and_mode_of_its_request(tmp_path: Path) -> None:
    looks = []
    for line in (_FIXTURES / "claude_hooks_tui_plan.jsonl").read_text().splitlines():
        payload = json.loads(line)
        args = _bound_args(payload["hook_event_name"], payload)
        if args is None:
            continue
        state, *reason = args
        _run(state, line, tmp_path, reason=reason[0] if reason else None)
        written = json.loads((tmp_path / "sessions" / "s1.json").read_text())
        if written.get("reason") == "permission" or payload.get("tool_name") == "AskUserQuestion":
            looks.append(
                (
                    payload["hook_event_name"],
                    written["state"],
                    written.get("kind"),
                    written.get("mode"),
                )
            )
    assert looks == [
        ("PreToolUse", "planning", None, None),
        ("PermissionRequest", "attention", "question", "planning"),
        ("Notification", "attention", "question", "planning"),
        ("PostToolUse", "planning", None, None),
        ("PermissionRequest", "attention", "permission", "planning"),
        ("Notification", "attention", "permission", "planning"),
        ("PermissionRequest", "attention", "permission", "doing"),
        ("Notification", "attention", "permission", "doing"),
        ("PreToolUse", "working", None, None),
        ("PermissionRequest", "attention", "question", "doing"),
        ("Notification", "attention", "question", "doing"),
        ("PostToolUse", "working", None, None),
        ("PreToolUse", "working", None, None),
        ("PermissionRequest", "attention", "question", "doing"),
        ("Notification", "attention", "question", "doing"),
    ]


@pytest.mark.parametrize("session_id", [".hidden", "a.b", "a" * 129, ""])
def test_hook_drops_an_id_outside_the_pattern(session_id: str, tmp_path: Path) -> None:
    result = _run("working", json.dumps({"session_id": session_id}), tmp_path)

    assert result.returncode == 0, result.stderr
    assert list(tmp_path.rglob("*.json")) == []


def test_working_event_spawns_at_most_three_processes(tmp_path: Path) -> None:
    state_root, shims, spawned_log = tmp_path / "state", tmp_path / "shims", tmp_path / "spawned"
    state_root.mkdir()
    shims.mkdir()
    for name in ("jq", "date", "mv", "mkdir", "cat", "base64", "rm", "tr", "sed", "cut", "touch"):
        real = shutil.which(name, path=_REAL_PATH)
        assert real, f"{name} not found on the test PATH"
        shim = shims / name
        shim.write_text(f'#!/bin/sh\necho {name} >>"{spawned_log}"\nexec {real} "$@"\n')
        shim.chmod(0o755)
    payload = json.dumps(
        {
            "session_id": "warm",
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": "ls"},
        }
    )
    counted = tmp_path / "counted.sh"
    script = _SH.read_text().replace("export PATH=", f"export PATH={shims}:")
    counted.write_text(script)
    counted.chmod(0o755)
    env = {"DECK_STATE_DIR": str(state_root)}

    def run_hook() -> subprocess.CompletedProcess[str]:
        argv = [str(counted), "working"]
        return subprocess.run(argv, input=payload, capture_output=True, text=True, env=env)

    assert run_hook().returncode == 0
    spawned_log.unlink(missing_ok=True)
    assert run_hook().returncode == 0

    spawned = spawned_log.read_text().split()
    assert set(spawned) == {"cat", "jq", "mv"}, spawned
    assert len(spawned) <= 3, spawned


def _question_request(tool_input: object) -> str:
    return json.dumps(
        {
            "session_id": "s1",
            "hook_event_name": "PermissionRequest",
            "tool_name": "AskUserQuestion",
            "tool_input": tool_input,
        }
    )


def _notify_after(tool_input: object, tmp_path: Path) -> dict[str, str]:
    notification = {
        "session_id": "s1",
        "hook_event_name": "Notification",
        "message": "Claude needs your permission to use AskUserQuestion",
    }
    for stdin in (_question_request(tool_input), json.dumps(notification)):
        result = _run("attention", stdin, tmp_path, reason="permission")
        assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    written: dict[str, str] = json.loads((tmp_path / "sessions" / "s1.json").read_text())
    return written


def test_a_question_request_asks_its_first_question(tmp_path: Path) -> None:
    questions = [{"question": "Tea or\ncoffee?"}, {"question": "Milk?"}]
    written = _notify_after({"questions": questions}, tmp_path)
    assert (written["kind"], written["ask"]) == ("question", "Tea or coffee?")


@pytest.mark.parametrize(
    "tool_input",
    [
        None,
        "questions",
        {},
        {"questions": "Tea?"},
        {"questions": []},
        {"questions": ["Tea?"]},
        {"questions": [{"question": 7}]},
        {"questions": [{"question": " \n "}]},
    ],
)
def test_a_question_without_text_asks_nothing(tool_input: object, tmp_path: Path) -> None:
    written = _notify_after(tool_input, tmp_path)
    assert written["kind"] == "question"
    assert "ask" not in written


_LONG_TEXT = "    x = 1\n" * 15_000


def _shown_ask(tool_input: object, tmp_path: Path) -> str:
    request = {"session_id": "s1", "tool_name": "Bash", "tool_input": tool_input}
    started = time.monotonic()
    result = _run("attention", json.dumps(request), tmp_path, reason="permission")
    assert result.returncode == 0
    assert time.monotonic() - started < _HOOK_TIMEOUT_SECONDS
    ask: str = json.loads((tmp_path / "sessions" / "s1.json").read_text())["ask"]
    return ask


@pytest.mark.parametrize(
    ("command", "ask"),
    [
        (_LONG_TEXT, "Bash: " + ("x = 1 " * 19)[:113] + "…"),
        ("ls" + " " * 2_000 + "; pwd", "Bash: ls …"),
        ("\n" * 2_000 + "ls  -l\n", "Bash: ls -l"),
    ],
    ids=["code", "padding inside", "padding before"],
)
def test_a_very_long_command_is_recorded_in_time(command: str, ask: str, tmp_path: Path) -> None:
    assert _shown_ask({"command": command}, tmp_path) == ask


def test_a_very_long_recap_is_recorded_in_time(tmp_path: Path) -> None:
    recap = " " * 2_000 + "Built it.\nThen" + _LONG_TEXT
    payload = {"session_id": "s1", "tool_input": {"recap": recap}}
    started = time.monotonic()
    result = _run("said", json.dumps(payload), tmp_path)
    assert result.returncode == 0
    assert time.monotonic() - started < _HOOK_TIMEOUT_SECONDS
    assert (tmp_path / "said" / "s1").read_text() == "Built it."


@pytest.mark.parametrize(
    ("recap", "said"),
    [
        ("Built it. Then more.", "Built it."),
        ("Is it done? Yes.", "Is it done?"),
        ("Done! More.", "Done!"),
        ("v1.2 is out now", "v1.2 is out now"),
        ("It wraps\n  here. Then.", "It wraps here."),
        ("é" * 130, "é" * 119 + "…"),
    ],
    ids=["period", "question", "exclamation", "version number", "wrapped", "too long"],
)
def test_the_line_is_the_recaps_first_sentence(recap: str, said: str, tmp_path: Path) -> None:
    payload = {"session_id": "s1", "tool_input": {"recap": recap}}

    result = _run("said", json.dumps(payload), tmp_path)

    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert (tmp_path / "said" / "s1").read_text() == said


@pytest.mark.parametrize(
    ("tool_input", "noted"),
    [
        ({}, False),
        ({"recap": ""}, False),
        ({"recap": " \n "}, False),
        ({"recap": 5}, False),
        ("text", True),
    ],
    ids=["no recap", "empty", "blank", "not text", "unreadable"],
)
def test_a_recap_with_no_line_keeps_the_earlier_one(
    tool_input: object, noted: bool, tmp_path: Path
) -> None:
    line = tmp_path / "said" / "s1"
    line.parent.mkdir()
    line.write_text("Old line.")

    result = _run("said", json.dumps({"session_id": "s1", "tool_input": tool_input}), tmp_path)

    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert line.read_text() == "Old line."
    assert list(line.parent.iterdir()) == [line]
    notes = tmp_path / "hook-errors.log"
    assert notes.exists() is noted
    if noted:
        assert "could not read the wrap_up recap for s1 (line unchanged)" in notes.read_text()


def test_a_line_that_cannot_be_saved_is_noted_and_leaves_no_temp_file(tmp_path: Path) -> None:
    target = tmp_path / "said" / "s1"
    target.mkdir(parents=True)
    target.chmod(0o500)
    payload = {"session_id": "s1", "tool_input": {"recap": "Built it."}}

    result = _run("said", json.dumps(payload), tmp_path)

    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert list((tmp_path / "said").iterdir()) == [target]
    assert "(line lost)" in (tmp_path / "hook-errors.log").read_text()


def test_a_recap_without_a_session_id_writes_nothing(tmp_path: Path) -> None:
    result = _run("said", json.dumps({"tool_input": {"recap": "Built it."}}), tmp_path)

    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert not (tmp_path / "said").exists()
    assert not (tmp_path / "hook-errors.log").exists()


_HALF_EMOJI = r"\ud83d"


@pytest.mark.parametrize(
    ("command", "ask"),
    [
        (_HALF_EMOJI, "Bash: \ufffd"),
        (f"echo {_HALF_EMOJI} && ls", "Bash: echo \ufffd && ls"),
        (rf"echo {_HALF_EMOJI}{_HALF_EMOJI}\ude00", "Bash: echo \ufffd\U0001f600"),
        (rf"echo \\{_HALF_EMOJI}", "Bash: echo \\\ufffd"),
        (rf"{_HALF_EMOJI}; echo \{_HALF_EMOJI}", "Bash: \ufffd; echo \\ud83d"),
        (_HALF_EMOJI * 30_000, "Bash: " + "\ufffd" * 113 + "…"),
    ],
    ids=["alone", "inside", "before a whole one", "after a backslash", "as plain text", "many"],
)
def test_a_request_with_half_an_emoji_is_recorded(command: str, ask: str, tmp_path: Path) -> None:
    payload = '{"session_id": "s1", "tool_name": "Bash", "tool_input": {"command": "%s"}}'
    started = time.monotonic()
    result = _run("attention", payload % command, tmp_path, reason="permission")
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert time.monotonic() - started < _HOOK_TIMEOUT_SECONDS
    written = json.loads((tmp_path / "sessions" / "s1.json").read_text())
    assert (written["state"], written["ask"]) == ("attention", ask)
    assert not (tmp_path / "hook-errors.log").exists()


def test_an_unreadable_payload_leaves_one_note_without_its_text(tmp_path: Path) -> None:
    result = _run("working", '{"session_id": "s1", "prompt": "secret', tmp_path)
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    notes = (tmp_path / "hook-errors.log").read_text().splitlines()
    assert len(notes) == 1
    assert "could not read a hook payload" in notes[0]
    assert "secret" not in notes[0]
    assert not (tmp_path / "sessions").exists()


def test_a_plan_approval_asks_whether_to_implement_it(tmp_path: Path) -> None:
    lines = (_FIXTURES / "claude_hooks_tui_plan.jsonl").read_text().splitlines()
    request = next(
        i
        for i, payload in enumerate(map(json.loads, lines))
        if payload["hook_event_name"] == "PermissionRequest"
        and payload["tool_name"] == "ExitPlanMode"
    )
    for line in lines[request : request + 2]:
        _run("attention", line, tmp_path, reason="permission")
        written = json.loads((tmp_path / "sessions" / "s1.json").read_text())
        assert (written["ask"], written["mode"]) == ("Implement this plan?", "planning")


def test_the_hook_runs_nothing_from_the_session(tmp_path: Path) -> None:
    ran, tools, startup = tmp_path / "ran", tmp_path / "tools", tmp_path / "startup.sh"
    (tmp_path / "state").mkdir()
    tools.mkdir()
    for name in ("bash", "cat", "jq", "date", "mv", "mkdir", "rm", "base64", "perl"):
        (tools / name).write_text(f'#!/bin/sh\necho {name} >>"{ran}"\n')
        (tools / name).chmod(0o755)
    startup.write_text(f'echo startup >>"{ran}"\n')
    env = {
        "PATH": f"{tools}:{_REAL_PATH}",
        "BASH_ENV": str(startup),
        "BASH_FUNC_jq%%": f'() {{ echo function >>"{ran}"; }}',
        "DECK_STATE_DIR": str(tmp_path / "state"),
    }
    payload = '{"session_id": "s1", "prompt": "half \\ud83d"}'

    result = subprocess.run([str(_SH), "working"], input=payload, text=True, env=env)

    assert result.returncode == 0
    assert (tmp_path / "state" / "sessions" / "s1.json").exists()
    assert not ran.exists()


def test_two_requests_in_a_row_have_their_own_time(tmp_path: Path) -> None:
    times = []
    for _ in range(3):
        _run("attention", _permission_request("s1", "default"), tmp_path, reason="permission")
        times.append(json.loads((tmp_path / "sessions" / "s1.json").read_text())["ts"])

    assert times == sorted(set(times))
    assert abs(time.time() - times[-1]) < 60


def test_a_notification_leaves_the_request_it_repeats_untouched(tmp_path: Path) -> None:
    _run("attention", _permission_request("s1", "default"), tmp_path, reason="permission")
    before = (tmp_path / "sessions" / "s1.json").read_bytes()
    notification = {"session_id": "s1", "hook_event_name": "Notification", "message": "Waiting"}

    _run("attention", json.dumps(notification), tmp_path, reason="permission")

    assert (tmp_path / "sessions" / "s1.json").read_bytes() == before


def test_a_notification_with_no_open_request_is_recorded(tmp_path: Path) -> None:
    notification = {"session_id": "s1", "hook_event_name": "Notification", "message": "Waiting"}

    _run("attention", json.dumps(notification), tmp_path, reason="permission")

    written = json.loads((tmp_path / "sessions" / "s1.json").read_text())
    assert (written["reason"], written["ask"]) == ("permission", "Waiting")


@pytest.mark.parametrize(
    ("event", "state", "reason", "hidden"),
    [
        ("PreToolUse", "working", None, True),
        ("Stop", "attention", "done", True),
        ("StopFailure", "attention", "error", True),
        ("UserPromptSubmit", "working", None, False),
        ("PermissionRequest", "attention", "permission", False),
        ("SessionEnd", "end", None, False),
    ],
)
def test_a_hidden_session_comes_back_only_for_a_request_or_a_prompt(
    event: str, state: str, reason: str | None, hidden: bool, tmp_path: Path
) -> None:
    mark = tmp_path / "dismissed" / "s1"
    mark.parent.mkdir()
    mark.touch()

    _run(
        state,
        json.dumps({"session_id": "s1", "hook_event_name": event}),
        tmp_path,
        reason=reason,
    )

    assert mark.exists() is hidden


def _batch(agent: str | None = None) -> str:
    payload: dict[str, object] = {"session_id": "s1", "hook_event_name": "PostToolBatch"}
    if agent:
        payload["agent_id"] = agent
    return json.dumps({**payload, "tool_calls": [{"tool_response": "line\n" * 50_000}]})


def test_the_end_of_an_approved_tool_ends_the_request(tmp_path: Path) -> None:
    _run("attention", _permission_request("s1", "default"), tmp_path, reason="permission")

    _run("resume", _batch(), tmp_path)

    written = json.loads((tmp_path / "sessions" / "s1.json").read_text())
    assert (written["state"], written.get("reason")) == ("working", None)


def test_the_end_of_another_agents_tools_keeps_the_request(tmp_path: Path) -> None:
    _run("attention", _permission_request("s1", "default"), tmp_path, reason="permission")
    before = (tmp_path / "sessions" / "s1.json").read_bytes()

    _run("resume", _batch("a1"), tmp_path)

    assert (tmp_path / "sessions" / "s1.json").read_bytes() == before


def test_the_end_of_tools_writes_nothing_without_an_open_request(tmp_path: Path) -> None:
    _run("attention", json.dumps({"session_id": "s1"}), tmp_path, reason="done")
    before = (tmp_path / "sessions" / "s1.json").read_bytes()

    _run("resume", _batch(), tmp_path)

    assert (tmp_path / "sessions" / "s1.json").read_bytes() == before


def test_a_session_id_far_into_the_payload_still_ends_the_request(tmp_path: Path) -> None:
    _run("attention", _permission_request("s1", "default"), tmp_path, reason="permission")
    late = {"tool_calls": ["x" * 3000], "session_id": "s1", "hook_event_name": "PostToolBatch"}

    _run("resume", json.dumps(late), tmp_path)

    assert json.loads((tmp_path / "sessions" / "s1.json").read_text())["state"] == "working"
