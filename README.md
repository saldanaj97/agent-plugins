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

1. `/agent-factory:setup` registers the project, checks the machine (`doctor`) and offers to import an older factory's lessons. Registering creates the project's `.agent-factory/` folder, hidden from git (see "Where data lives").
2. `/agent-factory:chief` loads the chief into the session. Tell it what you want done.

The factory is active only in projects you have registered with setup.

## Roles

Names carry the rank, and each rank has one color wherever Claude Code shows agents: leads are blue, workers green, the brain purple.

| Role | Kind | Does |
| --- | --- | --- |
| chief | skill, runs in your session | Turns your request into assignments and starts the leads |
| lead-eng | agent | Code work up to an open pull request; starts worker-implementer, worker-tester, worker-reviewer |
| worker-implementer, worker-tester, worker-reviewer | agents | Write the change, test it, review it, and report back to lead-eng |
| lead-product | agent | Ideas, specs and issues |
| lead-design | agent | Interface and interaction design |
| lead-marketing | agent | Marketing plans; starts worker-writer and worker-brand for drafts and brand checks |
| lead-ops | agent | Release checks and incidents |
| brain | agent | Turns captured signals into lessons |

Lessons written for the names before 0.2.0 (`eng-lead`, `implementer` and so on) still apply to the renamed roles.

## Telling the chief, leads and workers apart

- **The chief's session** is titled `chief · <project>` when you run `/agent-factory:chief`. The title shows in the terminal tab, in agent view and in the desktop app's sidebar. A title you set yourself with `/rename` is kept. Plugins can't set a session's color, so run `/color red` in it yourself if you want it to stand out in agent view.
- **The team panel** shows who is working under the chief, live: each lead, the workers it started, and the brain, in rank colors, with what each is doing and whether it is working, waiting on you or done. In the terminal and the desktop app it sits above the prompt; collapse it to its one summary line with the band's `[-]`. The desktop app and VS Code also open it as a side pane.
  - Turn it off for every session with the plugin's `team_panel` option (`/config`).
  - `/agent-factory:panel on`, `off` or `pane` changes it for the current session; with no argument it says whether it is on.
  - It needs Claude Code 2.1.287 or later, and doesn't draw under `claude -p`, `--bare`, `--safe-mode` or `disableAllHooks`.

Each worker ends with a receipt: what it completed, what it changed, how it verified it, and what remains. Domain skills from Anthropic's knowledge-work plugins (engineering, design, marketing, product management) are used when installed.

## How it learns

Hooks record signals as you work: your prompts, rules you state ("always...", "never...", "from now on..."), each role's final report, tool calls that were denied (by auto mode, or reported by the role that was denied), and the outcome of tracked pull requests. No hook reports a "No" at a permission prompt, so each role names the calls that were denied in its report. Saying the rule out loud ("always ask before pushing") is still the surest way to teach it. The brain agent reads these signals and writes lessons: one-line rules with a reason. When a role starts, the lessons that apply to it and to the current project are added to its context.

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

Only your own session can accept or forget a lesson on your word. A hook blocks factory roles from doing it, from editing lesson files, from force-pushing and from merging pull requests. Only lead-eng may push and open pull requests.

Each implementer works in its own git worktree under `.claude/worktrees/`. At the start of each assignment, lead-eng runs `agent-factory worktrees clean`, which removes earlier implementers' worktrees once their work is merged. It touches only worktrees Claude Code created for subagents, never ones you made with `claude --worktree` or `git worktree add`. It skips any worktree that is locked or holds uncommitted files, never forces a removal and leaves branches alone.

## Trackers and the review queue

Each project names a tracker when you register it. Leads read and write work there:

| Tracker | Ideas waiting for you | Specs ready to build |
| --- | --- | --- |
| `local` (default) | Items in the factory's review queue | Queue items of kind `draft` |
| `linear` | Issues labelled `idea` in the team and project you chose | The same issue, relabelled `spec-ready` |
| `github` | Open issues in this repository labelled `idea` | The same issue, relabelled `spec-ready` |

The flow is the same on each:

1. lead-product files ideas.
2. You accept one (add the `accepted` label, or in Linear move it out of Triage) or decline it (close it with your reason in a comment). On `local`, tell the chief.
3. lead-product writes the spec and marks it `spec-ready`.
4. lead-eng builds it, links the pull request, and on Linear moves the issue to In Review.

Your reasons for accepting or declining are recorded as signals, so the brain learns what you want built.

Linear needs the Linear tools in your session (for example its MCP server); `github` needs `gh`. Change a project's tracker with `agent-factory project set tracker.kind=<local|linear|github>`.

Whatever needs your attention outside the tracker goes to the review queue: drafts from marketing and design, release check results, incidents and notes. Ask the chief "what is waiting for me?", or use the command:

```sh
agent-factory queue list          # open items for this project
agent-factory queue show <id>
agent-factory queue done <id>     # you have dealt with it
```

## Where data lives

Each project's data lives in that project. Registering it creates `.agent-factory/` at the root of the repository's main checkout:

| Path | Holds |
| --- | --- |
| `.agent-factory/project.json` | The project's name, about line and tracker. The project counts as registered while this file exists |
| `.agent-factory/lessons/` | Lessons for this project |
| `.agent-factory/queue/` | The review queue |
| `.agent-factory/signals/` | What the hooks recorded here, including your prompts word for word |

- **It stays out of git.** Registering adds `/.agent-factory/` to `.git/info/exclude`, which applies to this clone only, and puts a `.gitignore` of `*` inside the folder. `git status` never shows it and no file of the repository changes. Don't commit the folder: `signals/` holds everything you typed. `git clean -x` or `-X` deletes it, so the guard blocks factory roles from running those.
- **Worktrees share it.** Every worktree of the repository, including the ones implementers work in and your own, reads and writes the main checkout's folder.
- **It goes with the clone.** Delete the clone and its lessons go too. One clone of a repository is registered at a time: in another clone, the factory records nothing, and `project init` there refuses until you run `agent-factory project remove` in the registered one. That clone then starts with no project lessons.

