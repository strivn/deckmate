# /// script
# requires-python = ">=3.12"
# dependencies = ["openai>=2", "python-dotenv", "pillow>=13"]
# [tool.uv]
# exclude-newer = "2026-12-10T00:00:00Z"
# ///
"""Generate N variants of every prompt in a prompts file, plus a labelled contact sheet.

An image that is already there is kept, so a second run makes only the missing ones.
"""

import argparse
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import generate
from openai import OpenAIError
from PIL import Image, ImageDraw, ImageOps

TILE = 256
LABEL = 24

PROMPT_ID = re.compile(r"(?!contact)[a-z0-9_-]{1,64}", re.IGNORECASE | re.ASCII)


def read_prompts(path: Path) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        key_id, separator, prompt = line.partition("\t")
        if not separator:
            raise generate.UsageError(f"{path}: line has no tab between ID and prompt: {line!r}")
        if not PROMPT_ID.fullmatch(key_id):
            raise generate.UsageError(
                f"{path}: an ID has 1 to 64 letters, digits, - and _ only "
                f"and does not start with 'contact', got {key_id!r}"
            )
        if key_id.casefold() in (known.casefold() for known, _ in pairs):
            raise generate.UsageError(f"{path}: the ID {key_id!r} comes twice")
        pairs.append((key_id, prompt))
    return pairs


def contact_sheet(rows: list[tuple[str, list[Path]]]) -> Image.Image:
    columns = max(len(tiles) for _, tiles in rows)
    sheet = Image.new("RGBA", (columns * TILE, len(rows) * (LABEL + TILE)), "white")
    draw = ImageDraw.Draw(sheet)
    for row, (_, tiles) in enumerate(rows):
        top = row * (LABEL + TILE)
        for column, tile_path in enumerate(tiles):
            left = column * TILE
            made = tile_path.exists()
            draw.text((left + 4, top + 6), tile_path.stem + ("" if made else ": missing"), "black")
            if not made:
                continue
            tile = ImageOps.contain(
                Image.open(tile_path, formats=["PNG"]).convert("RGBA"), (TILE, TILE)
            )
            offset = (left + (TILE - tile.width) // 2, top + LABEL + (TILE - tile.height) // 2)
            sheet.alpha_composite(tile, offset)
    return sheet


def save_sheet(sheet: Image.Image, folder: Path) -> Path:
    path = folder / "contact.png"
    number = 2
    while path.exists():
        path = folder / f"contact-{number}.png"
        number += 1
    sheet.save(path)
    return path


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prompts", type=Path)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--ref", action="append", type=Path, required=True)
    parser.add_argument("--variants", type=int, default=3, choices=range(1, 10))
    parser.add_argument(
        "--brief", type=Path, help="Your brief: its prompt block leads each prompt"
    )
    parser.add_argument("--no-brief", action="store_true")
    parser.add_argument("--env-file", type=Path, help="Read OPENAI_API_KEY from here for --api")
    parser.add_argument(
        "--api", action="store_true", help="Explicitly use separately billed Image API"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, client: Any = None) -> int:
    args = parse_args(argv)
    try:
        key = generate.load_key(args.env_file) if args.api else ""
        prompts = read_prompts(args.prompts)
        if not prompts:
            raise generate.UsageError(f"{args.prompts} has no prompts")
        outputs = {
            key_id: [args.out_dir / f"{key_id}{n}.png" for n in range(1, args.variants + 1)]
            for key_id, _ in prompts
        }
        kept = [path for paths in outputs.values() for path in paths if path.exists()]
        for path in kept:
            generate.check_png(path, f"not a readable PNG image, move it away: {path}")
        full_prompts = {
            key_id: generate.build_prompt(prompt, args.brief, args.no_brief)
            for key_id, prompt in prompts
        }
        if args.api and client is None:
            client = generate.api_client(key)

        args.out_dir.mkdir(parents=True, exist_ok=True)
        log = args.out_dir / "calls.jsonl"
        with ThreadPoolExecutor() as pool:
            futures = {
                path: pool.submit(
                    generate.generate, full_prompts[key_id], path, args.ref, client, log
                )
                if args.api
                else pool.submit(
                    generate.generate_subscription, full_prompts[key_id], path, args.ref, log
                )
                for key_id, paths in outputs.items()
                for path in paths
                if path not in kept
            }
            for path in kept:
                print(f"kept: {path}")
            failed = False
            for path, future in futures.items():
                try:
                    print(json.dumps(future.result()))
                except (generate.UsageError, OpenAIError, OSError) as error:
                    failed = True
                    print(f"not made: {path}: {error}", file=sys.stderr)
    except generate.UsageError as error:
        print(error, file=sys.stderr)
        return 2
    print(f"contact sheet: {save_sheet(contact_sheet(list(outputs.items())), args.out_dir)}")
    return 2 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
