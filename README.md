# agent-factory

A software factory for Claude Code. You talk to a chief in a normal session; the chief hands work to leads, and leads hand parts of it to workers. Work stops at an open pull request or a finished draft: you merge, publish and deploy. Along the way the factory learns your preferences and applies them the next time.

It runs wherever Claude Code loads plugins: the terminal, the desktop app and VS Code.

## Install

```sh
claude plugin marketplace add saldanaj97/agent-factory-plugin
claude plugin install agent-factory@agent-factory
```

## First run

In a git repository you want the factory to work on:

1. `/agent-factory:setup` registers the project, checks the machine (`doctor`) and offers to import an older factory's lessons.
2. `/agent-factory:chief` loads the chief into the session. Tell it what you want done.

The factory is active only in projects you have registered with setup.

## Roles

| Role | Kind | Does |
| --- | --- | --- |
| chief | skill, runs in your session | Turns your request into assignments and starts the leads |
| eng-lead | agent | Code work up to an open pull request; starts implementer, tester, reviewer |
| implementer, tester, reviewer | agents | Write the change, test it, review it, and report back to eng-lead |
| product-lead | agent | Ideas, specs and issues |
| design-lead | agent | Interface and interaction design |
| marketing-lead | agent | Marketing plans; starts mkt-writer and mkt-brand for drafts and brand checks |
| ops-lead | agent | Release checks and incidents |
| brain | agent | Turns captured signals into lessons |

Each worker ends with a receipt: what it completed, what it changed, how it verified it, and what remains. Domain skills from Anthropic's knowledge-work plugins (engineering, design, marketing, product management) are used when installed.

## How it learns

Hooks record signals as you work: your prompts, rules you state ("always...", "never...", "from now on..."), each role's final report, tool calls auto mode denied, and the outcome of tracked pull requests. The brain agent reads them and writes lessons: one-line rules with a reason. When a role starts, the lessons that apply to it and to the current project are added to its context.

Lessons have a trust level:

- **active**: applied as a rule. A rule you state yourself is active at once.
- **trial**: inferred by the brain; applied and marked "on trial". It becomes active after three confirmations with no contradiction. A contradiction retires it, and a trial lesson unused for 60 days is retired.
- **proposed**: waits for you. Any lesson that loosens a limit (skipping review or tests, pushing or merging without asking, broader permissions) starts here, and only you can accept it. A contradicted active lesson also comes back here.
- **retired**: no longer applied.

The same lesson learned in two or more projects is promoted to a lesson for all your projects.

| Command | Does |
| --- | --- |
| `/agent-factory:remember <rule>` | Adds a rule you state, active at once |
| `/agent-factory:brain` | Lists lessons; accept, edit or forget them |
| `/agent-factory:learn` | Runs the brain now on pending signals |

Only your own session can accept or forget a lesson on your word. A hook blocks factory roles from doing it, from editing lesson files, from force-pushing and from merging pull requests. Only eng-lead may push and open pull requests.

Each implementer works in its own git worktree under `.claude/worktrees/`. At the start of each assignment, eng-lead runs `agent-factory worktrees clean`, which removes earlier implementers' worktrees once their work is merged. It touches only worktrees Claude Code created for subagents, never ones you made with `claude --worktree` or `git worktree add`. It skips any worktree that is locked or holds uncommitted files, never forces a removal and leaves branches alone.

## Where data lives

Nothing is written into your repositories. Lessons, signals, project entries and the review queue live in one data folder:

1. `AGENT_FACTORY_DATA`, if set;
2. the plugin's `data_dir` option (`/config`), if set;
3. otherwise `~/.agent-factory`.

The `data_dir` option reaches only the plugin's hooks, so each session start records it in `~/.config/agent-factory/data_dir` for the `agent-factory` command in your terminal, and removes that file when the option is empty.

The folder belongs to the factory, not to Claude Code, so uninstalling or reinstalling the plugin never deletes what it learned, and a `--plugin-dir` load and a marketplace install share it. To remove everything, delete the folder yourself.

Everything is plain files: Markdown lessons and JSON Lines signals. `agent-factory export --out <dir>` copies the whole folder.

The factory sends nothing anywhere itself. Roles use the same tools and services your session does, such as `gh` for pull requests.

## Requirements

- Claude Code
- git
- python3, 3.9 or later (standard library only)
- gh, optional: needed to open pull requests and to track their outcome

## Limits

- Cloud sessions (Claude Code on the web, routines) don't load plugins, so the factory runs only on your machine.
- Roles run with your session's permissions and sandbox. The factory's guard hook adds a few blocks but grants nothing; approve or deny tool use as you normally would.
- The factory stops at a pull request or a draft. It never merges, publishes or deploys.

## License

MIT
