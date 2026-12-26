from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from deckmate.deck import style
from deckmate.state import Agent, Status

from ..conftest import hex_rgb, real_style_json, write_style

_REPO = Path(__file__).resolve().parents[2]


def _load(path: Path) -> style.Style:
    return style.resolve_style(path, path.with_name("no-user-style.json"))


def test_the_status_enum_names_the_statuses_the_style_file_lists() -> None:
    assert {s.value for s in Status} == set(real_style_json()["statuses"])


def test_the_real_file_loads_with_a_pose_per_character_and_a_deck_colour_for_every_status() -> (
    None
):
    loaded = _load(style.STYLE_PATH)
    assert set(loaded.characters) == set(loaded.poses) == set(Agent)
    for agent in Agent:
        assert set(loaded.poses[agent]) == set(Status), agent
    assert set(loaded.deck_colours) == set(Status)


def test_the_real_file_loads_as_written() -> None:
    raw = real_style_json()
    loaded = _load(style.STYLE_PATH)
    assert dict(loaded.characters) == {Agent(a): name for a, name in raw["characters"].items()}
    assert {a: dict(p) for a, p in loaded.poses.items()} == {
        Agent(a): {Status(k): v for k, v in raw["poses"][name].items()}
        for a, name in raw["characters"].items()
    }
    assert dict(loaded.deck_colours) == {
        Status(k): hex_rgb(v) for k, v in raw["colours"]["deck"].items()
    }
    assert loaded.marquee_gap == raw["marquee_gap"]


def test_a_hex_colour_parses_to_its_rgb_tuple(tmp_path: Path) -> None:
    path = write_style(
        tmp_path, deck_colours={"working": "#378ADD", "idle": "#0A0B0C", "planning": "#FFFFFF"}
    )
    colours = _load(path).deck_colours
    assert colours[Status.WORKING] == (0x37, 0x8A, 0xDD)
    assert colours[Status.IDLE] == (10, 11, 12)
    assert colours[Status.PLANNING] == (255, 255, 255)


def test_the_deck_colours_come_from_the_deck_block_not_the_dock_block() -> None:
    raw = real_style_json()
    assert raw["colours"]["deck"]["planning"] != raw["colours"]["dock"]["planning"]
    colours = _load(style.STYLE_PATH).deck_colours
    assert colours[Status.PLANNING] == hex_rgb(raw["colours"]["deck"]["planning"])
    assert colours[Status.IDLE] == hex_rgb(raw["colours"]["deck"]["idle"])


def test_a_style_file_with_other_values_is_honoured(tmp_path: Path) -> None:
    path = write_style(
        tmp_path,
        poses={"Kit": {"error": "Kit-sleeping"}},
        deck_colours={"working": "#00FF00"},
        marquee_gap=30,
    )
    loaded = _load(path)
    assert loaded.poses[Agent.CLAUDE][Status.ERROR] == "Kit-sleeping"
    assert loaded.deck_colours[Status.WORKING] == (0, 255, 0)
    assert loaded.marquee_gap == 30
    real = _load(style.STYLE_PATH)
    assert loaded.poses[Agent.CLAUDE][Status.WORKING] == real.poses[Agent.CLAUDE][Status.WORKING]
    assert loaded.poses[Agent.CODEX] == real.poses[Agent.CODEX]
    assert loaded.deck_colours[Status.ERROR] == real.deck_colours[Status.ERROR]


_EVERY_POSE = {status.value: "Bolt-idle" for status in Status}


