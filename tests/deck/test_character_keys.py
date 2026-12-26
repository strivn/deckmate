import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest
from PIL import Image

from deckmate.deck import character_keys, render, style
from deckmate.state import Agent, Status

from ..conftest import (
    BROKEN_PICTURES,
    FakeMini,
    hex_rgb,
    pose_frame,
    real_style_json,
    record_render,
    seed_frames,
    write_style,
)


def _seed_baked_frames(assets_dir: Path, status: Status, colors: list[str]) -> None:
    stem = style.current_style().poses[Agent.CLAUDE][status]
    seed_frames(
        assets_dir / "Kit", {stem: [Image.new("RGBA", (80, 80), color) for color in colors]}
    )


def test_pose_bytes_nonempty_for_each_status(deck: FakeMini) -> None:
    for st in Status:
        assert character_keys.pose_bytes(deck, st, agent=Agent.CLAUDE)


def test_pose_bytes_fallback_when_asset_missing(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    character_keys.cache_clear()
    assert character_keys.pose_bytes(deck, Status.WORKING, agent=Agent.CLAUDE)


def test_a_missing_frame_folder_is_logged_once_and_named(
    deck: FakeMini,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    for frame in range(3):
        character_keys.pose_bytes(deck, Status.WORKING, agent=Agent.CLAUDE, frame=frame)

    stem = style.current_style().poses[Agent.CLAUDE][Status.WORKING]
    (message,) = [record.getMessage() for record in caplog.records]
    assert str(tmp_path / "Kit" / "frames" / stem) in message


@pytest.mark.parametrize("name", BROKEN_PICTURES)
def test_a_broken_frame_draws_the_text_tile_and_the_other_frames_stay(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str
) -> None:
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)

    def frames() -> list[bytes]:
        character_keys.cache_clear()
        character_keys._pose_union_bbox.cache_clear()
        return [
            character_keys.pose_bytes(deck, Status.WORKING, agent=Agent.CLAUDE, frame=frame)
            for frame in range(3)
        ]

    pictures = [Image.new("RGBA", (80, 80)) for _ in range(3)]
    for top, picture in zip((10, 20, 30), pictures, strict=True):
        picture.paste("red", (30, top, 50, top + 20))
    stem = style.current_style().poses[Agent.CLAUDE][Status.WORKING]
    seed_frames(tmp_path / "Kit", {stem: pictures})
    whole = frames()
    broken = next(tmp_path.rglob("frame_01.png"))
    broken.unlink()
    missing = frames()
    assert missing[1] != whole[1]

    broken.write_bytes(BROKEN_PICTURES[name])
    assert frames() == missing == [whole[0], missing[1], whole[2]]


def test_a_very_wide_and_a_very_tall_frame_of_one_pose_are_drawn(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    character_keys._pose_union_bbox.cache_clear()
    pose = style.current_style().poses[Agent.CLAUDE][Status.WORKING]
    sizes = [(20_000, 200), (200, 20_000)]
    seed_frames(tmp_path / "Kit", {pose: [Image.new("RGBA", size, "red") for size in sizes]})
    for frame in range(2):
        assert character_keys.pose_bytes(deck, Status.WORKING, agent=Agent.CLAUDE, frame=frame)


def test_zero_frame_count_in_the_manifest_is_ignored(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stem = style.current_style().poses[Agent.CLAUDE][Status.WORKING]
    frames_dir = tmp_path / "Kit" / "frames"
    frames_dir.mkdir(parents=True)
    (frames_dir / "frames.json").write_text(json.dumps({stem: 0}))
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    character_keys.cache_clear()

    assert character_keys._pose(Agent.CLAUDE, Status.WORKING).frame_count > 0
    assert character_keys.pose_bytes(deck, Status.WORKING, agent=Agent.CLAUDE, frame=3)


@pytest.mark.parametrize(
    "manifest",
    ["[1]", "3", '"poses"', "null", "[" * 100_000],
    ids=["list", "number", "string", "null", "nested-too-deep"],
)
def test_a_manifest_that_holds_no_readable_object_reads_as_unbaked(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, manifest: str
) -> None:
    frames_dir = tmp_path / "Kit" / "frames"
    frames_dir.mkdir(parents=True)
    (frames_dir / "frames.json").write_text(manifest)
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    character_keys.cache_clear()

    assert character_keys.pose_bytes(deck, Status.WORKING, agent=Agent.CLAUDE, frame=3)


def test_small_pose_is_cropped_to_fill_key(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seed_frames(
        tmp_path / "Kit", {style.current_style().poses[Agent.CLAUDE][Status.IDLE]: [pose_frame()]}
    )
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    drawn = record_render(monkeypatch)
    img = character_keys._render_pose(deck, Agent.CLAUDE, Status.IDLE)
    assert drawn.stems, "idle drew the text fallback, not its baked frame"
    gray = img.convert("L")
    bbox = gray.getbbox()
    assert bbox is not None
    span = max(bbox[2] - bbox[0], bbox[3] - bbox[1])
    assert span >= 45, f"content only spans {span}px of 80px — crop/scale not applied"


def _render(deck: FakeMini, status: Status) -> Image.Image:
    character_keys.cache_clear()
    return character_keys._render_pose(deck, Agent.CLAUDE, status)


def test_ring_band_is_the_style_files_deck_colour(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    size: tuple[int, int] = deck.key_image_format()["size"]
    inset = render.ring_inset(size)
    gutter = inset - render.RING_WIDTH
    mid = size[0] // 2

    def near(px: tuple[int, ...], want: tuple[int, int, int]) -> bool:
        return all(abs(a - b) <= 6 for a, b in zip(px, want, strict=False))

    raw = real_style_json()["colours"]["deck"]
    for status in Status:
        color = hex_rgb(raw[status.value])
        img = _render(deck, status).convert("RGB")
        top = cast(tuple[int, ...], img.getpixel((mid, gutter)))
        left = cast(tuple[int, ...], img.getpixel((gutter, mid)))
        assert near(top, color), f"{status.value} top ring {top} != ~{color}"
        assert near(left, color), f"{status.value} left ring {left} != ~{color}"


def test_ring_gutter_is_black(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    img = _render(deck, Status.WORKING).convert("RGB")
    assert img.getpixel((0, 0)) == (0, 0, 0), "corner not black — 0.95 gutter missing"


def test_ring_colour_distinguishes_statuses_with_different_colours(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    character_keys.cache_clear()
    colours = style.current_style().deck_colours
    seen = {st: character_keys.pose_bytes(deck, st, agent=Agent.CLAUDE) for st in Status}
    for a in Status:
        for b in Status:
            same_colour = colours[a] == colours[b]
            assert (seen[a] == seen[b]) == same_colour, f"{a.value} vs {b.value}"


def test_label_changes_bytes_and_cache_key(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    character_keys.cache_clear()
    plain = character_keys.pose_bytes(deck, Status.IDLE, agent=Agent.CLAUDE)
    labeled = character_keys.pose_bytes(deck, Status.IDLE, agent=Agent.CLAUDE, label="deckmate")
    other = character_keys.pose_bytes(deck, Status.IDLE, agent=Agent.CLAUDE, label="other-9b")
    assert plain != labeled
    assert labeled != other


def test_working_character_bobs_across_frames(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _seed_baked_frames(tmp_path, Status.WORKING, ["red", "green", "blue"])
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    character_keys.cache_clear()
    f0 = character_keys.pose_bytes(deck, Status.WORKING, agent=Agent.CLAUDE, label="name", frame=0)
    f2 = character_keys.pose_bytes(deck, Status.WORKING, agent=Agent.CLAUDE, label="name", frame=2)
    assert f0 != f2


def test_idle_cycles_its_baked_frames(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _seed_baked_frames(tmp_path, Status.IDLE, ["red", "green", "blue"])
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    character_keys.cache_clear()
    f0 = character_keys.pose_bytes(deck, Status.IDLE, agent=Agent.CLAUDE, label="name", frame=0)
    f2 = character_keys.pose_bytes(deck, Status.IDLE, agent=Agent.CLAUDE, label="name", frame=2)
    f3 = character_keys.pose_bytes(deck, Status.IDLE, agent=Agent.CLAUDE, label="name", frame=3)
    assert f0 != f2, "idle did not step through its baked frames"
    assert f3 == f0, "idle's frame 3 of 3 did not wrap to frame 0"


def test_the_assets_dir_is_the_tracked_assets_folder() -> None:
    assert Path(__file__).resolve().parents[2] / "assets" == character_keys._ASSETS_DIR


def _seed_poses(assets_dir: Path, stems: set[str]) -> None:
    seed_frames(assets_dir / "Kit", {stem: [pose_frame()] for stem in stems})


def test_the_ring_is_the_style_files_deck_colour(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    raw = real_style_json()["colours"]["deck"]
    for status in Status:
        drawn = record_render(monkeypatch)
        character_keys.pose_bytes(deck, status, agent=Agent.CLAUDE, label="A")
        assert drawn.colours == [hex_rgb(raw[status.value])], status.value


def test_another_style_files_deck_colour_is_honoured(
    deck: FakeMini,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    use_style: Callable[[Path], None],
) -> None:
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    character_keys.pose_bytes(deck, Status.WORKING, agent=Agent.CLAUDE, label="A")
    use_style(write_style(tmp_path, deck_colours={"working": "#00FF00"}))
    drawn = record_render(monkeypatch)
    character_keys.pose_bytes(deck, Status.WORKING, agent=Agent.CLAUDE, label="A")
    assert drawn.colours == [(0, 255, 0)]


def test_the_pose_is_the_one_the_style_file_names(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    poses = real_style_json()["poses"]["Kit"]
    _seed_poses(tmp_path, set(poses.values()))
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    for status in Status:
        drawn = record_render(monkeypatch)
        character_keys.pose_bytes(deck, status, agent=Agent.CLAUDE)
        assert drawn.stems, f"{status.value} loaded no pose file"
        assert set(drawn.stems) == {poses[status.value]}, status.value


def test_another_style_files_pose_is_honoured(
    deck: FakeMini,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    use_style: Callable[[Path], None],
) -> None:
    _seed_poses(tmp_path, {*real_style_json()["poses"]["Kit"].values(), "custom-error-pose"})
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    character_keys.pose_bytes(deck, Status.ERROR, agent=Agent.CLAUDE)
    use_style(write_style(tmp_path, poses={"Kit": {"error": "custom-error-pose"}}))
    drawn = record_render(monkeypatch)
    character_keys.pose_bytes(deck, Status.ERROR, agent=Agent.CLAUDE)
    assert drawn.stems, "error loaded no pose file"
    assert set(drawn.stems) == {"custom-error-pose"}


def test_baked_frames_are_found_under_the_style_files_pose(
    deck: FakeMini,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    use_style: Callable[[Path], None],
) -> None:
    use_style(write_style(tmp_path, poses={"Kit": {"working": "custom-typing"}}))
    _seed_baked_frames(tmp_path, Status.WORKING, ["red", "green", "blue"])
    assert (tmp_path / "Kit" / "frames" / "custom-typing").is_dir()
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    character_keys.cache_clear()
    drawn = record_render(monkeypatch)
    f0 = character_keys.pose_bytes(deck, Status.WORKING, agent=Agent.CLAUDE, label="name", frame=0)
    f2 = character_keys.pose_bytes(deck, Status.WORKING, agent=Agent.CLAUDE, label="name", frame=2)
    assert f0 != f2, "the working pose did not bob through its baked frames"
    assert set(drawn.stems) == {"custom-typing"}


def test_the_marquee_gap_is_the_style_files(
    deck: FakeMini,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    use_style: Callable[[Path], None],
) -> None:
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    label = "a-long-session-name-that-scrolls"
    size: tuple[int, int] = deck.key_image_format()["size"]
    assert render.caption_scrolls(label, render.caption_width(size))
    scrolled = round((render._text_width(label) + 12) / render._SCROLL_PX_PER_FRAME)
    second_copy = render.SCROLL_REST_FRAMES + scrolled - 1
    frames = (0, second_copy)

    def keys_with_gap(gap: int) -> list[bytes]:
        use_style(write_style(tmp_path, marquee_gap=gap))
        return [
            character_keys.pose_bytes(
                deck, Status.IDLE, agent=Agent.CLAUDE, label=label, name_frame=f
            )
            for f in frames
        ]

    narrow, wide = keys_with_gap(12), keys_with_gap(40)
    assert narrow[0] == wide[0]
    assert narrow != wide, "the marquee gap in the style file changed nothing"


def test_kit_and_miso_draw_different_keys_for_one_status(deck: FakeMini) -> None:
    kit = character_keys.pose_bytes(deck, Status.WORKING, agent=Agent.CLAUDE, label="A")
    miso = character_keys.pose_bytes(deck, Status.WORKING, agent=Agent.CODEX, label="A")
    assert kit != miso, "Miso's working key is Kit's"


def test_a_codex_session_opens_only_miso_frames(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn = record_render(monkeypatch)
    for status in Status:
        character_keys.pose_bytes(deck, status, agent=Agent.CODEX)
    assets = Path(__file__).resolve().parents[2] / "assets"
    assert drawn.paths, "Miso opened no pose file"
    assert {p.parent.parent for p in drawn.paths} == {assets / "Miso" / "frames"}


def test_a_missing_miso_pose_falls_back_to_a_miso_text_tile(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    captions: list[str] = []
    real_text_key = character_keys.text_key

    def text_key(deck: Any, label: str, **kwargs: Any) -> Any:
        captions.append(label)
        return real_text_key(deck, label, **kwargs)

    monkeypatch.setattr(character_keys, "text_key", text_key)
    character_keys.cache_clear()
    assert character_keys.pose_bytes(deck, Status.WORKING, agent=Agent.CODEX)
    assert captions == ["Miso"]


def test_a_scrolling_name_opens_each_picture_once(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch
) -> None:
    character_keys.pose_bytes(deck, Status.WORKING, agent=Agent.CLAUDE)
    character_keys._figure.cache_clear()
    opened: list[Path] = []
    real_open = Image.open
    monkeypatch.setattr(
        character_keys.Image,
        "open",
        lambda path, formats: opened.append(path) or real_open(path, formats=formats),
    )
    character_keys._pose_union_bbox(character_keys._pose(Agent.CLAUDE, Status.WORKING))
    opened.clear()
    drawn = {
        character_keys.pose_bytes(
            deck, Status.WORKING, agent=Agent.CLAUDE, label="W" * 40, frame=frame, name_frame=frame
        )
        for frame in range(84)
    }
    assert len(drawn) == 84
    assert len(opened) == len(set(opened)) == 42


def test_names_do_not_stay_on_a_shared_figure(deck: FakeMini) -> None:
    def key(label: str | None) -> bytes:
        return character_keys.pose_bytes(
            deck, Status.WORKING, agent=Agent.CLAUDE, label=label, frame=3
        )

    plain = key(None)
    key("one")
    key("W" * 40)
    character_keys._cached_bytes.cache_clear()
    assert key(None) == plain


def test_a_scrolling_name_keeps_the_drawn_keys_of_the_others(deck: FakeMini) -> None:
    character_keys.pose_bytes(deck, Status.IDLE, agent=Agent.CLAUDE, label="short", frame=0)
    for frame in range(300):
        character_keys.pose_bytes(
            deck, Status.IDLE, agent=Agent.CLAUDE, label="W" * 40, frame=frame, name_frame=frame
        )
    assert character_keys._cached_bytes.cache_info().currsize == 1


def test_a_scrolling_name_is_measured_once(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch
) -> None:
    measured: list[str] = []
    real_length = render._MEASURE_DRAW.textlength

    def textlength(text: str, **kwargs: Any) -> float:
        measured.append(text)
        return real_length(text, **kwargs)

    monkeypatch.setattr(render._MEASURE_DRAW, "textlength", textlength)
    name = "a name no other test measures"
    for frame in range(100):
        character_keys.pose_bytes(
            deck, Status.IDLE, agent=Agent.CLAUDE, label=name, frame=frame, name_frame=frame
        )
    assert measured == [name]


def test_the_character_folder_is_looked_up_once(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    user_dir = tmp_path / "characters"
    monkeypatch.setattr(character_keys, "_USER_CHARACTERS_DIR", user_dir)
    looked_up: list[Path] = []
    real_is_dir = Path.is_dir
    monkeypatch.setattr(Path, "is_dir", lambda path: looked_up.append(path) or real_is_dir(path))
    for frame in range(100):
        character_keys.pose_bytes(deck, Status.IDLE, agent=Agent.CLAUDE, label="A", frame=frame)
    assert looked_up == [user_dir / "Kit" / "frames"]


def test_a_pose_the_manifest_does_not_list_loops_over_twelve_frames(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _seed_baked_frames(tmp_path, Status.WORKING, [f"#{20 * i + 10:02x}6464" for i in range(13)])
    (tmp_path / "Kit" / "frames" / "frames.json").unlink()
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)

    keys = [
        character_keys.pose_bytes(deck, Status.WORKING, agent=Agent.CLAUDE, frame=frame)
        for frame in range(13)
    ]

    assert len(set(keys[:12])) == 12
    assert keys[12] == keys[0]


def test_every_frame_of_a_pose_is_scaled_by_one_crop(
    deck: FakeMini, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    small, large = Image.new("RGBA", (240, 240)), Image.new("RGBA", (240, 240))
    small.paste((255, 0, 0, 255), (100, 100, 140, 140))
    large.paste((255, 0, 0, 255), (20, 20, 220, 220))
    stem = style.current_style().poses[Agent.CLAUDE][Status.WORKING]
    seed_frames(tmp_path / "Kit", {stem: [small, large]})
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)

    img = character_keys._render_pose(deck, Agent.CLAUDE, Status.WORKING, frame=0)

    red = img.getchannel("R")
    figure = red.point(lambda v: 255 if v > 200 else 0).getbbox()
    assert figure is not None
    assert figure[2] - figure[0] < 30


def test_a_name_just_wider_than_the_caption_scrolls(deck: FakeMini) -> None:
    width = render.caption_width(deck.key_image_format()["size"])
    name = next("i" * n for n in range(1, 200) if render.caption_scrolls("i" * n, width))

    def key(name_frame: int) -> bytes:
        return character_keys.pose_bytes(
            deck, Status.IDLE, agent=Agent.CLAUDE, label=name, name_frame=name_frame
        )

    assert key(0) != key(render.SCROLL_REST_FRAMES + 3)


@pytest.mark.parametrize(
    "change, colour, stem",
    [
        ({"deck_colours": {"error": "#00FF00"}}, (0, 255, 0), None),
        ({"poses": {"Kit": {"error": "custom-error-pose"}}}, None, "custom-error-pose"),
    ],
    ids=["ring", "pose"],
)
def test_a_key_already_drawn_is_drawn_again_for_another_style_file(
    deck: FakeMini,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    change: dict[str, Any],
    colour: tuple[int, int, int] | None,
    stem: str | None,
) -> None:
    _seed_poses(tmp_path, {*real_style_json()["poses"]["Kit"].values(), "custom-error-pose"})
    monkeypatch.setattr(character_keys, "_ASSETS_DIR", tmp_path)
    drawn = record_render(monkeypatch)
    character_keys.pose_bytes(deck, Status.ERROR, agent=Agent.CLAUDE)
    colours, stems = list(drawn.colours), list(drawn.stems)
    drawn.colours.clear()
    drawn.stems.clear()

    monkeypatch.setattr(style, "STYLE_PATH", write_style(tmp_path, **change))
    character_keys.pose_bytes(deck, Status.ERROR, agent=Agent.CLAUDE)

    assert drawn.colours == [colour or colours[0]]
    if stem is not None:
        assert set(drawn.stems) == {stem} != set(stems)
