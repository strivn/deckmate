from __future__ import annotations

import contextlib
import copy
import json
import os
import stat
import tempfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

REPO_DIR = Path(__file__).resolve().parents[3]

WithoutOurs = Callable[[Any], list[Any]]


def strip(existing: dict[str, Any], without_ours: WithoutOurs) -> dict[str, Any]:
    result: dict[str, Any] = copy.deepcopy(existing)
    hooks = result.get("hooks")
    if not isinstance(hooks, dict):
        return result

    for event in list(hooks):
        entries = hooks[event]
        if not isinstance(entries, list):
            continue
        kept = [left for entry in entries for left in without_ours(entry)]
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]

    if not hooks:
        del result["hooks"]

    return result


def merge(
    existing: dict[str, Any], without_ours: WithoutOurs, added: dict[str, list[dict[str, Any]]]
) -> dict[str, Any]:
    result = strip(existing, without_ours)
    found = result.get("hooks")
    hooks: dict[str, Any] = found if isinstance(found, dict) else {}
    result["hooks"] = hooks
    for event, entries in added.items():
        current = hooks.get(event)
        keep = current if isinstance(current, list) else []
        hooks[event] = [*keep, *entries]
    return result


def read_settings(path: Path) -> dict[str, Any]:
    target = path.resolve()
    if path.is_symlink() and not target.parent.is_dir():
        raise SystemExit(f"{path} links to {target}, whose folder does not exist.")
    if not path.exists():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise SystemExit(f"Cannot read {path}: {exc}") from exc
    except (ValueError, RecursionError) as exc:
        raise SystemExit(f"Malformed JSON in {path}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise SystemExit(
            f"{path} must contain a JSON object, got {type(loaded).__name__}: "
            "refusing to touch it."
        )
    return loaded


def write_atomic(path: Path, payload: bytes) -> None:
    target = path.resolve()
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".deckmate-tmp-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        if target.exists():
            os.chmod(tmp, stat.S_IMODE(target.stat().st_mode))
        os.replace(tmp, target)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def backup_then_write(path: Path, payload: bytes) -> Path | None:
    backup = None
    if path.exists():
        backup = path.with_name(f"{path.name}.deckmate-bak-{datetime.now():%Y%m%d-%H%M%S-%f}")
        with os.fdopen(os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as fh:
            fh.write(path.read_bytes())
    write_atomic(path, payload)
    return backup


def replace_settings(path: Path, read: dict[str, Any], new: dict[str, Any]) -> Path | None:
    if read_settings(path) != read:
        raise SystemExit(f"{path} changed meanwhile, so it was not written. Run this again.")
    return backup_then_write(path, (json.dumps(new, indent=2) + "\n").encode("utf-8"))
