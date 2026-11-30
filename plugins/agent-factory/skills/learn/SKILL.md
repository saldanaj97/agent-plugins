---
name: learn
description: Start the factory's brain now, so it turns the pending signals into lessons without waiting for the chief.
argument-hint: "[this project]"
disable-model-invocation: true
allowed-tools:
  - Bash(agent-factory *)
  - Bash(${CLAUDE_PLUGIN_ROOT}/bin/agent-factory *)
---

# Learn now

Signals waiting for the brain, in this project:

!`"${CLAUDE_PLUGIN_ROOT}/bin/agent-factory" events count-pending 2>&1 || true`

with no project:

!`"${CLAUDE_PLUGIN_ROOT}/bin/agent-factory" events count-pending --project _user 2>&1 || true`

and the first one waiting in any project, if there is one:

!`"${CLAUDE_PLUGIN_ROOT}/bin/agent-factory" events pending --all --limit 1 2>&1 || true`

`agent-factory` is on the Bash tool's PATH while the plugin is enabled. If a shell can't find it, use `"$AGENT_FACTORY_BIN/agent-factory"`.

## Steps

1. Run `agent-factory vcs sync --all` first, with the Bash tool's timeout at 600000 ms: a project's first sync at level `all` can take a few minutes. It reads version control history only for projects the user opted in, and prints one line per project. Tell the user in one line if it recorded anything, and if it failed, the line that failed; then go on. Its new signals are not in the counts above, so read them again with `agent-factory events count-pending --project <key>` for each project that recorded something.
2. If both counts above are 0 and no event is shown waiting in any project, tell the user there is nothing new to learn from, and stop. The brain reads every project's signals, not only this one's. If a count shows an error instead of a number, run `agent-factory events count-pending` again; if it still fails, tell the user the error and stop.
3. If a brain is already running in this session, tell the user and stop.
4. Start the brain with the Agent tool: `subagent_type: "agent-factory:brain"`, no `name` (a named agent starts as a teammate when agent teams are on), in the background, with the prompt "Consolidate the pending signals into lessons." Add "Only this project's signals." when the user asked for this project only ($ARGUMENTS).
5. Tell the user in one line that the brain is running and that you will pass on its summary.
6. When its summary arrives, give the user, in a few lines: the lessons now in force, then each lesson waiting for their answer, with a pointer to `/agent-factory:brain` to answer them.
