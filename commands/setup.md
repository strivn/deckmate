---
description: Install deckmate's tracker and LaunchAgents on this Mac. Run it after installing or updating the plugin.
allowed-tools: Bash("${CLAUDE_PLUGIN_ROOT}/scripts/plugin.sh" setup claude)
disable-model-invocation: true
---
Run this with Bash, with a timeout of 10 minutes (600000 ms), because it builds the dock again while the dock runs:

`"${CLAUDE_PLUGIN_ROOT}/scripts/plugin.sh" setup claude`

Then tell the user in two or three sentences whether it worked. If it failed, quote the error and the fix it names. If it worked, say that `/deckmate:start dock` turns on the side dock and `/deckmate:start deck` the Stream Deck Mini. When the output names commands for Codex, pass them on.
