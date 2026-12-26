---
description: Show whether deckmate's tracker, dock and deck are running, and what is broken.
allowed-tools: Bash("${CLAUDE_PLUGIN_ROOT}/scripts/plugin.sh" report status)
---
!`"${CLAUDE_PLUGIN_ROOT}/scripts/plugin.sh" report status`

Above is deckmate's status. Show it to the user as it is, without commentary. In this chat its "start dock" is `/deckmate:start dock`, and the same for the other commands. If it says that this failed, tell the user the fix it names.
