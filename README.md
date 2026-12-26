# Deckmate

TLDR; the problem I wanted to solve was to have a fun way to monitor my agents while I was playing games or watching Netflix on full-screen. Deckmate here is the answer for it. It is built primarily for Claude Code and Mac.

![Kit and Miso between a Stream Deck Mini and the side dock, both showing sessions as animated characters](.github/readme/banner.png)

Deckmate shows every running Claude Code and Codex session on your Mac as a small animated character. If you run several agents across different terminals, windows, and worktrees, you can see which session is working, which is planning, and which is waiting for your answer without switching windows.

It draws sessions in a floating dock beside your windows. Optionally, it also draws them on the six keys of an Elgato Stream Deck Mini. Clicking a character opens its session.

Kit, a fox in a green hoodie, stands for each Claude Code session. Miso, a cat in a scarf, stands for each Codex session. A character's pose and the dot beside it show the session's status. You can replace both with [your own characters](#your-own-characters). Deckmate needs macOS 26 or later.

![Browsing the web while Deckmate runs: the side dock at the right edge of the screen shows eight sessions grouped by repository](.github/readme/dock.webp)

*Browsing the web while Deckmate runs. The dock at the right edge shows eight sessions grouped by repository. Red dots mark the three waiting for an answer.*

## Install

You need macOS 26 or later, [`uv`](https://docs.astral.sh/uv/), `jq` (included with macOS), and the Xcode command line tools (`xcode-select --install`) to build the dock. For Claude sessions, use Claude Code 2.1.328 or later. An optional Stream Deck Mini also needs `brew install hidapi`.

Run these commands inside Claude Code:

```
/plugin marketplace add strivn/deckmate
/plugin install deckmate@deckmate
/deckmate:setup
/deckmate:start dock
```

Restart any open Claude sessions because a session loads its hooks when it starts. Then send a prompt, and the session's character appears in the side dock. A new session appears with its first prompt. The Stream Deck Mini shows characters only after you run `/deckmate:start deck`.

Run `/deckmate:status` to check what is running. If nothing appears, see [Troubleshooting](#troubleshooting).

<details>
<summary>Claude Code setup, update notes, interrupted sessions, and other commands</summary>

`/deckmate:setup` copies Deckmate to `~/.local/share/deckmate`, installs its Python environment there, and registers the tracker with launchd so it starts when the dock or deck first connects. It does not turn on the dock or the Stream Deck, though one that was running is updated and runs again afterwards.

After each plugin update, run `/deckmate:setup` again and restart open sessions. A dock that you closed keeps its old version until you start it with `/deckmate:start dock`.

Other plugin commands:

- `/deckmate:start deck` starts the Stream Deck daemon. Add `--home` to show the Home launcher while no session runs (it extracts the launcher icons from your installed apps).
- `/deckmate:status` shows what is running.
- `/deckmate:stop dock` or `/deckmate:stop deck` turns one off. Choosing "Quit deckmate dock" in the menu closes the dock only until the next login.

When you interrupt Claude, a session with the plugin keeps showing its last state until your next prompt. An install from a clone shows it as idle at once, with Claude Code 2.1.335 or later.

</details>

<details>
<summary>For Codex desktop app users: install the Codex plugin</summary>

Run these commands in your terminal:

```bash
codex plugin marketplace add strivn/deckmate
codex plugin add deckmate@deckmate
```

Ask Codex to set Deckmate up and to start the dock. The plugin's `manage` skill runs the same script as the Claude Code commands above. After each plugin update, ask for both again.

Codex runs a plugin's hooks only after you trust them. Open `/hooks`, review Deckmate's hooks, and trust them. Restart any open Codex sessions because a session loads its hooks when it starts, and send a prompt. The character appears in the side dock. To use the Stream Deck too, ask Codex to start it.

OpenAI documents plugin hooks for the Codex desktop app. In the Codex CLI, they are untested, and the clone install below works there. Sessions in the Codex desktop app also need the `codex` command in `/opt/homebrew/bin` or `/usr/local/bin` because Deckmate asks it which sessions are saved chats and shows only those.

</details>

<details>
<summary>For Codex CLI users or contributors: install from a clone</summary>

Run these commands in your terminal:

```bash
git clone https://github.com/strivn/deckmate && cd deckmate
uv sync --no-dev
.venv/bin/deckmate-install      # copies deckmate to ~/.local/share/deckmate
cd ~/.local/share/deckmate
.venv/bin/deckmate start dock   # builds the dock, then starts it at every login
.venv/bin/deckmate start deck   # the Stream Deck daemon, at every login; add --home for the launcher
.venv/bin/deckmate status       # stop dock or stop deck turns one off
```

For Codex, open `/hooks` in a session once, review Deckmate's hooks, and trust them. Restart any open Claude and Codex sessions because a session loads its hooks when it starts, then send a prompt.

Deckmate runs from the copy in `~/.local/share/deckmate`, so you can move or delete the clone. To update, pull in the clone, run `uv sync --no-dev`, and run `.venv/bin/deckmate-install` there.

To work on Deckmate itself, run `.venv/bin/deckmate-install --link`. It makes no copy and runs from the clone, so do not move the clone, and run `uv sync --no-dev` there after every `git pull`.

`deckmate-install` merges Deckmate's hooks into `~/.claude/settings.json`, and into `hooks.json` in Codex's folder (`$CODEX_HOME`, or else `~/.codex`) only when that folder already exists. It keeps your own hooks, backs up each file first, and registers the tracker with launchd. Like `/deckmate:setup`, it does not turn on the dock or the Stream Deck, and one that was running is updated and runs again afterwards.

</details>

## Everyday use

### Statuses

| Status | Meaning | Dock dot |
|---|---|---|
| working | the session is running tools or writing | blue |
| planning | the session is in plan mode | grey-beige |
| question | the session asked you something | red |
| permission | the session waits for a tool approval | red |
| plan-question, plan-permission | the same two, in plan mode | red |
| done, idle | the session finished its turn, has not started one, or was interrupted (not with the Claude Code plugin, see [Install](#install)) | grey |
| error | the turn stopped on a failure, such as a rate limit | amber |

### Side dock

- **Click** a character to open its chat in the desktop app, its tab in iTerm2 or Terminal, its window in VS Code or Cursor, or else the terminal app it runs in.
- **Hover** over a character to see the session's name, its status, and for how long it has had it. Below that, it shows what the session asks you or the first sentence of its turn recap.
- **Drag** a character along the shelf to reorder it within its group, or drop it outside the shelf to dismiss it. Choose "Show dismissed" in the menu bar menu to bring all dismissed sessions back.
- **Menu bar**: Choose a session in the menu bar menu to open it. Switch off "Show over full-screen apps" there to keep the dock off full-screen apps.

<details>
<summary>More about the side dock (moving, collapsing, grouping, and accessibility)</summary>

- **Window behaviour**: The dock (`dock/`, macOS 26 or later) is a Liquid Glass Swift app. It floats a narrow shelf over every app, including full-screen ones, without ever taking keyboard focus.
- **Clicking details**: To select a Terminal tab, macOS asks whether Deckmate may control Terminal. If you refuse, Terminal still comes to the front. A character shakes when the dock cannot do what you asked, for example when it has no app to open.
- **Recap and dismissing**: The Claude desktop app writes a recap at the end of each turn, and hover shows its first sentence once a turn has ended. Claude Code and Codex sessions stay apart when you reorder them. A dismissed session stays hidden until it asks you something or you send it a prompt.
- **Move, collapse, and scroll**: Use the grip at the top to move the dock to any place on any display. Click the chevron next to the grip to collapse the shelf to the session that needs you most, with a count of the rest. The count turns red and shows `!` while one of those waits for you. Scroll over the shelf when there are more characters than the screen is high. The dock keeps its place, its order, and whether it is collapsed after a restart.
- **Grouping and labels**: Sessions are grouped by repository. A worktree counts as its main repository, and a session started by another session sits under it. A session you have not named shows its project and a short id, such as "deckmate · 3f", or the id alone under the name of its repository. Name a Claude Code session with `/rename`.
- **Dimming and accessibility**: The shelf dims when the dock has had no connection to the tracker for 15 seconds, meaning what it shows may be old. VoiceOver reads each character's name and status and can open or dismiss its session. With Reduce Motion on in macOS, the characters hold still and long names are cut.

</details>

### Stream Deck Mini

<p align="center">
  <img src=".github/readme/stream-deck.jpg" alt="A Stream Deck Mini with three keys showing Kit sessions and their names" width="500">
</p>

Start the Stream Deck daemon with `/deckmate:start deck` in Claude Code, or `.venv/bin/deckmate start deck` in `~/.local/share/deckmate` (add `--home` for the app launcher). Quit Elgato's Stream Deck app first because both apps draw on the same keys.

While any session runs, the six keys show up to six sessions. Press a key to open the session, or double-press a key to dismiss it.

<details>
<summary>Key order, missing tracker, and empty state</summary>

A session that asks you something moves to the first key, so the newest request comes first, and it stays there after your answer. Keys move only when a session asks, starts, or ends. With all six keys taken, a new session replaces the one that has rested longest.

When the tracker has not answered for 15 seconds, the first key says "not connected". With no session running, the keys are blank unless you start the deck with `--home` to show an app launcher. See [Reference](#reference) to customize the launcher with `home.json`.

</details>

## How it works

![UML activity diagram with five swimlanes: you, Claude Code or Codex, Deckmate's hooks, the tracker, and the side dock or Stream Deck](.github/readme/architecture.svg)

*UML activity diagram. Rounded boxes are actions, square boxes are data, and the two circles marked A are the same point.*

1. **Hooks record each session's state.** When a session works, plans or waits for you, a hook in Claude Code or Codex writes that to a file under `~/Library/Application Support/strivn.deckmate/state/`. A session appears with its first hook.
2. **The tracker builds one board.** It watches those files and joins them with Claude Code's session registry and Codex's thread names. The board lists the live sessions with their names, statuses and repositories.
3. **The dock and the Stream Deck show the board.** Each holds a connection to the tracker's Unix socket and redraws when the board changes. They read no session files. When you dismiss a session, they tell the tracker over the same connection.

macOS (launchd) starts the tracker when the dock or the deck first connects. The tracker stops 20 seconds after the last one disconnects. Poses and colours for every status live in [`shared/style.json`](shared/style.json), which both the dock and the deck read.

## Privacy

Deckmate sends nothing about your sessions off your Mac. Two things use the network. Setup and the skill's scripts download Python packages. The optional `new-character` skill sends your reference images and prompt to OpenAI (`skills/new-character/scripts/generate.py`) through the Codex CLI and your ChatGPT sign-in by default, or straight to the OpenAI Image API when you add `--api`.

For Codex thread names, Deckmate starts `codex app-server`, which is Codex's own process. What that process does is up to Codex. Deckmate's state files, socket folder, and log folder are readable by your user only.

<details>
<summary>What Deckmate reads</summary>

| What | Where | Why |
|---|---|---|
| Claude Code's session registry | `~/.claude/sessions/<PID>.json` | to know which sessions are live |
| The last 256 KB of a session's transcript | `~/.claude/projects/` | to recover the name you gave it with `/rename` |
| The Claude desktop app's session records | `~/Library/Application Support/Claude/claude-code-sessions/` | to nest a session under the one that started it |
| The tail of a Codex session's rollout (up to its last 8 MB) | the `transcript_path` Codex hands the hook | to tell plan mode from normal work |
| A Codex session's name | `codex app-server`, started by the tracker, metadata only | to label the character |
| The `.git` and `commondir` files of a session's repository | the session's folder and the folders above it | to group sessions by repository |
| Which folders VS Code or Cursor has open, for a session in its terminal | `~/Library/Application Support/{Code,Cursor}/User/globalStorage/storage.json` | to open the session's window |
| Your own characters | `~/Library/Application Support/strivn.deckmate/characters/` | to draw them instead of Kit and Miso |
| Your own launcher for the deck, only with `--home` | `~/Library/Application Support/strivn.deckmate/home.json` | to choose the apps on the keys |

</details>

<details>
<summary>What Deckmate writes</summary>

| What | Where |
|---|---|
| Deckmate itself: its code, Python environment and the built dock | `~/.local/share/deckmate/` |
| One state file per Claude session: status, a pending command or question cut to 120 characters, and the terminal it runs in | `~/Library/Application Support/strivn.deckmate/state/sessions/` |
| The same for each subagent of a session | `~/Library/Application Support/strivn.deckmate/state/subagents/` |
| An empty flag per session you dismissed | `~/Library/Application Support/strivn.deckmate/state/dismissed/` |
| The one-line recap the Claude desktop app writes at the end of a turn | `~/Library/Application Support/strivn.deckmate/state/said/` |
| For Codex: state files of sessions and subagents, and the flags of dismissed sessions; a state file also holds the session's folder and process id | `~/Library/Application Support/strivn.deckmate/state/codex/` |
| An empty flag per Claude session you renamed with `/rename`, so the name is recovered later | `~/Library/Application Support/strivn.deckmate/state/renamed/` |
| The hook's own errors, one line each | `~/Library/Application Support/strivn.deckmate/state/hook-errors.log` |
| The tracker's socket | `~/Library/Application Support/strivn.deckmate/tracker.sock` |
| Logs: `deck.log`, `tracker.log`, `dock.log` | `~/Library/Logs/strivn.deckmate/` |
| Three LaunchAgents: deck, dock and tracker; the deck's is backed up first as `*.deckmate-bak-*` | `~/Library/LaunchAgents/com.strivn.deckmate*.plist` |
| Deckmate's hooks, merged into your own (only when you install from a clone; a plugin brings its own) | `~/.claude/settings.json`, and `hooks.json` in Codex's folder (`$CODEX_HOME`, or else `~/.codex`) only when that folder exists; each is backed up first as `*.deckmate-bak-*` |
| A character of your own, only when you use the `new-character` skill | `~/Library/Application Support/strivn.deckmate/characters/`, and the work folder you agree on with the skill |
| Where you left the dock, whether it is minimized, and your order of its sessions (by id) and repositories (by name) | `~/Library/Preferences/deckmate-dock.plist` |
| The Home page's launcher icons, only when you start the deck with `--home` | `assets/icons/` inside Deckmate's install folder |

</details>

## Your own characters

To use a character of your own, install the plugin and ask Claude Code or Codex to "make me a Deckmate character".

<details>
<summary>How custom characters are created and loaded</summary>

The plugin's `new-character` skill walks you through a short brief and a folder of reference images. It draws one still per pose through the Codex CLI on your ChatGPT subscription by default, or the OpenAI Image API with `OPENAI_API_KEY`, and animates every loop in code.

The skill bakes the frames into `~/Library/Application Support/strivn.deckmate/characters/` and makes your character stand for Claude Code or Codex. Restart the dock and the deck to see it. Deckmate looks in that folder before its own `assets/`. Where your character has no frames for a status, the dock shows Kit or Miso and the deck shows your character's name.

</details>

## Uninstall

Plugins have no uninstall hook, so removing the Claude Code or Codex plugin alone leaves Deckmate's background agents running.

- **Claude Code plugin**: Run `/deckmate:uninstall` first, then `/plugin uninstall deckmate@deckmate`.
- **Codex plugin**: Ask Codex to uninstall Deckmate, then run `codex plugin remove deckmate@deckmate`.
- **Clone install**: Run `~/.local/share/deckmate/scripts/plugin.sh uninstall`, or `.venv/bin/deckmate-uninstall` in the clone.

<details>
<summary>What uninstall removes and what stays behind</summary>

Uninstall is safe to run more than once. Sessions that are still open write nothing more to your disk, and Deckmate removes its three LaunchAgents, its hooks (leaving your own), the tracker's socket, `~/Library/Application Support/strivn.deckmate/state/`, `~/Library/Logs/strivn.deckmate/`, and the copy in `~/.local/share/deckmate`.

These stay in place, so delete them yourself to remove every trace:

- Your own characters in `~/Library/Application Support/strivn.deckmate/characters/` and `home.json` beside that folder.
- The timestamped `*.deckmate-bak-*` backups beside your settings files and in `~/Library/LaunchAgents/`.
- The dock's saved place and order in `~/Library/Preferences/deckmate-dock.plist`.

</details>

## Troubleshooting

- **The dock's menu says "No sessions running"**: Restart the session and send a prompt. In Codex, check in `/hooks` that you trust Deckmate's hooks.
- **Check what is running**: Run `/deckmate:status`, or `.venv/bin/deckmate status` in `~/.local/share/deckmate`. It shows what runs and names what is broken with its fix (no `jq`, no `hidapi`, no Stream Deck Mini, or a failed hook).
- **Read the logs**: Logs are in `~/Library/Logs/strivn.deckmate/` (`deck.log`, `dock.log`, and `tracker.log`).
- **Scripted runs**: A scripted Codex run (`codex exec`) shows as a session while it runs. A scripted Claude run (`claude -p`) does not.

## Contributing

Issues are welcome. Open one before you write a pull request.

<details>
<summary>Development setup, checks, and assets</summary>

Deckmate uses Python 3.12 with `uv` for the tracker, the Stream Deck daemon, and the installer, and Swift 6 for the dock. `uv sync` also installs the development tools. Run these checks before committing:

```bash
uv run ruff check . --fix && uv run ruff format . && uv run pyrefly check
uv run pytest
swift test -c release --package-path dock
```

The Python tests need no Stream Deck because `tests/conftest.py` provides a fake Mini with the real key format.

The Kit and Miso animations are committed under `assets/<Character>/frames/`. The rest of `assets/` is local working material and is not in the repository.

</details>

## Reference

<details>
<summary>Custom Stream Deck Home launcher (home.json)</summary>

To choose the apps on the launcher when you start the deck with `--home`, write `~/Library/Application Support/strivn.deckmate/home.json` and start the deck again:

```json
{
  "1": {"app": "Safari"},
  "2": {"media": "Music"},
  "3": {"app": "Visual Studio Code", "label": "VS Code"}
}
```

Keys 1 to 3 are the upper row, and a key you leave out stays blank. `app` opens the app, `media` is a Play/Pause key for that app, and `label` (with `app`) shows a text of your own instead of the app's icon or name.

Only you may be able to write the file and its folder, so run `chmod 600` on the file. If Deckmate cannot use the file, it shows its own launcher and `deck.log` says why. On the first press of Play/Pause, macOS asks whether Deckmate may control the app.

</details>

## License

The code is under the [MIT License](LICENSE). The MIT License does not cover the Kit and Miso characters: their artwork and designs are reserved ([assets/LICENSE](assets/LICENSE)). You may use them only as the default characters of Deckmate or of a modified version of it, unchanged.

Deckmate is not affiliated with Elgato, Anthropic or OpenAI.
