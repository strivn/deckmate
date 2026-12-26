---
name: new-character
description: Make your own animated pixel-art character for deckmate and choose it for Claude Code or Codex. Turns a brief you fill in plus your reference images into still masters (one image-model call each), animates every loop in code, and bakes the frames into the folder deckmate reads. Use when the user wants their own deckmate character, a new pose or loop for one, a redrawn master, or to switch which character stands for an agent.
---

# Make a deckmate character

deckmate shows each coding session as a looping pixel-art character. This skill makes a character of the user's own. The image model draws one still master per pose; every frame of every loop is then drawn in code from that master's pixels, so nothing shimmers between frames. deckmate's bundled characters are reserved: make a new one, never a copy of them.

Paths below are relative to this skill's folder (the folder holding this file). Every script declares its own dependencies, so `uv run` needs no setup. The `.lock` file beside a script fixes the version of each package; `--locked` stops when the two do not match, so keep it in every command.

## Where things live

```
~/deckmate-characters/<Name>/       the user's workspace; any folder works
  brief.md                          filled-in copy of brief-template.md
  refs/                             the user's reference images
  keys/                             candidate images, prompts.tsv, contact.png, calls.jsonl
  masters/                          one picked image per pose: working.png, idle.png, ...
  recipe.py                         copy of example/recipe.py, changed to suit the character
  recipe.py.lock                    copy of example/recipe.py.lock, the package versions it runs with
  previews/                         <Name>-<pose>.gif, each loop on black

~/Library/Application Support/strivn.deckmate/characters/    what deckmate reads
  <Name>/frames/<Name>-<pose>/frame_NN.png                   240 by 240 RGBA
  <Name>/frames/frames.json                                  stem to frame count
  style.json                                                 which character stands for which agent
```

`scripts/bake.py` writes the second tree; never edit it by hand. deckmate reads it at start, so tell the user to restart the dock and the deck daemon after a change: `/deckmate:stop dock` then `/deckmate:start dock` (and `deck`) with the plugin, or `.venv/bin/deckmate stop dock` then `.venv/bin/deckmate start dock`, in `~/.local/share/deckmate`, after a clone install.

## Image route

1. **Default: Codex CLI on the user's ChatGPT subscription.** `codex login status` must say "Logged in using ChatGPT". No API key is used and no extra bill arises; the plan's usage limits apply. One call takes one to two minutes; run batches in the background.
2. **`--api`: the OpenAI Image API**, billed separately. It reads `OPENAI_API_KEY` from the environment, or from `--env-file PATH`, and always calls `https://api.openai.com`; `OPENAI_BASE_URL` is ignored. Use it only when the user asks for it.
3. If the current assistant has its own image tool, it may use that instead: attach the references, ask for one still per pose with a transparent background, and save the pick into `masters/`.

Never switch from the subscription route to the API on a failure. Report the failure instead. Existing files are never overwritten; generation failures exit with code 2. When some images of a `keys.py` run fail, the others and the contact sheet are still made: run the same command again, and it makes only the missing ones.

## Steps

1. **Brief.** Copy `brief-template.md` to the workspace as `brief.md` and fill it in with the user: numbered consistency rules, a palette, the reference files, the prompt block (quoted under `## Prompt block`, prepended to every prompt), and the poses. `example/brief.md` is a filled-in example. When colours come from a single reference image, confirm each one with the user.
2. **References.** The user drops images into `refs/`. With none, generate a front-facing study from the brief, passing a plain colour swatch as the only `--ref` (the scripts need one), and use the pick as the reference.
3. **Keys.** Write `keys/prompts.tsv`, one `ID<TAB>prompt` line per pose idea (an ID names image files: letters, digits, `-` and `_` only, and not starting with `contact`, the name of the sheets), and run `keys.py`. It makes N variants of each line (`--variants`, 1 to 9) and a labelled `contact.png`, or `contact-2.png` and so on beside the sheets of earlier rounds. Show the user the sheet it names; they pick one key per pose or ask for another round. An image that is there is never made again, also when its prompt has changed, so give a new round new IDs.
4. **Masters.** Copy each pick to `masters/<pose>.png`. Check it at full size against every consistency rule. On a miss, regenerate that pose with `generate.py`, passing the closest accepted master as an extra `--ref`.
5. **Recipe.** Copy `example/recipe.py` and `example/recipe.py.lock` to the workspace. In the copy, change the `sys.path.insert` line to the full path of this skill's `scripts/` folder, then adapt the motion. When `--locked` reports a missing or outdated lockfile, because you added a package or the recipe is older than its lock, run `uv lock --script recipe.py`. It needs a `working` and an `idle` master and bakes four loops: `<Name>-working`, `<Name>-idle`, `<Name>-question` (a "?" bubble pops up) and `<Name>-permission` (a "!" bubble).
6. **Review.** Show the user every GIF in `previews/`, plus a zoomed crop of every region the recipe moves and its neighbours across all frames. Change the recipe, rerun, show again.
7. **Choose.** `bake.py choose <Name> --agent claude` (or `codex`) writes `style.json`: the four loops cover all nine statuses deckmate draws (a session that stopped on an error shows the idle loop; a character chosen with an earlier version of this skill shows "!" there until you choose it again), and other agents' choices stay. `--pose STATUS=STEM` points one status at another baked loop. A loop that was never baked is refused. To go back to a character that comes with deckmate, choose it by name: `bake.py choose Kit --agent claude` or `bake.py choose Miso --agent codex`.

