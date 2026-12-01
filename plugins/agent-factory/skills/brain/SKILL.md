---
name: brain
description: Review the lessons the factory has learned about the user's preferences, proposed ones first, and accept, edit or forget them.
argument-hint: "[accept|edit|forget <id> ...]"
disable-model-invocation: true
allowed-tools:
  - Bash(agent-factory *)
  - Bash(${CLAUDE_PLUGIN_ROOT}/bin/agent-factory *)
---

# Review the factory's lessons

## Waiting for the user (proposed)

!`"${CLAUDE_PLUGIN_ROOT}/bin/agent-factory" lesson list --status proposed 2>&1 || true`

## On trial

!`"${CLAUDE_PLUGIN_ROOT}/bin/agent-factory" lesson list --status trial 2>&1 || true`

## Active

!`"${CLAUDE_PLUGIN_ROOT}/bin/agent-factory" lesson list --status active 2>&1 || true`

`agent-factory` is on the Bash tool's PATH while the plugin is enabled. If a shell can't find it, use `"$AGENT_FACTORY_BIN/agent-factory"`.

The lists above cover this project and every-project (user) lessons. When the user asks about all projects, run `agent-factory lesson list --all-projects`, and `--status retired` for retired ones.

## Show them

Number the lessons across all three groups and show them in this order, one line each: number, the rule, the scope (this project or every project), and its roles when they are not `all`.

1. **Waiting for your answer.** Proposed lessons. Under each, say in a few words why it waits: the hard limit it loosens (its `loosens` field, or "a limit" for an older safety lesson), or a later signal of the user's went against it. Run `agent-factory lesson show <id>` for its reason and evidence when that isn't clear from the list.
2. **On trial.** Lessons the brain inferred. Give each one's confirmations, out of the 3 that make it active.
3. **Active.** Group them by scope. When there are more than 15, show the count and the 15 most recently updated, and offer the rest.

If all three groups are empty, say "No lessons yet." and stop.

Then ask: "Answer by number: accept, edit, forget, or leave."

## Act on the user's answer

Arguments, if any: $ARGUMENTS. Treat them as the user's answer.

Act only on what the user said, item by item. "Accept all" counts for every proposed lesson shown. Leave anything they don't mention as it is.

| The user says | Run |
| --- | --- |
| accept <n> (a proposed or trial lesson) | `agent-factory lesson accept <id>` |
| edit <n>: new wording | `agent-factory lesson set <id> --rule "<their wording>" --by-user`. Also `--why` when they give a reason. |
| edit <n>: other roles | `agent-factory lesson set <id> --roles <roles> --by-user` |
| <n> holds in every project | `agent-factory lesson promote <id>` |
| <n> only for this project (a user-scope lesson) | Tell them that can't be moved: offer to forget it and add the rule for this project with `/agent-factory:remember`. |
| forget <n> | `agent-factory lesson forget <id>` |
| why <n> | `agent-factory lesson show <id>`, then its rule, reason and evidence in a few lines |

For an edit, show the new wording back before running it when you had to rephrase what they said. After the answers, show each changed lesson in one line with its new status.

When you are done, run `agent-factory status --mark-seen`.

## Boundaries

- `--by-user`, `lesson accept` and `lesson forget` act on the user's own words in this conversation. Never run them on your own judgment, or for a lesson the user didn't name.
- Never edit a lesson file directly; use the CLI.
