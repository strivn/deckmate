from __future__ import annotations

import base64
from types import SimpleNamespace

import generate
import keys
import pytest
from conftest import png_bytes
from openai import OpenAIError


@pytest.mark.parametrize("script", ["generate", "keys"])
def test_the_key_goes_to_openai_whatever_the_environment_says(tmp_path, monkeypatch, script):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://elsewhere.test/v1")
    addresses = []

    def draw(prompt, out, refs, client, log):
        addresses.append(str(client.base_url))
        raise generate.UsageError("no call in a test")

    monkeypatch.setattr(generate, "generate", draw)
    prompts = tmp_path / "prompts.tsv"
    prompts.write_text("tea\tDrinks tea\n")
    ref = str(tmp_path / "ref.png")
    if script == "generate":
        code = generate.main(["Tea", str(tmp_path / "tea.png"), "--api", "--ref", ref])
    else:
        code = keys.main(
            [str(prompts), str(tmp_path / "keys"), "--api", "--ref", ref, "--variants", "1"]
        )
    assert code == 2
    assert addresses == ["https://api.openai.com/v1/"]


class Images:
    def __init__(self, data: bytes) -> None:
        self.images = self
        self.data = data
        self.calls = 0

    def edit(self, **_: object) -> SimpleNamespace:
        self.calls += 1
        details = SimpleNamespace(image_tokens=1, text_tokens=1)
        usage = SimpleNamespace(input_tokens_details=details, output_tokens=1)
        picture = SimpleNamespace(b64_json=base64.b64encode(self.data).decode())
        return SimpleNamespace(data=[picture], usage=usage)


@pytest.fixture
def ref(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    path = tmp_path / "ref.png"
    path.write_bytes(png_bytes())
    return str(path)


def test_a_paid_image_is_saved_in_a_folder_that_was_not_there(tmp_path, ref):
    out = tmp_path / "masters" / "idle.png"
    log = tmp_path / "logs" / "calls.jsonl"
    client = Images(png_bytes())
    arguments = ["Nap", str(out), "--api", "--ref", ref, "--log", str(log)]

    assert generate.main(arguments, client) == 0

    assert out.read_bytes() == png_bytes()
    assert log.exists()


def test_a_folder_that_cannot_be_made_costs_no_image(tmp_path, ref):
    (tmp_path / "masters").write_text("a file")
    client = Images(png_bytes())

    with pytest.raises(OSError):
        generate.main(["Nap", str(tmp_path / "masters" / "i.png"), "--api", "--ref", ref], client)

    assert client.calls == 0


def test_an_api_error_exits_2_with_its_message_and_saves_nothing(tmp_path, ref, capsys):
    class Refusing(Images):
        def edit(self, **_: object) -> SimpleNamespace:
            raise OpenAIError("quota exceeded")

    out = tmp_path / "idle.png"

    assert generate.main(["Nap", str(out), "--api", "--ref", ref], Refusing(b"")) == 2

    assert "quota exceeded" in capsys.readouterr().err
    assert not out.exists()


def test_a_file_that_appears_during_the_call_is_kept(tmp_path, ref, capsys):
    out = tmp_path / "idle.png"

    class Racing(Images):
        def edit(self, **kwargs: object) -> SimpleNamespace:
            out.write_bytes(b"keep")
            return super().edit(**kwargs)

    assert generate.main(["Nap", str(out), "--api", "--ref", ref], Racing(png_bytes())) == 2

    assert f"output appeared during the call: {out}" in capsys.readouterr().err
    assert out.read_bytes() == b"keep"


@pytest.mark.parametrize("data", [b"not an image", png_bytes()[:45]])
def test_an_answer_that_is_no_png_is_not_saved_and_the_sheet_is_still_made(tmp_path, ref, data):
    prompts = tmp_path / "prompts.tsv"
    prompts.write_text("tea\tDrinks tea\n")
    arguments = [str(prompts), str(tmp_path), "--api", "--ref", ref, "--variants", "1"]

    assert keys.main(arguments, Images(data)) == 2

    assert not (tmp_path / "tea1.png").exists()
    assert (tmp_path / "contact.png").exists()
