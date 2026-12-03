---
name: remember
description: Save a rule the user states as a factory lesson, in force at once for the factory's roles.
argument-hint: "<rule>"
disable-model-invocation: true
allowed-tools:
  - Bash(agent-factory *)
  - Bash(${CLAUDE_PLUGIN_ROOT}/bin/agent-factory *)
---

# Remember a rule

The user's rule: $ARGUMENTS

If no rule is given above, ask the user for it in one line and stop until they answer.

## This project

!`"${CLAUDE_PLUGIN_ROOT}/bin/agent-factory" project show 2>&1 || true`

`agent-factory` is on the Bash tool's PATH while the plugin is enabled. If a shell can't find it, use `"$AGENT_FACTORY_BIN/agent-factory"`.

## Steps

1. **Word it.** Write the rule as one imperative line. Keep the user's meaning; don't widen it. Keep their exact words for the reason.
2. **Scope.** Decide it from their words:
   - `project`: it is about this project's code, product or tools.
   - `user`: it holds in every project, or it is about how the factory works with the user. Also `user` when no project is registered here.
   - Ask only when it could be either, in one line: `For this project only, or every project?`
3. **Roles.** The narrowest set the rule is about: `chief`; the leads `lead-eng`, `lead-product`, `lead-design`, `lead-marketing`, `lead-ops`, `lead-research`; the workers `worker-implementer`, `worker-tester`, `worker-reviewer`, `worker-verifier`, `worker-writer`, `worker-brand`, `worker-risk`. A rule about code goes to `lead-eng,implementer,tester,reviewer`. Use `all` when it is about how the factory works with the user, or when you can't tell.
4. **Look for an existing lesson.** Run `agent-factory lesson list --json`. If one already says the same thing, or says the opposite, show it and ask whether to replace its wording with the new rule. On yes: `agent-factory lesson set <id> --rule "<rule>" --why "<why>" --status active --by-user`. Then go to step 7.
5. **Add it.** `agent-factory lesson add --rule "<rule>" --why "The user said: \"<their words>\"" --scope <user|project> --roles <roles> --source stated`, adding `--loosens <limit>` only when the rule loosens a hard limit: `push`, `merge`, `deploy`, `skip-review`, `skip-checks`, `permissions`, `delete` or `external` (`agent-factory lesson add --help` says what each covers). A rule that only changes how work inside a reviewed change is done is not one. It prints the lesson's id.
6. **A hard-limit rule.** The CLI keeps it proposed. Tell the user in one line what limit it loosens and ask whether to put it in force now. On their yes: `agent-factory lesson accept <id>`. On anything else, leave it proposed; `/agent-factory:brain` shows it later.
7. **Confirm.** Tell the user in one line: `In force for <this project | every project> (<roles>): <rule>`, or `Waiting for your yes: <rule>` for a hard-limit rule left proposed. Follow the rule yourself for the rest of this session.

## Boundaries

- `--by-user` and `lesson accept` act on the user's own words in this conversation. Use them only for the rule they gave here.
- One rule per call. If the user gave two, add each one separately.
