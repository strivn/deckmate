from __future__ import annotations

import json
import plistlib
import shutil
import subprocess
from pathlib import Path

import pytest

from deckmate.install import claude

from ..plugin_machine import Plugin, copy_plugin, plugin_sh


def _hook_commands(settings: Path) -> list[str]:
    hooks = json.loads(settings.read_text())["hooks"]
    return [hook["command"] for groups in hooks.values() for g in groups for hook in g["hooks"]]


def _clone(ctx: Plugin) -> Path:
    copy_plugin(ctx, "clone")
    assert ctx.plugin_root is not None
    for name in ("Kit/frames/idle/frame_00.png", "Kit/masters/idle.png", "references/a.png"):
        path = ctx.plugin_root / "assets" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"png")
    (ctx.plugin_root / "assets" / "LICENSE").write_text("terms")
    (ctx.plugin_root / "README.md").write_text("deckmate")
    (ctx.plugin_root / "dock").mkdir()
    (ctx.plugin_root / "dock" / "Package.swift").write_text("// dock")
    (ctx.plugin_root / ".env").write_text("local")
    return ctx.plugin_root


def test_a_clone_install_outlives_the_clone(ctx: Plugin) -> None:
    clone = _clone(ctx)

    result = plugin_sh(ctx, "setup", "clone")

    assert result.returncode == 0, result.stderr
    shutil.rmtree(clone)
    commands = _hook_commands(ctx.settings)
    assert commands
    assert all(str(clone) not in command for command in commands)
    for path in ctx.agents.glob("*.plist"):
        agent = plistlib.loads(path.read_bytes())
        assert Path(agent["ProgramArguments"][0]).is_file()
        assert Path(agent["WorkingDirectory"]).samefile(ctx.stable)
    ran = subprocess.run(
        ["/bin/sh", "-c", commands[0]],
        input="{}",
        capture_output=True,
        text=True,
        env={"HOME": str(ctx.home)},
    )
    assert ran.returncode == 0, ran.stderr


def test_a_clone_install_replaces_one_that_ran_from_the_clone(ctx: Plugin) -> None:
    clone = _clone(ctx)
    old = str(clone / "hooks" / "deckmate-claude-hooks.sh")
    ctx.settings.parent.mkdir(parents=True)
    ctx.settings.write_text(json.dumps({"hooks": claude.build_hooks(script=old)}))
    before = _hook_commands(ctx.settings)

    plugin_sh(ctx, "setup", "clone")

    after = _hook_commands(ctx.settings)
    assert len(after) == len(before)
    assert not any(old in command for command in after)


def test_setup_copies_only_the_bundled_art_and_keeps_the_icons(ctx: Plugin) -> None:
    _clone(ctx)
    icon = ctx.stable / "assets" / "icons" / "slack.png"
    icon.parent.mkdir(parents=True)
    icon.write_bytes(b"icon")

    plugin_sh(ctx, "setup", "clone")

    copied = {
        str(path.relative_to(ctx.stable))
        for path in (ctx.stable / "assets").rglob("*")
        if path.is_file()
    }
    assert copied == {
        "assets/LICENSE",
        "assets/Kit/frames/idle/frame_00.png",
        "assets/icons/slack.png",
    }
    assert (ctx.stable / "README.md").is_file()
    assert (ctx.stable / "dock" / "Package.swift").is_file()
    assert not (ctx.stable / ".env").exists()


@pytest.mark.parametrize("kind", ["link", "clone"])
def test_a_folder_deckmate_did_not_make_is_neither_filled_nor_removed(
    ctx: Plugin, kind: str
) -> None:
    _clone(ctx)
    own = ctx.scratch / "own" if kind == "link" else ctx.stable
    (own / "src").mkdir(parents=True)
    (own / "src" / "work.py").write_text("mine")
    if kind == "link":
        ctx.stable.parent.mkdir(parents=True)
        ctx.stable.symlink_to(own)
    else:
        (own / ".git").mkdir()

    setup = plugin_sh(ctx, "setup", "clone")
    uninstall = plugin_sh(ctx, "uninstall")

    assert setup.returncode == 1
    assert "is a link or a git clone" in setup.stderr
    assert "Kept:" in uninstall.stdout
    assert ctx.stable.exists()
    assert [path.name for path in (own / "src").iterdir()] == ["work.py"]
