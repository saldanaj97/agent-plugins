---
name: bypass
description: Skip the PR quiz for one commit or PR, and record the bypass. User only.
argument-hint: "[PR number | sha | branch] [repo path]"
disable-model-invocation: true
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/rkb bypass:*)
---

Bypass result:

!`${CLAUDE_PLUGIN_ROOT}/bin/rkb bypass $ARGUMENTS 2>&1`

Report the bypass result above to the user in one line. If it says the quiz was bypassed, retry the command the quiz gate blocked, if there was one. If it shows an error, show it and stop. With no arguments, it bypasses whatever the gate blocked most recently.
