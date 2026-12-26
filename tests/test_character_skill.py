from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
from pathlib import Path
from types import ModuleType

import pytest
from PIL import Image, ImageDraw

from deckmate import identity
from deckmate.deck import character_keys, style
from deckmate.state import Agent, Status

_BAKE = Path(__file__).resolve().parents[1] / "skills" / "new-character" / "scripts" / "bake.py"


def _bake() -> ModuleType:
    spec = importlib.util.spec_from_file_location("new_character_bake", _BAKE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_skill_bakes_into_deckmates_characters_folder() -> None:
    assert _bake().DEFAULT_CHARACTERS_DIR == identity.USER_CHARACTERS_DIR


def test_the_skill_knows_every_status_deckmate_draws() -> None:
    assert set(_bake().STATUSES) == {s.value for s in Status}


def test_a_baked_and_chosen_character_is_what_deckmate_draws(tmp_path: Path) -> None:
    bake = _bake()
    frame = Image.new("RGBA", (1024, 1024))
    ImageDraw.Draw(frame).rectangle((300, 300, 700, 900), fill=(40, 160, 170))
    for loop in ("working", "idle", "question", "permission"):
        bake.export_pose([frame, frame], "Bolt", f"Bolt-{loop}", tmp_path)
    assert (
        bake.main(["choose", "Bolt", "--agent", "codex", "--characters-dir", str(tmp_path)]) == 0
    )

    resolved = style.resolve_style(style.STYLE_PATH, tmp_path / "style.json")
    assert resolved.characters[Agent.CODEX] == "Bolt"
    folder = character_keys.frames_dir("Bolt", user_dir=tmp_path, bundled_dir=tmp_path / "none")
    assert folder == tmp_path / "Bolt" / "frames"
    counts = json.loads((folder / "frames.json").read_text())
    for status in Status:
        stem = resolved.poses[Agent.CODEX][status]
        assert (stem in ("Bolt-question", "Bolt-permission")) == status.value.endswith(
            ("question", "permission")
        )
        assert counts[stem] == 2
        assert (folder / stem / "frame_01.png").is_file()


def test_the_skill_knows_every_bundled_character() -> None:
    bundled = json.loads(style.STYLE_PATH.read_text())["poses"]
    assert set(_bake().BUNDLED) == set(bundled)


def test_a_bundled_character_can_be_chosen_again(tmp_path: Path) -> None:
    bake, user = _bake(), tmp_path / "style.json"
    folder = ["--characters-dir", str(tmp_path)]
    frame = Image.new("RGBA", (8, 8))
    for loop in bake.CORE:
        bake.export_pose([frame], "Bolt", f"Bolt-{loop}", tmp_path)
    for agent in bake.AGENTS:
        assert bake.main(["choose", "Bolt", "--agent", agent, *folder]) == 0

    chosen = json.loads(user.read_text())
    chosen["poses"]["Kit"] = dict.fromkeys(bake.STATUSES, "Kit-old")
    user.write_text(json.dumps(chosen))
    (tmp_path / "Kit").mkdir()

    assert bake.main(["choose", "Kit", "--agent", "claude", *folder]) == 0

    style.resolve_style.cache_clear()
    resolved, bundled = (
        style.resolve_style(style.STYLE_PATH, user),
        style.resolve_style(style.STYLE_PATH, tmp_path / "no-user-style.json"),
    )
    assert resolved.characters == {Agent.CLAUDE: "Kit", Agent.CODEX: "Bolt"}
    assert resolved.poses[Agent.CLAUDE] == bundled.poses[Agent.CLAUDE]

    before = user.read_text()
    pose = ["--pose", "error=Kit-idle"]
    assert bake.main(["choose", "Kit", "--agent", "codex", *pose, *folder]) == 2
    assert user.read_text() == before


_SKILL = _BAKE.parents[1]
_SCRIPTS = sorted(p for p in _SKILL.rglob("*.py") if p.read_text().startswith("# /// script"))


def test_every_command_of_the_skill_runs_locked() -> None:
    commands = re.findall(r"^uv run .*", (_SKILL / "SKILL.md").read_text(), re.MULTILINE)
    assert len(commands) == 6
    assert [c for c in commands if not c.startswith("uv run --locked ")] == []


@pytest.mark.parametrize("script", _SCRIPTS, ids=lambda path: path.name)
def test_a_script_copied_with_its_lock_still_matches_it(script: Path, tmp_path: Path) -> None:
    for path in (script, Path(f"{script}.lock")):
        shutil.copy(path, tmp_path)

    check = ["uv", "lock", "--check", "--offline", "--script", str(tmp_path / script.name)]
    found = subprocess.run(check, capture_output=True, text=True, check=False)
    assert found.returncode == 0, found.stderr


@pytest.mark.parametrize("brief", ["brief-template.md", "example/brief.md"])
def test_a_brief_names_the_statuses_each_loop_stands_for(brief: str) -> None:
    bake = _bake()
    rows = re.findall(r"^\| (\w+) \| ([\w, -]+) \|", (_SKILL / brief).read_text(), re.MULTILINE)
    loops = [(pose, statuses.split(", ")) for pose, statuses in rows if pose in bake.CORE]
    named = {status: pose for pose, statuses in loops for status in statuses}
    assert named == {s: s if s in bake.CORE else bake.FALLBACK[s] for s in bake.STATUSES}
