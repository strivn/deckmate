import copy
import json
import os
import shlex
import stat
from pathlib import Path
from typing import Any

import pytest

from deckmate import identity
from deckmate.install.claude import (
    _DECKMATE_TAG,
    _SH,
    _WRAP_UP_TOOL,
    build_hooks,
    claude_has_interrupt,
    merge_settings,
    plugin_hooks_json,
    remove_settings,
)
from deckmate.install.config import (
    backup_then_write,
    read_settings,
    replace_settings,
    write_atomic,
)

pytestmark = pytest.mark.usefixtures("real_state_root")


def _is_deckmate_entry(entry: dict[str, Any]) -> bool:
    return "hooks" not in remove_settings({"hooks": {"Stop": [entry]}})


_ENV_PREFIX = f"DECK_STATE_DIR={shlex.quote(str(identity.STATE_ROOT))} "


def test_hook_commands_pass_the_state_root_to_the_shell_script() -> None:
    out = merge_settings({})
    command: str = out["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]

    assert command.startswith(_ENV_PREFIX)
    assert command.endswith(f"{_SH} working")


def test_every_event_routes_through_the_one_hook_script() -> None:
    out = merge_settings({})

    for event, entries in out["hooks"].items():
        for entry in entries:
            for hook in entry["hooks"]:
                assert "deckmate-claude-hooks.sh" in hook["command"], event
            assert entry["deckmate"] == _DECKMATE_TAG


_GONE = "DECK_STATE_DIR=/gone/state /gone/hooks/deckmate-claude-hooks.sh start"


def test_merge_strips_deckmate_entries_from_events_it_no_longer_uses() -> None:
    stale = {
        "hooks": {
            "SessionStart": [
                {
                    "deckmate": _DECKMATE_TAG,
                    "hooks": [{"type": "command", "command": _GONE}],
                }
            ]
        }
    }

    out = merge_settings(stale)

    assert "SessionStart" not in out["hooks"]


def test_merge_keeps_user_entries_on_events_deckmate_dropped() -> None:
    mine = {"hooks": [{"type": "command", "command": "user-own.sh"}]}
    stale = {
        "hooks": {
            "SessionStart": [
                {
                    "deckmate": _DECKMATE_TAG,
                    "hooks": [{"type": "command", "command": _GONE}],
                },
                mine,
            ]
        }
    }

    out = merge_settings(stale)

    assert out["hooks"]["SessionStart"] == [mine]


def test_uninstall_leaves_nothing_behind() -> None:
    assert remove_settings(merge_settings({})) == {}


def test_merge_adds_claude_state_hooks_for_each_event() -> None:
    out = merge_settings({})
    events = set(out["hooks"])
    assert {"UserPromptSubmit", "PreToolUse", "Stop", "Notification", "SessionEnd"} <= events


def test_hook_commands_carry_expected_state_args() -> None:
    out = merge_settings({})

    def _command(event: str) -> str:
        entry: dict[str, Any] = out["hooks"][event][0]
        cmd: str = entry["hooks"][0]["command"]
        return cmd

    def _state(event: str) -> str:
        return _command(event).split(_SH, 1)[1].split()[0]

    assert _state("SessionEnd") == "end"
    assert _state("Stop") == "attention"


def test_merge_is_idempotent() -> None:
    once = merge_settings({})
    twice = merge_settings(once)
    assert once == twice


def test_merge_preserves_existing_unrelated_hooks() -> None:
    existing: dict[str, Any] = {
        "hooks": {
            "SubagentStart": [
                {"matcher": "Edit|Write", "hooks": [{"type": "command", "command": "ruff ..."}]}
            ]
        }
    }
    out = merge_settings(existing)
    assert out["hooks"]["SubagentStart"] == existing["hooks"]["SubagentStart"]


def test_merge_preserves_all_non_hook_settings() -> None:
    existing: dict[str, Any] = {
        "model": "opus",
        "permissions": {"allow": ["Bash(git:*)"], "deny": ["Bash(rm:*)"]},
        "env": {"FOO": "bar"},
        "statusLine": {"type": "command", "command": "my-statusline.sh"},
        "hooks": {
            "SubagentStart": [
                {"matcher": "Edit", "hooks": [{"type": "command", "command": "ruff"}]}
            ]
        },
    }
    original = copy.deepcopy(existing)
    out = merge_settings(existing)

    assert existing == original
    for key in ("model", "permissions", "env", "statusLine"):
        assert out[key] == original[key]
    assert set(out) == set(original)
    assert out["hooks"]["SubagentStart"] == original["hooks"]["SubagentStart"]


def test_merge_keeps_existing_hooks_and_adds_deckmate_on_shared_and_new_events() -> None:
    existing: dict[str, Any] = {
        "hooks": {
            "PreToolUse": [
                {"matcher": "Bash", "hooks": [{"type": "command", "command": "audit.sh"}]}
            ],
            "SubagentStart": [
                {"matcher": "Edit", "hooks": [{"type": "command", "command": "ruff"}]}
            ],
            "SessionStart": [{"hooks": [{"type": "command", "command": "greet.sh"}]}],
        }
    }
    original = copy.deepcopy(existing)
    out = merge_settings(existing)

    for event, entries in original["hooks"].items():
        for entry in entries:
            assert entry in out["hooks"][event]

    for event in build_hooks():
        assert any(_is_deckmate_entry(e) for e in out["hooks"][event])

    pre = out["hooks"]["PreToolUse"]
    assert [e for e in pre if not _is_deckmate_entry(e)] == original["hooks"]["PreToolUse"]
    assert [e for e in pre if _is_deckmate_entry(e)] == build_hooks()["PreToolUse"]
    assert len(pre) == 3

    assert out["hooks"]["SubagentStart"] == original["hooks"]["SubagentStart"]
    assert not any(_is_deckmate_entry(e) for e in out["hooks"]["SubagentStart"])


def test_notification_hook_matches_permission_prompt() -> None:
    out = merge_settings({})
    notif: list[dict[str, Any]] = out["hooks"]["Notification"]
    assert any(entry.get("matcher") == "permission_prompt" for entry in notif)


def test_merge_handles_non_dict_hooks_value() -> None:
    out = merge_settings({"hooks": []})
    events = set(out["hooks"])
    assert {"UserPromptSubmit", "PreToolUse", "Stop", "Notification", "SessionEnd"} <= events


def test_installed_commands_pass_states_the_reader_understands() -> None:
    from deckmate.state import AgentState

    known = {s.value for s in AgentState} | {"end", "leave", "resume"}
    said_on: list[str] = []
    for event, entries in build_hooks().items():
        for entry in entries:
            for hook in entry["hooks"]:
                args = hook["command"].split(_SH, 1)[1].split()
                if entry.get("matcher") == _WRAP_UP_TOOL:
                    assert args == ["said"], f"{event} wrap_up entry passes {args!r}"
                    said_on.append(event)
                else:
                    assert args[0] in known, f"{event} passes unknown state {args[0]!r}"
    assert said_on == ["PreToolUse"]


def test_merge_rejects_a_non_dict_settings_document() -> None:
    with pytest.raises(TypeError):
        merge_settings([])  # type: ignore[arg-type]


def test_merge_handles_non_list_event_value() -> None:
    out = merge_settings({"hooks": {"UserPromptSubmit": {"command": "mine"}}})

    entries = out["hooks"]["UserPromptSubmit"]
    assert isinstance(entries, list)
    assert any(_is_deckmate_entry(entry) for entry in entries)


def test_merge_handles_non_list_event_value_on_an_unused_event() -> None:
    existing: dict[str, Any] = {"hooks": {"PreCompact": {"command": "mine"}}}

    out = merge_settings(existing)

    assert out["hooks"]["PreCompact"] == {"command": "mine"}


def test_remove_strips_all_deckmate_entries() -> None:
    merged = merge_settings({})
    out = remove_settings(merged)
    assert "hooks" not in out


def test_remove_is_inverse_of_merge_on_empty() -> None:
    assert remove_settings(merge_settings({})) == {}


def test_remove_preserves_unrelated_hooks() -> None:
    existing: dict[str, Any] = {
        "hooks": {
            "PostToolUse": [
                {"matcher": "Edit|Write", "hooks": [{"type": "command", "command": "ruff ..."}]}
            ]
        }
    }
    out = remove_settings(merge_settings(existing))
    assert out == existing


def test_remove_drops_emptied_event_but_keeps_shared_event() -> None:
    user_stop = {"hooks": [{"type": "command", "command": "my-own-stop-hook"}]}
    existing: dict[str, Any] = {"hooks": {"Stop": [user_stop]}}
    out = remove_settings(merge_settings(existing))
    assert out["hooks"]["Stop"] == [user_stop]
    assert "UserPromptSubmit" not in out["hooks"]


def test_remove_on_clean_settings_is_noop() -> None:
    existing: dict[str, Any] = {"model": "opus", "hooks": {"PostToolUse": [{"hooks": []}]}}
    assert remove_settings(existing) == existing


def test_remove_handles_missing_and_non_dict_hooks() -> None:
    assert remove_settings({"model": "opus"}) == {"model": "opus"}
    assert remove_settings({"hooks": []}) == {"hooks": []}


_LOOKALIKE = {
    "matcher": "Bash",
    "hooks": [{"type": "command", "command": "/home/me/my-claude_state.sh-wrapper.sh run"}],
}


def test_merge_preserves_lookalike_user_hook() -> None:
    existing: dict[str, Any] = {"hooks": {"PreToolUse": [_LOOKALIKE]}}
    out = merge_settings(existing)
    assert _LOOKALIKE in out["hooks"]["PreToolUse"]
    assert not _is_deckmate_entry(_LOOKALIKE)


def test_remove_preserves_lookalike_user_hook() -> None:
    existing: dict[str, Any] = {"hooks": {"PreToolUse": [_LOOKALIKE]}}
    out = remove_settings(merge_settings(existing))
    assert out == existing


_OTHER_CHECKOUT = f"{_ENV_PREFIX}'/old clone/hooks/deckmate-claude-hooks.sh' working"


@pytest.mark.parametrize("change", [merge_settings, remove_settings])
def test_the_hooks_of_another_checkout_go_even_without_their_tag(change: Any) -> None:
    entry = {"hooks": [{"type": "command", "command": _OTHER_CHECKOUT, "timeout": 5}]}

    out = change({"hooks": {"UserPromptSubmit": [entry]}})

    ours = {"UserPromptSubmit": build_hooks()["UserPromptSubmit"]}
    left = {k: v for k, v in out.get("hooks", {}).items() if k == "UserPromptSubmit"}
    assert left == (ours if change is merge_settings else {})


@pytest.mark.parametrize(
    "command",
    [
        f"{_OTHER_CHECKOUT} && say done",
        f"{_OTHER_CHECKOUT}; say done",
        "DECK_STATE_DIR=/home/me/state /old/hooks/deckmate-claude-hooks.sh working",
        f"{_ENV_PREFIX}/home/me/bin/deckmate-claude-hooks.sh working",
        f"{_ENV_PREFIX}/home/me/hooks/my-deckmate-claude-hooks.sh working",
        "/old/hooks/deckmate-claude-hooks.sh working",
        f"{_ENV_PREFIX}'unclosed",
    ],
)
def test_an_untagged_command_deckmate_never_writes_stays(command: str) -> None:
    assert not _is_deckmate_entry({"hooks": [{"type": "command", "command": command}]})


def test_remove_preserves_same_script_different_arg() -> None:
    foreign_arg = {"hooks": [{"type": "command", "command": f"{_SH} something-else"}]}
    assert not _is_deckmate_entry(foreign_arg)
    existing: dict[str, Any] = {"hooks": {"Stop": [foreign_arg]}}
    out = remove_settings(merge_settings(existing))
    assert out == existing


@pytest.mark.parametrize("tag", [{"deckmate": _DECKMATE_TAG}, {}], ids=["tagged", "untagged"])
@pytest.mark.parametrize("change", [merge_settings, remove_settings])
def test_a_hook_the_user_added_to_deckmates_entry_stays(change: Any, tag: dict[str, str]) -> None:
    own = {"type": "command", "command": "user-own.sh", "timeout": 60}
    ours = {"type": "command", "command": f"{_ENV_PREFIX}{_SH} working"}
    entry = {**tag, "matcher": "Bash", "hooks": [own, ours]}

    pre = change({"hooks": {"PreToolUse": [entry]}})["hooks"]["PreToolUse"]

    assert pre[0] == {"matcher": "Bash", "hooks": [own]}
    assert pre[1:] == (build_hooks()["PreToolUse"] if change is merge_settings else [])
    assert change({"hooks": {"PreToolUse": pre}})["hooks"]["PreToolUse"] == pre


def test_an_entry_of_the_user_without_hooks_is_left_as_it_is() -> None:
    odd: dict[str, Any] = {"hooks": {"Stop": [{"hooks": []}, {"matcher": "x"}, "text"]}}
    assert remove_settings(odd) == odd


def test_a_file_that_changed_meanwhile_is_not_written(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text('{"model": "a"}')
    read = json.loads(path.read_text())
    path.write_text('{"model": "b"}')

    with pytest.raises(SystemExit, match="changed meanwhile"):
        replace_settings(path, read, {"hooks": {}})

    assert path.read_text() == '{"model": "b"}'
    assert list(tmp_path.iterdir()) == [path]


def test_a_settings_link_into_a_missing_folder_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.symlink_to(tmp_path / "gone" / "settings.json")

    with pytest.raises(SystemExit, match="whose folder does not exist"):
        read_settings(path)


def test_a_failed_write_leaves_the_old_file_and_no_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "settings.json"
    path.write_bytes(b"old")

    def fail(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail)

    with pytest.raises(OSError, match="disk full"):
        write_atomic(path, b"new")

    assert path.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [path]


def test_merge_stamps_ownership_tag_on_every_entry() -> None:
    out = merge_settings({})
    for event in build_hooks():
        deckmate_entries = [e for e in out["hooks"][event] if _is_deckmate_entry(e)]
        assert deckmate_entries
        for entry in deckmate_entries:
            assert entry["deckmate"] == _DECKMATE_TAG


def test_a_clone_path_with_a_space_survives_the_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    from deckmate.install import claude as claude_install

    spaced = "/Users/x/My Projects/deckmate/hooks/deckmate-claude-hooks.sh"
    monkeypatch.setattr(claude_install, "_SH", spaced)

    for entries in claude_install.build_hooks().values():
        for entry in entries:
            argv = shlex.split(entry["hooks"][0]["command"])
            assert argv[1] == spaced, argv


def test_every_claude_hook_has_a_timeout() -> None:
    committed = json.loads((Path(_SH).parent / "hooks.json").read_text())
    for block in (build_hooks(), committed["hooks"]):
        handlers = [h for entries in block.values() for e in entries for h in e["hooks"]]
        assert handlers
        assert [h.get("timeout") for h in handlers] == [5] * len(handlers)


@pytest.mark.parametrize(
    ("answer", "has"),
    [
        ("2.1.335 (Claude Code)", True),
        ("2.2.0 (Claude Code)", True),
        ("10.0.1", True),
        ("2.1.334 (Claude Code)", False),
        ("2.0.999", False),
        ("Claude Code, unknown build", False),
        ("", False),
        (None, False),
    ],
)
def test_only_a_claude_code_known_to_have_the_interrupt_hook_gets_it(
    answer: str | None, has: bool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    if answer is not None:
        claude = tmp_path / "claude"
        claude.write_text(f"#!/bin/sh\necho '{answer}'\n")
        claude.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))

    assert claude_has_interrupt() is has


def test_the_interrupt_hook_goes_again_with_an_older_claude_code() -> None:
    newer = merge_settings({}, interrupt=True)
    assert "Interrupt" in newer["hooks"]

    assert "Interrupt" not in merge_settings(newer)["hooks"]
    assert remove_settings(newer) == {}
    assert "Interrupt" not in json.loads(plugin_hooks_json())["hooks"]


@pytest.mark.parametrize("mode", [0o600, 0o644])
def test_a_backup_is_private_from_its_first_byte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: int
) -> None:
    path = tmp_path / "settings.json"
    path.write_bytes(b'{"token": 1}')
    path.chmod(mode)
    modes: list[int] = []
    real_fdopen = os.fdopen

    def fdopen(fd: int, *args: Any, **kwargs: Any) -> Any:
        modes.append(stat.S_IMODE(os.fstat(fd).st_mode))
        return real_fdopen(fd, *args, **kwargs)

    monkeypatch.setattr(os, "fdopen", fdopen)
    previous = os.umask(0)
    try:
        backup = backup_then_write(path, b"{}")
    finally:
        os.umask(previous)

    assert backup is not None
    assert backup.read_bytes() == b'{"token": 1}'
    assert modes == [0o600, 0o600]
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.stat().st_mode) == mode
    assert path.read_bytes() == b"{}"
