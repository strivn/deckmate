# /// script
# requires-python = ">=3.12"
# dependencies = ["openai>=2", "python-dotenv", "pillow>=13"]
# [tool.uv]
# exclude-newer = "2026-12-10T00:00:00Z"
# ///
"""Generate one image: through Codex on a ChatGPT sign-in, or the Image API with explicit --api."""

import argparse
import base64
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from dotenv import dotenv_values
from openai import OpenAI, OpenAIError
from PIL import Image

MODEL = "gpt-image-2.5-flare"
QUALITY = "medium"
SIZE = "1024x1024"
API_ADDRESS = "https://api.openai.com/v1"

LOG_LOCK = threading.Lock()


class UsageError(Exception):
    pass


def prompt_block(path: Path) -> str:
    if not path.is_file():
        raise UsageError(f"character brief not found: {path}")
    lines = path.read_text().splitlines()
    if "## Prompt block" not in lines:
        raise UsageError(f"{path} has no '## Prompt block' heading")
    quoted: list[str] = []
    for line in lines[lines.index("## Prompt block") + 1 :]:
        if line.startswith(">"):
            quoted.append(line.removeprefix(">").strip())
        elif quoted:
            break
    if not quoted:
        raise UsageError(f"{path} has no quoted paragraph under '## Prompt block'")
    return " ".join(quoted)


def build_prompt(prompt: str, brief: Path | None, no_brief: bool) -> str:
    if brief is None or no_brief:
        return prompt
    return f"{prompt_block(brief)} {prompt}"


def load_key(env_file: Path | None) -> str:
    if env_file is not None:
        key = dotenv_values(env_file).get("OPENAI_API_KEY")
        where = str(env_file)
    else:
        key = os.environ.get("OPENAI_API_KEY")
        where = "the environment"
    if not key:
        raise UsageError(f"OPENAI_API_KEY is missing from {where}")
    return key


def api_client(key: str) -> OpenAI:
    return OpenAI(api_key=key, base_url=API_ADDRESS)


def check_png(
    source: Path | io.BytesIO, refusal: str = "the image model gave no valid PNG; no image saved"
) -> None:
    try:
        with Image.open(source, formats=["PNG"]) as image:
            image.load()
    except (OSError, SyntaxError) as error:
        raise UsageError(refusal) from error


def save_new(out: Path, data: bytes, when: str) -> None:
    try:
        with open(out, "xb") as out_file:
            out_file.write(data)
    except FileExistsError:
        raise UsageError(f"output appeared {when}: {out}") from None


def generate(prompt: str, out: Path, refs: list[Path], client: Any, log: Path) -> dict[str, Any]:
    if out.exists():
        raise UsageError(f"output already exists: {out}")
    for folder in (out.parent, log.parent):
        folder.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    with ExitStack() as stack:
        images = [stack.enter_context(open(ref, "rb")) for ref in refs]
        result = client.images.edit(
            model=MODEL,
            image=images,
            prompt=prompt,
            size=SIZE,
            quality=QUALITY,
            background="transparent",
            output_format="png",
        )
    seconds = round(time.monotonic() - start, 1)

    data = base64.b64decode(result.data[0].b64_json)
    check_png(io.BytesIO(data))
    save_new(out, data, "during the call")
    details = result.usage.input_tokens_details
    img_in, txt_in, img_out = details.image_tokens, details.text_tokens, result.usage.output_tokens
    record = {
        "out": str(out),
        "seconds": seconds,
        "img_in": img_in,
        "txt_in": txt_in,
        "img_out": img_out,
    }
    with LOG_LOCK, open(log, "a") as log_file:
        log_file.write(json.dumps(record) + "\n")
    return record


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prompt")
    parser.add_argument("out", type=Path)
    parser.add_argument("--ref", action="append", type=Path, required=True)
    parser.add_argument("--brief", type=Path, help="Your brief: its prompt block leads the prompt")
    parser.add_argument("--no-brief", action="store_true")
    parser.add_argument("--env-file", type=Path, help="Read OPENAI_API_KEY from here for --api")
    parser.add_argument("--log", type=Path)
    parser.add_argument(
        "--api", action="store_true", help="Explicitly use separately billed Image API"
    )
    args = parser.parse_args(argv)
    if args.log is None:
        args.log = args.out.parent / "calls.jsonl"
    return args


def generate_subscription(prompt: str, out: Path, refs: list[Path], log: Path) -> dict[str, Any]:
    if out.exists():
        raise UsageError(f"output already exists: {out}")
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="deckmate-image-") as folder:
        destination = Path(folder) / "image.png"
        command = [
            "codex",
            "--no-daemon",
            "exec",
            "--ignore-user-config",
            "-c",
            "features.hooks=false",
            "--skip-git-repo-check",
            "--ephemeral",
            "--sandbox",
            "workspace-write",
            "-C",
            folder,
        ]
        for ref in refs:
            command.extend(["--image", str(ref.resolve())])
        instruction = (
            "Use only native image generation through ChatGPT sign-in. Do not use API keys, "
            "paid APIs, HTTP clients, code-drawn substitutes, or other agents. "
            "If native image generation is unavailable, stop and report it. "
            "Generate exactly one PNG using the attached references. "
            f"Save or copy the generated PNG to {destination}. "
            "Do not alter settings or project files. Image request follows:\n" + prompt
        )
        environment = {
            key: value
            for key, value in os.environ.items()
            if key not in {"OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_API_KEY"}
        }
        try:
            auth = subprocess.run(
                ["codex", "login", "status"],
                text=True,
                capture_output=True,
                env=environment,
                timeout=10,
                check=False,
            )
            if auth.returncode or "Logged in using ChatGPT" not in auth.stdout + auth.stderr:
                raise UsageError("Codex must be signed in using ChatGPT; API-key auth is refused.")
            result = subprocess.run(
                command,
                input=instruction,
                text=True,
                capture_output=True,
                env=environment,
                timeout=600,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise UsageError(
                "Codex subscription generation failed or timed out; no API fallback."
            ) from exc
        if result.returncode or not destination.is_file():
            raise UsageError(
                "Codex did not produce an image; check CLI access or use built-in image tools. "
                "No API fallback."
            )
        check_png(destination)
        out.parent.mkdir(parents=True, exist_ok=True)
        save_new(out, destination.read_bytes(), "during generation")
    record = {
        "route": "codex-subscription",
        "out": str(out),
        "prompt": prompt,
        "seconds": round(time.monotonic() - start, 1),
    }
    log.parent.mkdir(parents=True, exist_ok=True)
    with LOG_LOCK, log.open("a") as stream:
        stream.write(json.dumps(record) + "\n")
    return record


def main(argv: list[str] | None = None, client: Any = None) -> int:
    args = parse_args(argv)
    try:
        if args.out.exists():
            raise UsageError(f"output already exists: {args.out}")
        prompt = build_prompt(args.prompt, args.brief, args.no_brief)
        if args.api:
            key = load_key(args.env_file)
            if client is None:
                client = api_client(key)
            record = generate(prompt, args.out, args.ref, client, args.log)
        else:
            record = generate_subscription(prompt, args.out, args.ref, args.log)
    except UsageError as error:
        print(error, file=sys.stderr)
        return 2
    except OpenAIError as error:
        print(f"not made: {args.out}: {error}", file=sys.stderr)
        return 2
    print(json.dumps(record))
    return 0


if __name__ == "__main__":
    sys.exit(main())
