---
description: Remove deckmate's LaunchAgents, its settings.json and hooks.json blocks, and its stable install from this Mac. Run it before /plugin uninstall.
allowed-tools: Bash("${CLAUDE_PLUGIN_ROOT}/scripts/plugin.sh" report uninstall)
disable-model-invocation: true
---
!`"${CLAUDE_PLUGIN_ROOT}/scripts/plugin.sh" report uninstall`

Above is the output of deckmate's uninstall. Tell the user in one or two sentences what was removed. If it failed, quote the error instead. Otherwise add that `/plugin uninstall deckmate@deckmate` removes the plugin itself.
