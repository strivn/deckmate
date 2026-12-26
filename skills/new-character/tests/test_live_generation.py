import os
import subprocess
from pathlib import Path

import generate
import pytest
from conftest import png_bytes
from PIL import Image


def _signed_in() -> bool:
    try:
        status = subprocess.run(
            ["codex", "login", "status"], capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "Logged in using ChatGPT" in status.stdout + status.stderr


@pytest.mark.skipif(
    os.environ.get("NEW_CHARACTER_LIVE") != "1" or not _signed_in(),
    reason="needs a live image model: set NEW_CHARACTER_LIVE=1 with Codex signed in to ChatGPT",
)
def test_the_subscription_route_draws_one_png(tmp_path: Path) -> None:
    ref = tmp_path / "ref.png"
    ref.write_bytes(png_bytes((40, 160, 170, 255)))
    out = tmp_path / "master.png"
    prompt = "A small round teal robot, pixel art, standing, transparent background."
    assert generate.main([prompt, str(out), "--ref", str(ref)]) == 0
    with Image.open(out) as image:
        assert image.format == "PNG" and min(image.size) >= 256
