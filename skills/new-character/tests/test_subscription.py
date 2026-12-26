from __future__ import annotations

import json
import subprocess
from pathlib import Path

import generate
import pytest
from conftest import png_bytes
from PIL import Image


def test_default_generation_uses_codex_without_an_api_key(tmp_path, monkeypatch):
    def run(command, **kwargs):
        if command == ["codex", "login", "status"]:
            return subprocess.CompletedProcess(command, 0, "", "Logged in using ChatGPT")
        assert command[:3] == ["codex", "--no-daemon", "exec"]
        assert "--image" in command
        assert kwargs["input"].startswith("Use only native image generation")
        assert "OPENAI_API_KEY" not in kwargs["env"]
        assert not kwargs.get("shell")
        output_dir = Path(command[command.index("-C") + 1])
        (output_dir / "image.png").write_bytes(png_bytes())
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setenv("OPENAI_API_KEY", "must-not-be-used")
    monkeypatch.setattr(generate.subprocess, "run", run)
    out = tmp_path / "pose.png"
    assert (
        generate.main(["Tea pose", str(out), "--ref", str(tmp_path / "reference with spaces.png")])
        == 0
    )
    assert out.read_bytes() == png_bytes()
    (record,) = (tmp_path / "calls.jsonl").read_text().splitlines()
    assert json.loads(record)["route"] == "codex-subscription"
    assert "usd" not in json.loads(record)


@pytest.mark.parametrize(
    "failure, message",
    [
        ("missing", "did not produce an image"),
        ("invalid", "no valid PNG"),
        ("gif", "no valid PNG"),
        ("nonzero", "did not produce an image"),
        ("timeout", "failed or timed out"),
    ],
)
def test_cli_failures_do_not_create_an_image_or_call_api(
    tmp_path, monkeypatch, capsys, failure, message
):
    def run(command, **kwargs):
        if command == ["codex", "login", "status"]:
            return subprocess.CompletedProcess(command, 0, "", "Logged in using ChatGPT")
        output_dir = Path(command[command.index("-C") + 1])
        if failure == "timeout":
            raise subprocess.TimeoutExpired(command, 600)
        if failure == "invalid":
            (output_dir / "image.png").write_text("not an image")
        if failure == "gif":
            Image.new("RGB", (8, 8)).save(output_dir / "image.png", format="GIF")
        return subprocess.CompletedProcess(command, 1 if failure == "nonzero" else 0, "", "")

    monkeypatch.setattr(generate.subprocess, "run", run)
    out = tmp_path / "pose.png"
    assert generate.main(["Tea pose", str(out), "--ref", str(tmp_path / "ref.png")]) == 2
    assert message in capsys.readouterr().err
    assert not out.exists()


def test_a_file_that_appears_during_generation_is_kept(tmp_path, monkeypatch, capsys):
    out = tmp_path / "pose.png"

    def run(command, **kwargs):
        if command == ["codex", "login", "status"]:
            return subprocess.CompletedProcess(command, 0, "", "Logged in using ChatGPT")
        (Path(command[command.index("-C") + 1]) / "image.png").write_bytes(png_bytes())
        out.write_bytes(b"keep")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(generate.subprocess, "run", run)
    assert generate.main(["Tea", str(out), "--ref", str(tmp_path / "ref.png")]) == 2
    assert f"output appeared during generation: {out}" in capsys.readouterr().err
    assert out.read_bytes() == b"keep"


def test_cli_never_overwrites_output(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("CLI should not run")

    monkeypatch.setattr(generate.subprocess, "run", unexpected)
    out = tmp_path / "pose.png"
    out.write_bytes(b"keep")
    assert generate.main(["Tea", str(out), "--ref", str(tmp_path / "ref.png")]) == 2
    assert out.read_bytes() == b"keep"


@pytest.mark.parametrize(
    "message, code", [("Logged in using an API key", 0), ("", 1), ("unknown", 0)]
)
def test_rejects_non_subscription_login(tmp_path, monkeypatch, message, code):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        assert command == ["codex", "login", "status"]
        return subprocess.CompletedProcess(command, code, "", message)

    monkeypatch.setattr(generate.subprocess, "run", run)
    assert (
        generate.main(["Tea", str(tmp_path / "pose.png"), "--ref", str(tmp_path / "ref.png")]) == 2
    )
    assert len(calls) == 1


def test_a_missing_output_folder_is_made(tmp_path, monkeypatch):
    def run(command, **kwargs):
        if command == ["codex", "login", "status"]:
            return subprocess.CompletedProcess(command, 0, "", "Logged in using ChatGPT")
        (Path(command[command.index("-C") + 1]) / "image.png").write_bytes(png_bytes())
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(generate.subprocess, "run", run)
    out = tmp_path / "poses" / "idle" / "pose.png"

    assert generate.main(["Tea", str(out), "--ref", str(tmp_path / "ref.png")]) == 0
    assert out.read_bytes() == png_bytes()
