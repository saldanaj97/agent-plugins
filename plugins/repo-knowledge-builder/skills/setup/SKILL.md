---
name: setup
description: Turn the PR quiz gate on for a repo, or change its settings — answer mode, question count, pass mark, triggers, skip rules, and the git pre-push hook.
---

# Set up the PR quiz gate in a repo

1. Run `rkb status` in the repo. If the gate is already on, show the settings and ask what to change.
2. Ask the user, with one AskUserQuestion call:
   - Answer mode: `choices` (multiple choice, no typing) or `free_text` (graded by you).
   - Questions per round and pass mark (default 5 and 4).
   - Triggers: `gh-pr-merge` and `gh-stack-merge` (default), `gh-pr-create`, `git-push-protected`.
3. Run `rkb init --answer-mode <m> --questions <n> --pass-mark <p> --triggers <t...>`. It writes `.claude/repo-knowledge-builder.json`.
4. Add other settings by editing that file if the user wants them:
   - `skip.classes`: drawn from `docs`, `agents`, `tests` and `ci`.
   - `skip.globs`: extra skippable paths.
   - `skip.never`: paths that always need a quiz, such as product content kept in Markdown.
   - `skip.trivial_max_lines`: skip PRs this small. 0 turns it off.
   - `protected_branches`: the branches `git-push-protected` guards.
5. If `git-push-protected` is on, run `rkb install-git-hook`. That gates pushes from any tool, Codex and Cursor included. If the repo uses `core.hooksPath` (husky), add the line it prints to the existing pre-push hook.
6. Tell the user to commit the config through a normal PR. Until it is on the base branch, the gate reads it from the working tree. After that, changes take effect only once merged, so an agent can't loosen the gate in a branch.

Settings for the user rather than the repo are plugin options, set in `/plugin`:
- `default_enabled`: turns the gate on in repos with no config file.
- `records_dir`: where records are kept.

Notion filing is set in a personal file, `~/.config/repo-knowledge-builder/notion.json`:
- To turn it on, run `rkb notion enable --data-source <quiz records collection://…> --projects-data-source <projects collection://…>`.
- `rkb notion` shows the settings and this repo's project hub.
- `rkb notion set-project <hub url>` saves this repo's hub. The quiz skill fills it in automatically the first time it files a round.
