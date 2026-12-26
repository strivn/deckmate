---
name: manage
description: Set up, start, stop, check or remove deckmate, the live board of coding-agent sessions, on this Mac. Use when the user asks to set up, start, stop, check the status of, or uninstall deckmate.
---

# Manage deckmate

Everything runs through one script, called `plugin.sh` in the table:

`"${CLAUDE_SKILL_DIR}/../../scripts/plugin.sh"`

Run it with Bash by that full path and show the user its output. If the line above still shows a variable, as in Codex, put the full path of the folder that holds this file in its place. Never run a `scripts/plugin.sh` from the folder the user works in: that one is not deckmate's.

| The user wants | Run |
| --- | --- |
| Setup, after installing or updating the plugin | `plugin.sh setup codex` in Codex, `plugin.sh setup claude` in Claude Code |
| The side dock on or off | `plugin.sh start dock` or `plugin.sh stop dock` |
| The Stream Deck Mini on or off | `plugin.sh start deck` or `plugin.sh stop deck` |
| The deck with its Home launcher on an idle deck | `plugin.sh start deck --home` (plain `start deck` turns the launcher off again) |
| What is running | `plugin.sh status` |
| deckmate removed | `plugin.sh uninstall`, before removing the plugin itself |

Setup needs macOS 26 or later, uv, jq and the Xcode command line tools; when one is missing the script names it and the command that installs it. Pass that on.

The first `start dock` builds the dock, which can take 3 minutes: give it a time limit of 10 minutes. So can `setup` while the dock runs.

In Codex, the plugin's hooks run only once the user trusts them: after setup, tell the user to open `/hooks`, review the deckmate hooks and trust them.

Starting the dock or the deck shows it on the user's screen or device, so run `start` only when the user asked for it. The same holds for `setup` and `uninstall`, which change the user's settings.
