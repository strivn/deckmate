# /// script
# requires-python = ">=3.12"
# dependencies = ["pillow>=13"]
# [tool.uv]
# exclude-newer = "2026-12-10T00:00:00Z"
# ///
"""Bake a character's loops into the characters folder deckmate reads, and choose it for an agent.

uv run --locked bake.py choose Bolt --agent claude [--pose error=Bolt-idle] [--characters-dir DIR]
"""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from PIL import Image

DEFAULT_CHARACTERS_DIR = (
    Path.home() / "Library" / "Application Support" / "strivn.deckmate" / "characters"
)
STATUSES = (
    "working",
    "planning",
    "question",
    "permission",
    "plan-question",
    "plan-permission",
    "done",
    "error",
    "idle",
)
CORE = ("working", "idle", "question", "permission")
FALLBACK = {
    "planning": "working",
    "plan-question": "question",
    "plan-permission": "permission",
    "done": "idle",
    "error": "idle",
}
AGENTS = ("claude", "codex")
BUNDLED = ("Kit", "Miso")
OUT = 240
FPS = 7


class BakeError(Exception):
    pass


def export_pose(
    frames: list[Image.Image],
    name: str,
    stem: str,
    characters_dir: Path = DEFAULT_CHARACTERS_DIR,
    previews_dir: Path | None = None,
    fps: int = FPS,
) -> Path:
    _check_name(name)
    frames_dir = characters_dir / name / "frames"
    pose_dir = frames_dir / stem
    pose_dir.mkdir(parents=True, exist_ok=True)
    for stale in pose_dir.glob("frame_*.png"):
        stale.unlink()
    small = [f.convert("RGBA").resize((OUT, OUT), Image.Resampling.LANCZOS) for f in frames]
    for i, frame in enumerate(small):
        frame.save(pose_dir / f"frame_{i:02d}.png")
    manifest_path = frames_dir / "frames.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    manifest[stem] = len(small)
    _write_json(manifest_path, manifest)
    if previews_dir is not None:
        previews = []
        for frame in small:
            black = Image.new("RGBA", (OUT, OUT), (0, 0, 0, 255))
            black.alpha_composite(frame)
            previews.append(black.convert("RGB"))
        previews_dir.mkdir(parents=True, exist_ok=True)
        previews[0].save(
            previews_dir / f"{stem}.gif",
            save_all=True,
            append_images=previews[1:],
            duration=round(1000 / fps),
            loop=0,
        )
    return pose_dir


def choose(
    name: str,
    agent: str,
    characters_dir: Path = DEFAULT_CHARACTERS_DIR,
    extra: dict[str, str] | None = None,
) -> Path:
    _check_name(name)
    if agent not in AGENTS:
        raise BakeError(f"agent must be one of {', '.join(AGENTS)}, got {agent!r}")
    unknown = sorted(set(extra or {}) - set(STATUSES))
    if unknown:
        raise BakeError(f"not a status deckmate draws: {', '.join(unknown)}")
    if name in BUNDLED and not (characters_dir / name / "frames").is_dir():
        if extra:
            raise BakeError(f"{name} comes with deckmate, and its poses cannot be changed")
        return _write_choice(name, agent, characters_dir, None)
    poses = {s: f"{name}-{s if s in CORE else FALLBACK[s]}" for s in STATUSES} | (extra or {})
    manifest_path = characters_dir / name / "frames" / "frames.json"
    baked = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    missing = sorted({stem for stem in poses.values() if baked.get(stem, 0) <= 0})
    if missing:
        raise BakeError(f"{name} has no baked loop for {', '.join(missing)} in {manifest_path}")
    return _write_choice(name, agent, characters_dir, poses)


def _write_choice(
    name: str, agent: str, characters_dir: Path, poses: dict[str, str] | None
) -> Path:
    style_path = characters_dir / "style.json"
    try:
        style = json.loads(style_path.read_text()) if style_path.exists() else {}
    except json.JSONDecodeError as error:
        raise BakeError(f"{style_path} is not JSON ({error}); fix or remove it") from error
    if not isinstance(style, dict):
        raise BakeError(f"{style_path} is not a JSON object; fix or remove it")
    style.setdefault("characters", {})[agent] = name
    if poses is None:
        style.setdefault("poses", {}).pop(name, None)
    else:
        style.setdefault("poses", {})[name] = poses
    _write_json(style_path, style)
    return style_path


def _check_name(name: str) -> None:
    if not name or "/" in name or name.startswith("."):
        raise BakeError(f"a character name must be one folder name, got {name!r}")


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, suffix=".tmp", delete=False) as out:
        out.write(json.dumps(data, indent=2) + "\n")
    os.replace(out.name, path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    pick = commands.add_parser("choose", help="Make a baked character stand for an agent")
    pick.add_argument("name")
    pick.add_argument("--agent", required=True, choices=AGENTS)
    pick.add_argument(
        "--pose", action="append", default=[], help="STATUS=STEM over the default loop"
    )
    pick.add_argument("--characters-dir", type=Path, default=DEFAULT_CHARACTERS_DIR)
    args = parser.parse_args(argv)
    try:
        extra = dict(pose.partition("=")[::2] for pose in args.pose)
        path = choose(args.name, args.agent, args.characters_dir, extra)
    except BakeError as error:
        print(error, file=sys.stderr)
        return 2
    print(f"{args.name} now stands for {args.agent} in {path}; restart deckmate to see it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
