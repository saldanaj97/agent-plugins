# repo-knowledge-builder

A Claude Code plugin that quizzes you on a pull request's changes before it merges, so you understand the code your agents wrote.

When an agent runs `gh pr merge` (or another gated command) in a repo where the gate is on, the plugin blocks it until you pass a short quiz on that PR's diff. The agent asks the questions. The plugin grades the round from your captured answers, records it, and lets that exact commit through.

## Install

```sh
claude plugin marketplace add saldanaj97/agent-plugins
claude plugin install repo-knowledge-builder@agent-plugins
```

To try it for one session without installing it:

```sh
claude --plugin-dir ./plugins/repo-knowledge-builder  # from the agent-plugins checkout
```

You need `python3` (3.9 or later), `git` and `gh`.

## Turn it on in a repo

Ask Claude to run the `repo-knowledge-builder:setup` skill, or run `rkb init` in the repo. Either one writes `.claude/repo-knowledge-builder.json`. Commit that file through a normal PR.

The gate does nothing in a repo without that file, unless you turn on the `default_enabled` plugin option. `/repo-knowledge-builder:status --all` lists every repo where the gate is on.

```json
{
  "enabled": true,
  "triggers": ["gh-pr-merge", "gh-stack-merge"],
  "protected_branches": ["main", "master"],
  "quiz": {"answer_mode": "choices", "questions": 5, "pass_mark": 4, "require_answer_log": true},
  "skip": {"classes": ["docs", "agents", "tests", "ci"], "globs": [], "never": [], "trivial_max_lines": 0}
}
```

Every key is optional. The values above are the defaults.

| Setting | What it does |
|---|---|
| `triggers` | Which commands are gated: `gh-pr-merge`, `gh-pr-create`, `gh-stack-merge` (every open PR in the stack, up to the one named), and `git-push-protected` (pushes to `protected_branches` through a git pre-push hook; run `rkb install-git-hook`). |
| `quiz.answer_mode` | `choices` gives 3 options plus "I don't know", and the plugin grades it. `free_text` means you type your answers and the model grades them. |
| `quiz.questions`, `quiz.pass_mark` | How many questions a round has, and how many you need right. |
| `skip.classes` | PRs whose changed files all fall in these classes need no quiz. The classes are `docs`, `agents`, `tests` and `ci`, and the built-in globs are in `lib/rkb/config.py`. |
| `skip.globs` | Extra paths that can be skipped. |
| `skip.never` | Paths that always need a quiz, such as product content kept in Markdown. |
| `skip.trivial_max_lines` | Skip PRs with at most this many changed lines. 0 turns it off. |

Once the config file is on the base branch (origin's default branch), the gate reads it from there. So an agent can't loosen the gate in a working tree. A change takes effect only after it merges, and a PR that changes the config always needs a quiz.

### Plugin options (per user, set in `/plugin`)

- `default_enabled`: gates repos that have no config file, using the default settings.
- `records_dir`: where records are kept. The default is `~/.local/share/repo-knowledge-builder/records`.
- `notion_data_source`: an override for the Notion data source in the settings file below.

### Notion filing (optional, per user)

Notion settings live in a personal file, `~/.config/repo-knowledge-builder/notion.json`. It stays out of your repos, and agents may read and edit it:

```json
{
  "enabled": true,
  "data_source": "collection://<quiz records database>",
  "projects_data_source": "collection://<projects database>",
  "projects_match_property": "Repo",
  "projects": {"owner/repo": "https://www.notion.so/<project hub page>"}
}
```

- `rkb notion enable --data-source … --projects-data-source …` turns filing on.
- `rkb notion` shows the settings and the current repo's project hub.
- When a repo has no hub on file, the quiz skill looks it up. It queries the projects database for the row whose `Repo` property is the repo's GitHub URL, then saves the hub with `rkb notion set-project <url>`, so later rounds skip the lookup.

## Day to day

- **Blocked merge.** The agent runs the `repo-knowledge-builder:quiz` skill. It asks questions on the riskiest parts of the diff first, grades them and records the round. Retakes always get fresh questions.
- **Bypass.** Type `/repo-knowledge-builder:bypass`. With no arguments it bypasses whatever the gate blocked most recently. You can also pass a PR number, a sha or a branch, and a repo path. Every bypass is recorded. Agents can't run it: the skill is user-only, and the hook blocks `rkb bypass`.
- **Records.** Each PR gets one Markdown file, named `pr-<n>.md`, or `branch-<name>.md` before the PR exists. New rounds are added to it, and a "Study next" list collects your misses.
- **Stats.** `/repo-knowledge-builder:stats` shows the round pass rate, answer accuracy, bypass rate and the topics you miss most.

## How it works

- **Passes.** A pass or bypass is stored per commit, keyed by full sha, in `<git common dir>/rkb-quiz/passes/`. Every worktree of a repo shares that folder, so a pass written in one checkout counts in all of them.
- **Grading.** A `PostToolUse` hook on `AskUserQuestion` captures your answers to questions with a `Quiz N` header. `rkb record` grades from those captured answers, not from what the agent reports. A round whose answers weren't captured is refused.
- **The `PreToolUse` hook.** It parses Bash commands shell-style, following `cd`, `sh -c`, `eval`, heredocs into a shell, `env` and `timeout` prefixes, and `--repo`, `GH_REPO` and PR URLs. Anything it can't resolve in a gated repo is blocked: a `cd $VAR`, `$(command -v gh)`, `python -c "…gh pr merge…"`, or a `gh pr view` that fails. Errors fail closed.

## Limits

This is a best-effort gate. Read these before relying on it.

- **A determined agent can still get past it.** The hook only sees Claude's own tool calls, and agents run shell as you. The plugin blocks the routes it knows about: `rkb bypass`, writes to the pass store and data folder, Claude settings edits that would turn the plugin off, and edits to the base-branch config. A determined agent can still write a file some other way.
- **Free-text grading is the model's judgment.** The plugin can only check that you were asked the question and what you answered.
- **A hard guarantee needs a server-side check**, such as a GitHub required status. That isn't built yet.
- **Not caught:** `gh api` merges, gh aliases, shell functions and aliases, and scripts in files. Merging in the GitHub web UI isn't gated either.
- **Codex, Cursor and other agents** are gated only through the git pre-push hook, and only for pushes to protected branches.
- **`gh stack merge`** needs `gh stack view --json` to list the stack's PRs. If it can't, the gate blocks and asks you to merge PRs one at a time.

## Develop

```sh
cd plugins/repo-knowledge-builder
python3 -m unittest discover -s tests -p 'test_*.py'
claude plugin validate .
```
