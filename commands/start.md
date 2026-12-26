---
description: Turn on deckmate's side dock or Stream Deck Mini.
argument-hint: dock|deck [--home]
allowed-tools: Bash("${CLAUDE_PLUGIN_ROOT}/scripts/plugin.sh" start dock), Bash("${CLAUDE_PLUGIN_ROOT}/scripts/plugin.sh" start deck), Bash("${CLAUDE_PLUGIN_ROOT}/scripts/plugin.sh" start deck --home)
---
The user's argument: $ARGUMENTS

Run exactly one of these with Bash, the one that matches the argument word for word:

- `dock`: `"${CLAUDE_PLUGIN_ROOT}/scripts/plugin.sh" start dock`
- `deck`: `"${CLAUDE_PLUGIN_ROOT}/scripts/plugin.sh" start deck`
- `deck --home`: `"${CLAUDE_PLUGIN_ROOT}/scripts/plugin.sh" start deck --home`

The first `dock` build can take 3 minutes, so give that command a timeout of 10 minutes (600000 ms).

For anything else, say the valid arguments are `dock`, `deck` and `deck --home`, and run nothing. Never put any part of the argument into a command.

Then tell the user in one or two sentences whether the front-end started. If it failed, quote the error.
