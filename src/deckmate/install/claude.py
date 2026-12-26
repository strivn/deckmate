from __future__ import annotations

import json
import re
import shlex
import subprocess
from pathlib import Path
from typing import Any

from deckmate import identity
from deckmate.install import config

_SH = str(config.REPO_DIR / "hooks" / "deckmate-claude-hooks.sh")

_DECKMATE_TAG = identity.APP_ID

_PLUGIN_STATE_DIR = f'"$HOME/{identity.STATE_ROOT.relative_to(Path.home())}"'

_HOOK_TIMEOUT_SECONDS = 5

_WRAP_UP_TOOL = "mcp__ccd_turn__wrap_up"


def build_hooks(
    script: str | None = None, state_dir: str | None = None, *, interrupt: bool = False
) -> dict[str, list[dict[str, Any]]]:
    script = script if script is not None else shlex.quote(_SH)
    state_dir = state_dir if state_dir is not None else shlex.quote(str(identity.STATE_ROOT))
    env_prefix = f"DECK_STATE_DIR={state_dir} "

    def _entry(command: str, matcher: str | None = None) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "deckmate": _DECKMATE_TAG,
            "hooks": [{"type": "command", "command": command, "timeout": _HOOK_TIMEOUT_SECONDS}],
        }
        if matcher is not None:
            entry["matcher"] = matcher
        return entry

    def _state(
        state: str, reason: str | None = None, matcher: str | None = None
    ) -> dict[str, Any]:
        command = f"{env_prefix}{script} {state}"
        if reason is not None:
            command = f"{command} {reason}"
        return _entry(command, matcher)

    hooks = {
        "UserPromptSubmit": [_state("working")],
        "PreToolUse": [_state("working"), _entry(f"{env_prefix}{script} said", _WRAP_UP_TOOL)],
        "PostToolUse": [_state("working", matcher="AskUserQuestion")],
        "PostToolBatch": [_state("resume")],
        "Stop": [_state("attention", "done")],
        "SubagentStop": [_state("leave")],
        "StopFailure": [_state("attention", "error")],
        "PermissionRequest": [_state("attention", "permission")],
        "Notification": [_state("attention", "permission", matcher="permission_prompt")],
        "SessionEnd": [_state("end")],
    }
    if interrupt:
        hooks["Interrupt"] = [_state("idle")]
    return hooks


_INTERRUPT_SINCE = (2, 1, 335)


def claude_has_interrupt() -> bool:
    try:
        answer = subprocess.run(
            ["claude", "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return False
    version = re.match(r"(\d+)\.(\d+)\.(\d+)", answer)
    return version is not None and tuple(map(int, version.groups())) >= _INTERRUPT_SINCE


def plugin_hooks_json() -> str:
    hooks = build_hooks(
        '"${CLAUDE_PLUGIN_ROOT}/hooks/deckmate-claude-hooks.sh"', _PLUGIN_STATE_DIR
    )
    for entries in hooks.values():
        for entry in entries:
            del entry["deckmate"]
    description = "deckmate: record each session's state for the board"
    return json.dumps({"description": description, "hooks": hooks}, indent=2) + "\n"


_LEGACY_STATE_ROOT = "/tmp/strivn.deckmate"


def _is_our_command(command: str) -> bool:
    try:
        prefix, script, *states = shlex.split(command)
    except ValueError:
        return False
    root = prefix.removeprefix("DECK_STATE_DIR=")
    path = Path(script)
    return (
        command == f"DECK_STATE_DIR={shlex.quote(root)} {shlex.join([script, *states])}"
        and root in (str(identity.STATE_ROOT), _LEGACY_STATE_ROOT)
        and path.is_absolute()
        and path.parts[-2:] == ("hooks", Path(_SH).name)
    )


def _is_ours(hook: Any, *, tagged: bool) -> bool:
    if not isinstance(hook, dict) or not isinstance(hook.get("command"), str):
        return False
    command = hook["command"]
    if _is_our_command(command):
        return True
    return tagged and command.startswith("DECK_STATE_DIR=") and Path(_SH).name in command


def _without_ours(entry: Any) -> list[Any]:
    if not isinstance(entry, dict):
        return [] if entry is None else [entry]
    tagged = entry.get("deckmate") == _DECKMATE_TAG
    hooks = entry.get("hooks")
    kept = (
        [hook for hook in hooks if not _is_ours(hook, tagged=tagged)]
        if isinstance(hooks, list)
        else []
    )
    if not tagged and (not isinstance(hooks, list) or kept == hooks):
        return [entry]
    if not kept:
        return []
    return [{key: value for key, value in entry.items() if key != "deckmate"} | {"hooks": kept}]


def merge_settings(existing: dict[str, Any], *, interrupt: bool = False) -> dict[str, Any]:
    if not isinstance(existing, dict):
        raise TypeError(f"settings must be a JSON object, got {type(existing).__name__}")
    return config.merge(existing, _without_ours, build_hooks(interrupt=interrupt))


def remove_settings(existing: dict[str, Any]) -> dict[str, Any]:
    return config.strip(existing, _without_ours)


def settings_path() -> Path:
    return Path.home() / ".claude" / "settings.json"


def main() -> None:
    path = settings_path()
    current = config.read_settings(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    merged = merge_settings(current, interrupt=claude_has_interrupt())
    backup = config.replace_settings(path, current, merged)

    print(f"Written: {path}")
    if backup:
        print(f"Backup:  {backup}")


if __name__ == "__main__":
    main()