@pytest.mark.parametrize(
    "override",
    [
        *(
            {"characters": {"claude": name}, "poses": {name: _EVERY_POSE}}
            for name in ("../Bolt", "a/Bolt", ".Bolt", "")
        ),
        {"characters": {"claude": 5}},
        [],
        {"characters": []},
        {"poses": []},
        {"characters": {"claude": "Bolt"}, "poses": {"Bolt": []}},
        {
            "characters": {"claude": "Bolt"},
            "poses": {"Bolt": {k: v for k, v in _EVERY_POSE.items() if k != "idle"}},
        },
        {"characters": {"claude": "Bolt"}},
    ],
    ids=[
        "parent-folder-name",
        "slash-name",
        "hidden-name",
        "empty-name",
        "number-name",
        "file-not-an-object",
        "characters-not-an-object",
        "poses-not-an-object",
        "character-poses-not-an-object",
        "missing-pose",
        "character-without-poses",
    ],
)
def test_a_bad_user_style_file_falls_back_to_the_bundled_style(
    tmp_path: Path, override: object
) -> None:
    user = tmp_path / "style.json"
    user.write_text(json.dumps(override))

    assert style.resolve_style(style.STYLE_PATH, user) == _load(style.STYLE_PATH)


def test_a_folder_in_the_user_style_files_place_falls_back_to_the_bundled_style(
    tmp_path: Path,
) -> None:
    user = tmp_path / "style.json"
    user.mkdir()

    assert style.resolve_style(style.STYLE_PATH, user) == _load(style.STYLE_PATH)


def test_current_style_reads_the_style_path_at_call_time(
    tmp_path: Path, use_style: Callable[[Path], None]
) -> None:
    assert style.current_style() == _load(style.STYLE_PATH)
    use_style(write_style(tmp_path, deck_colours={"working": "#00FF00"}))
    assert style.current_style().deck_colours[Status.WORKING] == (0, 255, 0)


def test_every_pose_names_a_baked_loop_of_its_character() -> None:
    loaded = _load(style.STYLE_PATH)
    for agent, poses in loaded.poses.items():
        character = loaded.characters[agent]
        frames_dir = _REPO / "assets" / character / "frames"
        counts = json.loads((frames_dir / "frames.json").read_text())
        for status, stem in poses.items():
            where = f"{character} {status.value}: {stem}"
            assert counts.get(stem, 0) > 0, f"{where} is not in frames.json"
            names = [f"frame_{i:02d}.png" for i in range(counts[stem])]
            assert all((frames_dir / stem / n).is_file() for n in names), where


@pytest.mark.parametrize(
    ("session_id", "agent"),
    [
        ("codex-019a", Agent.CODEX),
        ("codex-", Agent.CODEX),
        ("6f1c2d", Agent.CLAUDE),
        ("local_codex-019a", Agent.CLAUDE),
        ("Codex-019a", Agent.CLAUDE),
    ],
)
def test_a_codex_id_is_codex_and_any_other_is_claude(session_id: str, agent: Agent) -> None:
    assert style.agent_of(session_id) is agent


@pytest.mark.parametrize("character", ["Kit", "Miso"])
def test_a_style_file_without_a_characters_poses_is_refused(
    tmp_path: Path, character: str
) -> None:
    data = real_style_json()
    del data["poses"][character]
    path = tmp_path / "style.json"
    path.write_text(json.dumps(data))
    with pytest.raises(style.StyleError, match=rf"poses\.{character}"):
        _load(path)


def test_a_character_without_a_status_is_refused_naming_both(tmp_path: Path) -> None:
    data = real_style_json()
    del data["poses"]["Miso"]["error"]
    path = tmp_path / "style.json"
    path.write_text(json.dumps(data))
    with pytest.raises(style.StyleError, match=r"poses\.Miso.*'error'"):
        _load(path)


def test_a_flat_poses_block_is_refused(tmp_path: Path) -> None:
    data = real_style_json()
    data["poses"] = dict(data["poses"]["Kit"])
    path = tmp_path / "style.json"
    path.write_text(json.dumps(data))
    with pytest.raises(style.StyleError, match=r"poses\.Kit"):
        _load(path)


def test_only_a_session_that_asks_shows_an_asking_pose() -> None:
    asking = {s for s in Status if s.value.endswith(("question", "permission"))}
    for poses in _load(style.STYLE_PATH).poses.values():
        others = {pose for status, pose in poses.items() if status not in asking}
        assert others.isdisjoint(poses[status] for status in asking)
        assert not any(pose.endswith(("-question", "-permission", "-approval")) for pose in others)
