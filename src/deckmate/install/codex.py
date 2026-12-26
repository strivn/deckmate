from __future__ import annotations

import json
import os
import shlex
from pathlib import Path
from typing import Any

from deckmate.install import config

HOOKED_EVENTS = (
    "SessionStart",
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "PermissionRequest",
    "Stop",
    "Interrupt",
    "SubagentStop",
    "SessionEnd",
)


def _command(python: str, script: str) -> str:
    return f"[ -x {python} ] && [ -f {script} ] || exit 0; exec {python} -I {script}"


_COMMAND = _command(
    shlex.quote(str(config.REPO_DIR / ".venv/bin/python")),
    shlex.quote(str(config.REPO_DIR / "hooks/codex.py")),
)

_PLUGIN_COMMAND = _command(
    '"$HOME/.local/share/deckmate/.venv/bin/python"', '"$PLUGIN_ROOT/hooks/codex.py"'
)


def _owned(hook: object) -> bool:
    if not isinstance(hook, dict):
        return False
    command = hook.get("command")
    if not isinstance(command, str):
        return False
    try:
        parts = [part for part in shlex.split(command) if part != "-I"]
    except ValueError:
        return False
    if len(parts) < 3:
        return False
    executable, script = Path(parts[-2]), Path(parts[-1])
    python, target = shlex.quote(parts[-2]), shlex.quote(parts[-1])
    return (
        command in (_command(python, target), f"exec {python} {target}")
        and executable.is_absolute()
        and script.is_absolute()
        and executable.parts[-3:] == (".venv", "bin", "python")
        and script.parts[-2:] == ("hooks", "codex.py")
        and executable.parents[2] == script.parents[1]
        and (command == _COMMAND or str(hook.get("statusMessage", "")).startswith("Deckmate:"))
    )


def _without_ours(group: Any) -> list[Any]:
    if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
        return [group]
    handlers = [hook for hook in group["hooks"] if not _owned(hook)]
    return [{**group, "hooks": handlers}] if handlers else []


def remove_settings(existing: dict[str, Any]) -> dict[str, Any]:
    return config.strip(existing, _without_ours)


def _group(event: str, command: str) -> dict[str, Any]:
    handler = {"type": "command", "command": command, "timeout": 3}
    return {"hooks": [{**handler, "statusMessage": f"Deckmate: {event}"}]}


def plugin_hooks_json() -> str:
    hooks = {event: [_group(event, _PLUGIN_COMMAND)] for event in HOOKED_EVENTS}
    return json.dumps({"hooks": hooks}, indent=2) + "\n"


def merge_settings(existing: dict[str, Any]) -> dict[str, Any]:
    added = {event: [_group(event, _COMMAND)] for event in HOOKED_EVENTS}
    return config.merge(existing, _without_ours, added)


def hooks_path() -> Path:
    return Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))) / "hooks.json"


def update(*, remove: bool = False, path: Path | None = None) -> None:
    if path is None:
        path = hooks_path()
    current = config.read_settings(path)
    changed = remove_settings(current) if remove else merge_settings(current)
    if changed == current:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    config.replace_settings(path, current, changed)
    print(f"Updated Deckmate hooks: {path}")
    if not remove:
        print("Review and trust the Deckmate hooks in Codex /hooks before they can run.")
