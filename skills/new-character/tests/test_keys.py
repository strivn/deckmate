from __future__ import annotations

from pathlib import Path

import generate
import keys
import openai
import pytest
from conftest import png_bytes
from PIL import Image


@pytest.fixture
def made(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    names: list[str] = []

    def draw(prompt: str, out: Path, refs: list[Path], log: Path) -> dict[str, str]:
        names.append(out.name)
        if "fail" in prompt:
            raise generate.UsageError("no image")
        out.write_bytes(png_bytes())
        return {"out": str(out)}

    monkeypatch.setattr(generate, "generate_subscription", draw)
    return names


def _round(folder: Path, prompts: str, variants: int = 1) -> int:
    path = folder / "prompts.tsv"
    path.write_text(prompts)
    ref = str(folder / "ref.png")
    return keys.main([str(path), str(folder), "--ref", ref, "--variants", str(variants)])


def test_each_round_keeps_the_sheets_before_it(
    tmp_path: Path, made: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    sheets = []
    for key_id in ("tea", "nap", "run"):
        assert _round(tmp_path, f"{key_id}\tA pose\n") == 0
        sheets.append(capsys.readouterr().out.splitlines()[-1])
        newest = Path(sheets[-1].removeprefix("contact sheet: "))
        newest.write_text(key_id)

    names = ("contact.png", "contact-2.png", "contact-3.png")
    assert sheets == [f"contact sheet: {tmp_path / name}" for name in names]
    assert [(tmp_path / name).read_text() for name in names] == ["tea", "nap", "run"]


def test_a_second_run_makes_only_the_missing_images(
    tmp_path: Path, made: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert _round(tmp_path, "tea\tA pose\nnap\tfail\nrun\tA pose\n", variants=2) == 2
    assert sorted(made) == ["nap1.png", "nap2.png", "run1.png", "run2.png", "tea1.png", "tea2.png"]
    output = capsys.readouterr()
    assert output.err.count("not made: ") == 2
    assert output.out.splitlines()[-1] == f"contact sheet: {tmp_path / 'contact.png'}"

    made.clear()
    (tmp_path / "tea2.png").unlink()
    assert _round(tmp_path, "tea\tA pose\nnap\tA pose\nrun\tA pose\n", variants=2) == 0
    assert sorted(made) == ["nap1.png", "nap2.png", "tea2.png"]
    assert capsys.readouterr().out.count("kept: ") == 3


def test_a_missing_image_leaves_its_tile_white(tmp_path: Path, made: list[str]) -> None:
    assert _round(tmp_path, "tea\tA pose\nnap\tfail\n") == 2

    with Image.open(tmp_path / "contact.png") as sheet:
        middles = [
            sheet.getpixel((keys.TILE // 2, row * (keys.LABEL + keys.TILE) + keys.LABEL + 128))
            for row in range(2)
        ]
    assert middles == [(255, 128, 0, 255), (255, 255, 255, 255)]


def test_an_image_that_cannot_be_read_stops_the_run_before_the_first_call(
    tmp_path: Path, made: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "tea1.png").write_bytes(png_bytes()[:45])

    assert _round(tmp_path, "tea\tA pose\nnap\tA pose\n") == 2

    assert made == []
    refusal = f"not a readable PNG image, move it away: {tmp_path / 'tea1.png'}"
    assert refusal in capsys.readouterr().err


def test_a_refused_api_call_still_leaves_a_sheet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: object) -> None:
        raise openai.OpenAIError("no credit")

    monkeypatch.setattr(generate, "generate", refuse)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    (tmp_path / "prompts.tsv").write_text("tea\tA pose\n")
    arguments = [str(tmp_path / "prompts.tsv"), str(tmp_path), "--ref", "ref.png", "--api"]

    assert keys.main(arguments) == 2
    assert (tmp_path / "contact.png").exists()


@pytest.mark.parametrize(
    "key_id",
    [
        "../tea",
        "/tmp/tea",
        "tea/cup",
        "..",
        "",
        "tea cup",
        "th\u00e9",
        "\u212a",
        "t" * 65,
        "Contact-",
    ],
)
def test_an_id_that_is_not_a_file_name_is_refused_before_the_first_call(
    tmp_path: Path, made: list[str], key_id: str
) -> None:
    assert _round(tmp_path, f"nap\tA pose\n{key_id}\tA pose\n") == 2
    assert made == []


def test_an_id_that_comes_twice_is_refused(tmp_path: Path, made: list[str]) -> None:
    assert _round(tmp_path, "tea\tA pose\nTea\tAnother pose\n") == 2
    assert made == []


def test_only_png_pictures_are_read(tmp_path: Path, made: list[str]) -> None:
    Image.new("RGB", (8, 8)).save(tmp_path / "tea1.png", format="GIF")
    assert _round(tmp_path, "tea\tA pose\n") == 2
    assert made == []


@pytest.mark.parametrize("variants", [0, 10])
def test_a_number_of_variants_that_mixes_up_ids_is_refused(
    tmp_path: Path, made: list[str], variants: int
) -> None:
    with pytest.raises(SystemExit):
        _round(tmp_path, "tea\tA pose\n", variants=variants)
    assert made == []