## Commands

```bash
# Candidate keys, 3 per prompt, and a contact sheet (subscription route)
uv run --locked scripts/keys.py ~/deckmate-characters/Bolt/keys/prompts.tsv ~/deckmate-characters/Bolt/keys \
  --brief ~/deckmate-characters/Bolt/brief.md --ref ~/deckmate-characters/Bolt/refs/bolt.png --variants 3

# One image, e.g. a redrawn master
uv run --locked scripts/generate.py "Pose: sits with its eyes shut" ~/deckmate-characters/Bolt/masters/idle.png \
  --brief ~/deckmate-characters/Bolt/brief.md --ref ~/deckmate-characters/Bolt/masters/working.png

# The same through the Image API (separately billed)
uv run --locked scripts/generate.py "Pose: ..." out.png --api --brief brief.md --ref refs/bolt.png

# Every loop from the masters, baked where deckmate reads them
uv run --locked ~/deckmate-characters/Bolt/recipe.py --workspace ~/deckmate-characters/Bolt --name Bolt

# Bolt stands for Claude Code
uv run --locked scripts/bake.py choose Bolt --agent claude

# This skill's tests; the one live test runs only with NEW_CHARACTER_LIVE=1
uv run --locked tests/run.py
```

A recipe copied out of this folder imports `sprite_ops` and `bake` from here, through its `sys.path.insert` line.

## The recipe pattern

A loop is a list of 1024 by 1024 RGBA frames drawn from one master, passed to `bake.export_pose`. Frames play at 7 per second; one art pixel is 6 canvas pixels (`sprite_ops.PX`). Points are `(x, y)` in canvas pixels from the top left.

- `sprite_ops.fit(master, box)` places the figure on the canvas, `box` px on its longer side (default 800), 10 px above the bottom; `fit_like(edit, master, box)` places an edit of a master where the master lands.
- `shift(img, dy)` bobs the figure `dy` px, up when positive; `blink` closes its eyes (it finds two compact dark pupils; the example skips the blink when it finds none); `bend_tail(img, mask, pivot, angle)` swings a masked part by `angle` degrees, clockwise when positive, keeping its base at `pivot` still.
- `bubble("?")`, `place(symbol, width, centre)` and `pop_mix(frames)` make a symbol pop up beside the head and back: `width` is in px, `centre` is a point, and `pop_mix` gives one value per frame, 0 for small beside the head and 1 for big.
- `drift(sprite, width, path, t, sway)` floats a small sprite, fading in and out: `width` and `sway` (sideways swing) are in px, `path` is the start and end point of its bottom centre, `t` goes from 0 to 1.
- `place` and `drift` return a full-canvas layer to composite over the frame.
- `paste_changes(img, edit, box)` takes only the changed pixels of an aligned edit inside `box` `(x0, y0, x1, y1)`, for a local fix; nothing outside `box` changes.

Keep every pixel outside the moving part identical across frames. A pose that changes only part of a master (a raised arm, closed eyes) is an edit of that master: pass the master as the only reference and say "keep every pixel identical except …".

## Checking the art

- **Judge at the target size.** The deck shows 72 by 72 and the dock 48 points; look at every key and loop that small on black as well as at full size.
- **Count the limbs at full size before showing a key.** Contact sheets hide extra paws, fingers and dropped props.
- **Actions come from the visible arm.** When the pose hides one arm, the other does the action; say so in the prompt.
- **Tell states apart by shape and colour, not glyph alone.** At 72 px a "?" and a "!" look alike; give them different inks, as the example does.
- **Do not splice a key back into a master.** Pasted rectangles leave seams; use the whole edit and paste only small local fixes.
- **Draw symbols in the character's style for a finished look.** `bubble` is plain next to generated art. Generate the symbol once (`--no-brief`, one master as the style reference), crop it, and pass it to `place` instead. When mirroring a bubble, flip the shell only and keep the glyph upright.
- **Mirror a reference to set the facing.**