Everything else lives in one data folder outside your repositories:

| Path | Holds |
| --- | --- |
| `user/lessons/` | Your lessons for all projects |
| `projects.json` | Each registered project's key and where its repository is, so the brain and `agent-factory` reach every project from anywhere |
| `events/_user/` | Signals that belong to no project |
| `state/` | The brain's progress and what you've already seen |

The data folder is, in order:

1. `AGENT_FACTORY_DATA`, if set;
2. the plugin's `data_dir` option (`/config`), if set;
3. otherwise `~/.agent-factory`.

The `data_dir` option reaches only the plugin's hooks, so each session start records it in `~/.config/agent-factory/data_dir` for the `agent-factory` command in your terminal, and removes that file when the option is empty.

Neither location belongs to Claude Code, so uninstalling or reinstalling the plugin never deletes what the factory learned, and a `--plugin-dir` load and a marketplace install share it. The project folder isn't in `.claude/` because Claude Code treats `.claude/` as a protected path: writes there with its Edit and Write tools ask first in default and `acceptEdits` modes, and are denied in `dontAsk` mode.

Everything is plain files: Markdown lessons and JSON Lines signals. `agent-factory export --out <dir>` copies the data folder, with each registered project's folder under `projects/<key>/`.

The factory sends nothing anywhere itself. Roles use the same tools and services your session does, such as `gh` for pull requests.

## What gets recorded

In a registered project, and only there, the hooks save these signals to the project's `.agent-factory/signals/`:

- every prompt you type in the main session, word for word (text you paste is kept but never read as a rule you stated);
- the final report of each factory role;
- tool calls auto mode denied;
- merges, closes and your review comments on pull requests the factory opened, when `prs sync` runs.

Each signal is capped at 4,000 characters. Harness messages such as background task notices are skipped. Nothing leaves your machine. Sessions in folders you haven't registered record nothing.

To stop recording in a project, run `agent-factory project remove` in it. Its lessons, queue and signals stay in `.agent-factory/`, and `project init` brings them back; `project remove --purge` deletes the folder. Only your own session can remove a project; the guard blocks factory roles.

## The `agent-factory` command

The plugin puts `agent-factory` on the Bash tool's PATH, so roles and your session can run it. To run it in your own terminal, add the plugin's `bin` folder to your PATH, or call it by its full path; inside a session, `echo $AGENT_FACTORY_BIN` prints that folder. Run it inside a project's repository; `--help` on any command shows its options.

| Command | Does |
| --- | --- |
| `doctor` | Checks python, git, gh and the data folder |
| `paths` | Prints the data folder, this project's key and folder, and whether it is registered |
| `project init\|show\|list\|set\|remove` | Registers this project, shows it, lists all projects, changes a field, unregisters it (`--purge` also deletes its data) |
| `status` | One line of what is new since you last looked |
| `lesson list\|show` | This project's lessons and your lessons for all projects |
| `lesson add\|set\|accept\|forget\|promote` | Changes lessons. `accept`, `forget` and making a lesson active need your own session |
| `context --role <role>` | The lesson text a role receives when it starts |
| `queue list\|show\|add\|done` | The review queue |
| `prs track\|list\|sync` | Pull requests the factory opened, and their outcome |
| `events pending` | Signals the brain hasn't read yet |
| `worktrees clean` | Removes finished implementer worktrees |
| `export --out <dir>` | Copies the data folder and every registered project's folder |
| `import-legacy <dir>` | Imports lessons and projects from an older, file-based factory; `--dry-run` shows what it would do |

## Requirements

- Claude Code
- git
- python3, 3.9 or later (standard library only)
- gh, optional: needed to open pull requests and to track their outcome

## Limits

- Cloud sessions (Claude Code on the web, routines) don't load plugins, so the factory runs only on your machine.
- Roles run with your session's permissions and sandbox. The factory's guard hook adds a few blocks but grants nothing; approve or deny tool use as you normally would.
- The factory stops at a pull request or a draft. It never merges, publishes or deploys.

## Update and uninstall

```sh
claude plugin marketplace update agent-factory
claude plugin update agent-factory@agent-factory
```

Restart Claude Code after updating. Updates never touch the data folder or a project's folder.

`claude plugin uninstall agent-factory@agent-factory` removes the plugin and leaves all data. To erase what the factory learned, run `agent-factory project remove --purge` in each project (`agent-factory project list` shows them), then delete the data folder that `agent-factory paths` prints (`~/.agent-factory` unless you changed it).

## Troubleshooting

- **Roles don't get my lessons.** Run `agent-factory paths` in the repository: `registered` must be `True`. A fresh clone, or one whose `.agent-factory/` was deleted, isn't registered; run `/agent-factory:setup` there. Then run `agent-factory context --role lead-eng` to see the text that role receives. Lessons with status `proposed` or `retired` are not applied.
- **A rule I stated didn't become a lesson.** At session start, the factory starts the brain in the background when 15 or more signals are waiting or it hasn't run for a day. Run `/agent-factory:learn` to process them now, or use `/agent-factory:remember` to add the rule at once.
- **`agent-factory: command not found`.** Use `"$AGENT_FACTORY_BIN/agent-factory"`, or restart the session so the plugin's `bin` folder is on the PATH.
- **Pull request outcomes aren't recorded.** `prs sync` needs `gh` signed in (`gh auth status`).
- **Something else.** `agent-factory doctor` checks the machine; `/agent-factory:setup` shows the project as registered.

## License

MIT
