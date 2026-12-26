from __future__ import annotations

import os
import threading
from pathlib import Path

from deckmate.sources.project import repository


def _linked_worktree(tmp_path: Path) -> tuple[Path, Path]:
    admin = tmp_path / "deckmate" / ".git" / "worktrees" / "tree"
    admin.mkdir(parents=True)
    (admin / "commondir").write_text("../..\n")
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / ".git").write_text(f"gitdir: {admin}\n")
    return tree, admin


def test_a_linked_worktree_groups_under_its_main_repository(tmp_path: Path) -> None:
    tree, _admin = _linked_worktree(tmp_path)

    assert repository(str(tree)).name == "deckmate"


def test_a_git_file_with_a_nul_byte_groups_the_session_by_its_folder_name(tmp_path: Path) -> None:
    folder = tmp_path / "unpacked"
    folder.mkdir()
    (folder / ".git").write_bytes(b"gitdir: \0")

    assert repository(str(folder)).name == "unpacked"


def test_a_fifo_in_place_of_commondir_is_not_waited_on(tmp_path: Path) -> None:
    tree, admin = _linked_worktree(tmp_path)
    (admin / "commondir").unlink()
    os.mkfifo(admin / "commondir")
    groups: list[str] = []

    reader = threading.Thread(
        target=lambda: groups.append(repository(str(tree)).name), daemon=True
    )
    reader.start()
    reader.join(2.0)

    assert groups == ["tree"]


def test_a_git_file_over_4_kb_is_not_read(tmp_path: Path) -> None:
    tree, admin = _linked_worktree(tmp_path)
    (tree / ".git").write_text(" " * 4096 + f"gitdir: {admin}\n")

    assert repository(str(tree)).name == "tree"


def test_a_commondir_that_is_a_symlink_is_not_followed(tmp_path: Path) -> None:
    tree, admin = _linked_worktree(tmp_path)
    private = tmp_path / "private.txt"
    private.write_text("sk-test-PRIVATE-TOKEN\n")
    (admin / "commondir").unlink()
    (admin / "commondir").symlink_to(private)

    assert repository(str(tree)).name == "tree"


def test_a_commondir_that_leads_into_a_symlink_loop_groups_by_the_folder_name(
    tmp_path: Path,
) -> None:
    tree, admin = _linked_worktree(tmp_path)
    (admin / "loop").symlink_to("loop")
    (admin / "commondir").write_text("loop/x\n")

    assert repository(str(tree)).name == "tree"


def test_a_git_file_that_is_a_symlink_is_not_followed(tmp_path: Path) -> None:
    tree, admin = _linked_worktree(tmp_path)
    pointer = tmp_path / "pointer"
    pointer.write_text(f"gitdir: {admin}\n")
    (tree / ".git").unlink()
    (tree / ".git").symlink_to(pointer)

    assert repository(str(tree)).name == "tree"


def test_a_checkout_and_its_worktree_are_one_repository(tmp_path: Path) -> None:
    tree, _admin = _linked_worktree(tmp_path)
    (tmp_path / "link").symlink_to(tmp_path)

    main = repository(str(tmp_path / "deckmate"))
    assert main == ("deckmate", str((tmp_path / "deckmate").resolve()))
    assert repository(str(tree)) == main
    assert repository(str(tmp_path / "link" / "deckmate")) == main


def test_a_worktree_of_a_bare_repository_takes_its_name(tmp_path: Path) -> None:
    admin = tmp_path / "shop.git" / "worktrees" / "tree"
    admin.mkdir(parents=True)
    (admin / "commondir").write_text("../..\n")
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / ".git").write_text(f"gitdir: {admin}\n")

    assert repository(str(tree)) == ("shop", str((tmp_path / "shop.git").resolve()))


def test_a_submodule_and_its_worktree_are_one_repository(tmp_path: Path) -> None:
    modules = tmp_path / "app" / ".git" / "modules" / "sub"
    admin = modules / "worktrees" / "tree"
    admin.mkdir(parents=True)
    (admin / "commondir").write_text("../..\n")
    (modules / "config").write_text("[core]\n\tbare = false\n\tworktree = ../../../sub\n")
    main, tree = tmp_path / "app" / "sub", tmp_path / "tree"
    for folder, gitdir in ((main, "../.git/modules/sub"), (tree, admin)):
        folder.mkdir()
        (folder / ".git").write_text(f"gitdir: {gitdir}\n")

    assert repository(str(tree)) == repository(str(main)) == ("sub", str(main.resolve()))
