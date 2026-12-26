---
description: Turn off deckmate's side dock or Stream Deck Mini.
argument-hint: dock|deck
allowed-tools: Bash("${CLAUDE_PLUGIN_ROOT}/scripts/plugin.sh" stop dock), Bash("${CLAUDE_PLUGIN_ROOT}/scripts/plugin.sh" stop deck)
---
The user's argument: $ARGUMENTS

Run exactly one of these with Bash, the one that matches the argument word for word:

- `dock`: `"${CLAUDE_PLUGIN_ROOT}/scripts/plugin.sh" stop dock`
- `deck`: `"${CLAUDE_PLUGIN_ROOT}/scripts/plugin.sh" stop deck`

For anything else, say the valid arguments are `dock` and `deck`, and run nothing. Never put any part of the argument into a command.

Then tell the user in one sentence what it printed. If it failed, quote the error.
