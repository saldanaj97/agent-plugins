---
name: setup
description: Register the current git repository with the agent factory, check the machine, and optionally import an older factory's lessons. Use when the user asks to set up the factory here, or when the chief finds this project unregistered.
argument-hint: "[project name]"
allowed-tools:
  - Bash(agent-factory *)
  - Bash(${CLAUDE_PLUGIN_ROOT}/bin/agent-factory *)
---

# Set up the factory for this project

## Checks

!`"${CLAUDE_PLUGIN_ROOT}/bin/agent-factory" doctor 2>&1 || true`

## This project

!`"${CLAUDE_PLUGIN_ROOT}/bin/agent-factory" project show 2>&1 || true`

`agent-factory` is on the Bash tool's PATH while the plugin is enabled. If a shell can't find it, use `"$AGENT_FACTORY_BIN/agent-factory"`.

## Steps

1. **Checks.** If a check above failed, tell the user which one and how to fix it, in one line each. Python 3.9 or later and git are required; without them stop here. Without `gh` the factory still works, but leads can't open pull requests and version control learning can't go past `local`; say so, and offer only `off` and `local` in step 4.
2. **Already registered.** If the project section shows a registered project, show its name, about line, tracker and version control learning (the `vcs` line) in four lines, and ask whether to change any of them. Change one with `agent-factory project set <field>=<value>`; the version control fields are `vcs.level` and `vcs.third_party`, with the choices step 4 gives. Then skip to step 5.
3. **Not a git repository.** If the project section says this folder is not in a git repository, tell the user the factory works per git repository and stop.
4. **Register it.** Ask the user, in one message, with the AskUserQuestion tool when it is available:
   - the project's name (default: $ARGUMENTS, or the repository's folder name);
   - what it is, in one line;
   - where ideas and issues are tracked: `local` (the factory's own queue, the default), `linear` (then the Linear team and, optionally, the Linear project), or `github` (issues in this repository);
   - whether the factory may learn from this project's version control history, and how much (`--vcs-level`). Offer: `off` (the default; your history is not read, only whether you merged or closed the factory's own pull requests), `local` (git history in this clone: commits you add on top of the factory's work, and reverts or quick fixes after it merged), `factory-prs` (also your reviews, comments and failed checks on pull requests the factory opened; needs `gh`), `all` (also your reviews of other pull requests and issues closed as not planned or traced to factory work). Then, only for `factory-prs` or `all`: whether comments from other people and bots count too (`--vcs-third-party yes|no`, default no). Say that they are only ever evidence, never a lesson on their own.

   Then run `agent-factory project init --name "<name>" --about "<about>" --tracker <kind> --vcs-level <level>`, adding `--linear-team "<team>"` and `--linear-project "<project>"` for Linear and `--vcs-third-party yes` when they said yes. Show the result of `agent-factory project show`.
5. **An older factory.** Ask once whether the user has an older agent-factory folder (one with `brain/` and `decisions/` folders) whose preferences they want to keep. If they give a path:
   1. Run `agent-factory import-legacy <path> --dry-run` and show what it would import, in a few lines.
   2. On their yes, run it without `--dry-run`.
   3. Tell them how many lessons came in, and that `/agent-factory:brain` lists them.
6. **Done.** Tell the user in two lines that the factory is active for this project, and that they give it work with `/agent-factory:chief <goal>`. If the chief started this setup, go back to its goal.

## Boundaries

- Register only the current repository, and only on the user's go-ahead in step 4.
- Don't edit files in the repository, and don't commit anything.
