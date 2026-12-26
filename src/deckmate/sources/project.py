from __future__ import annotations

import re
from collections.abc import Collection
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from deckmate.sources.safe_read import read_regular

_POINTER_MAX_BYTES = 4096
_CONFIG_MAX_BYTES = 65536
_WORKTREE_LINE = re.compile(rb"^\s*worktree\s*=(.+)$", re.MULTILINE)


class Repository(NamedTuple):
    name: str
    folder: str


OTHERS = Repository("Others", "")


@lru_cache(maxsize=256)
def repository(cwd: str) -> Repository:
    folder = Path(cwd)
    for candidate in (folder, *folder.parents):
        dot_git = candidate / ".git"
        try:
            if dot_git.is_dir():
                return _named_after(candidate)
            if dot_git.is_file():
                return _linked_repository(candidate, dot_git)
        except OSError:
            continue
    return OTHERS


def _named_after(folder: Path) -> Repository:
    try:
        return Repository(folder.name, str(folder.resolve()))
    except (OSError, RuntimeError):
        return Repository(folder.name, str(folder))


def group_names(repositories: Collection[Repository]) -> dict[Repository, str]:
    spelled = {repo.folder.casefold(): repo for repo in sorted(repositories)}
    names: dict[str, str] = {}
    for key, repo in spelled.items():
        others = [other for other in spelled.values() if other is not repo]
        name = repo.name
        for depth in range(len(Path(repo.folder).parts) + 1):
            name = _tail(repo, depth)
            if all(_tail(other, depth).casefold() != name.casefold() for other in others):
                break
        else:
            if (own := Path(repo.folder).name) not in ("", repo.name):
                name = _tail(Repository(own, repo.folder), 1)
        names[key] = name
    return {repo: names[repo.folder.casefold()] for repo in repositories}


def _tail(repo: Repository, depth: int) -> str:
    above = Path(repo.folder).parts[1:-1]
    return "/".join((*above[max(len(above) - depth, 0) :], repo.name))


def _linked_repository(checkout: Path, dot_git: Path) -> Repository:
    pointer = _pointer(dot_git)
    if pointer is None:
        return _named_after(checkout)
    gitdir = checkout / pointer.removeprefix("gitdir:").strip()
    common_pointer = _pointer(gitdir / "commondir")
    if common_pointer is None:
        return _named_after(checkout)
    try:
        common = (gitdir / common_pointer).resolve()
    except (OSError, RuntimeError):
        return _named_after(checkout)
    if common.name == ".git":
        return _named_after(common.parent)
    main = _submodule_checkout(common)
    if main is not None:
        return _named_after(main)
    return Repository(common.name.removesuffix(".git"), str(common))


def _submodule_checkout(git_folder: Path) -> Path | None:
    raw = read_regular(git_folder / "config", _CONFIG_MAX_BYTES)
    found = _WORKTREE_LINE.search(raw) if raw is not None else None
    if found is None:
        return None
    try:
        main = (git_folder / found[1].decode().strip().strip('"')).resolve()
        return main if (main / ".git").is_file() else None
    except (OSError, ValueError, RuntimeError):
        return None


def _pointer(path: Path) -> str | None:
    raw = read_regular(path, _POINTER_MAX_BYTES)
    if raw is None or b"\0" in raw:
        return None
    try:
        return raw.decode().strip()
    except UnicodeDecodeError:
        return None
