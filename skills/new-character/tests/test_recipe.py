from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from conftest import SCRIPTS_DIR
from PIL import Image, ImageDraw

RECIPE = SCRIPTS_DIR.parent / "example" / "recipe.py"


def test_a_copied_recipe_bakes_four_loops(tmp_path: Path) -> None:
    lines = RECIPE.read_text().splitlines()
    (at,) = [n for n, line in enumerate(lines) if line.startswith("sys.path.insert(")]
    lines[at] = f"sys.path.insert(0, {str(SCRIPTS_DIR)!r})"
    copy = tmp_path / "recipe.py"
    copy.write_text("\n".join(lines))
    (tmp_path / "masters").mkdir()
    for pose in ("working", "idle"):
        master = Image.new("RGBA", (1024, 1024))
        ImageDraw.Draw(master).rectangle((300, 300, 700, 900), fill=(40, 160, 170))
        master.save(tmp_path / "masters" / f"{pose}.png")
    baked = tmp_path / "characters"

    arguments = ["--workspace", tmp_path, "--name", "Bolt", "--characters-dir", baked]
    run = subprocess.run(
        [sys.executable, copy, *arguments], capture_output=True, text=True, check=False
    )

    assert run.returncode == 0, run.stderr
    loops = {folder.name for folder in (baked / "Bolt" / "frames").iterdir() if folder.is_dir()}
    assert loops == {f"Bolt-{loop}" for loop in ("working", "idle", "question", "permission")}
