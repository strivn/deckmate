from __future__ import annotations

import urllib.parse
from functools import lru_cache
from pathlib import Path, PurePosixPath

from deckmate.sources.safe_read import RECORD_MAX_BYTES, parse_json_object, read_regular

VSCODE_BUNDLE_ID = "com.microsoft.VSCode"

_STATE_FOLDERS = {VSCODE_BUNDLE_ID: "Code", "com.todesktop.230313mzl4w4u92": "Cursor"}


def window_folder(terminal_app: str | None, cwd: str) -> str | None:
    name = _STATE_FOLDERS.get(terminal_app or VSCODE_BUNDLE_ID)
    if name is None:
        return None
    path = Path.home() / f"Library/Application Support/{name}/User/globalStorage/storage.json"
    try:
        written = path.stat().st_mtime_ns
    except OSError:
        return None
    here = PurePosixPath(cwd)
    holding = [folder for folder in _open_folders(path, written) if here.is_relative_to(folder)]
    return max(holding, key=len, default=None)


@lru_cache(maxsize=len(_STATE_FOLDERS))
def _open_folders(path: Path, _written: int) -> tuple[str, ...]:
    raw = read_regular(path, RECORD_MAX_BYTES)
    data = parse_json_object(raw) if raw is not None else None
    windows = data.get("backupWorkspaces") if data else None
    folders = windows.get("folders") if isinstance(windows, dict) else None
    if not isinstance(folders, list):
        return ()
    uris = [folder.get("folderUri") for folder in folders if isinstance(folder, dict)]
    return tuple(
        urllib.parse.unquote(uri.removeprefix("file://"))
        for uri in uris
        if isinstance(uri, str) and uri.isascii() and uri.startswith("file:///")
    )
