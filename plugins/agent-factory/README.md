# agent-factory

A software factory for Claude Code. You talk to a chief in a normal session; the chief hands work to leads, and leads hand parts of it to workers. Work stops at an open pull request or a finished draft: you merge, publish and deploy. Along the way the factory learns your preferences and applies them the next time.

It runs wherever Claude Code loads plugins: the terminal, the desktop app and VS Code.

## Install

```sh
claude plugin marketplace add saldanaj97/agent-plugins
claude plugin install agent-factory@agent-plugins
```

## First run

In a git repository you want the factory to work on:

1. `/agent-factory:setup` registers the project, checks the machine (`doctor`) and offers to import an older factory's lessons.
2. `/agent-factory:chief` loads the chief into the session. Tell it what you want done.

The factory is active only in projects you have registered with setup.

## Roles

Names carry the rank, and each rank has one color wherever Claude Code shows agents: leads are blue, workers green, the brain purple.

| Role | Kind | Does |
| --- | --- | --- |
| chief | skill, runs in your session | Turns your request into assignments and starts the leads |
| lead-eng | agent | Code work up to an open pull request; sizes each task and starts worker-implementer plus only the checkers its size needs (see [Team size](#team-size)) |
| worker-implementer, worker-verifier, worker-tester, worker-reviewer | agents | Write the change; check it (the verifier tests and reviews in one pass, the tester and reviewer split the job on large changes); report back to lead-eng |
| lead-product | agent | Ideas, specs and issues |
| lead-design | agent | Interface and interaction design |
| lead-marketing | agent | Marketing plans; starts worker-writer and worker-brand for drafts and brand checks |
| lead-ops | agent | Release checks and incidents |
| brain | agent | Turns captured signals into lessons |

Lessons written for the names before 0.2.0 (`eng-lead`, `implementer` and so on) still apply to the renamed roles.

## Team size

Each agent costs time, tokens and a notice in the chief's session, so lead-eng starts the fewest a task needs. It sizes every code task before the implementer starts:

| Size | When | Who checks the implementer's work |
| --- | --- | --- |
| small | At most 3 text files (images and other binary assets don't count) and about 100 changed lines, no new behaviour across modules, nothing touching auth, permissions, billing, user data, migrations or a schema | lead-eng itself: it runs the project's checks in the worktree and reads the diff |
| standard | Anything between | One `worker-verifier`: tests the acceptance criteria and reviews the diff in one pass |
| large | Several pull requests or stacked branches, or more than about 400 lines or 10 files | A `worker-tester` and a `worker-reviewer` on each branch |

- Tell the chief a task is simple, small or a one-off and it passes `size: small` on. lead-eng may raise a size, never lower it, and its report says the size, why, and which workers ran.
- A diff that comes out bigger than its size is checked at the bigger size.
- One correction round, as before, with the same workers.

## Telling the chief, leads and workers apart

- **The chief's session** is titled `chief · <project>` when you run `/agent-factory:chief`. The title shows in the terminal tab, in agent view and in the desktop app's sidebar. A title you set yourself with `/rename` is kept. Plugins can't set a session's color, so run `/color red` in it yourself if you want it to stand out in agent view.
- **The team panel** shows who is working under the chief, live: each lead, the workers it started, and the brain, in rank colors, with what each is doing and whether it is working, waiting on one of its workers, or done. The desktop app and VS Code open it as a side pane. In the terminal, the plugin's `team_panel_layout` option (`/config`) picks one of four layouts:
  - **pane** (default): the tree is in Claude Code's team pane, docked beside the transcript in a fullscreen terminal, and the band above the prompt is one summary line. Claude Code opens the pane on its own only in a fullscreen terminal at least 144 columns wide; below that, or once you close the pane, the band shows the live layout. `/agent-factory:panel pane` opens it at any width: docked from 110 columns, otherwise above the prompt with only the roles still working.
  - **summary**: the band above the prompt is one summary line, and no pane opens. Use it with the team view (below), so every chief shows in one place instead of a pane per session.
  - **live**: the band above the prompt shows only the roles still working, under their leads.
  - **folded**: the band shows the tree, with each finished lead's workers folded into its row ("done · 2 workers").
  - The team pane shows every chief you have running, not just this session's: one heading per chief (`▾ chief · career-ops-client (here)`), with its roles under it. To fold or unfold a chief's roles, focus the pane with `ctrl+x tab` and press the heading's number (`1` to `9`), or click the heading. Folds last for the session. Two chiefs in one project are told apart by a short session id (plugins can't read a session's title). Each session with a chief or a team writes its role names, statuses and labels to `<data folder>/teams/<session>.json`; a chief whose session closed drops off within 30 seconds, and files older than a day are deleted. Every chief's session needs this version of the plugin to appear.
  - In every layout a role that is done, stopped, or idle with nothing running drops off after 3 minutes (a failed one after 15). The summary line still counts it, and it comes back if it starts working again. Collapse the band to its summary line with its `[-]`.
  - **The team view** shows every chief you have running, in one terminal, however many sessions you have open: `~/.agent-factory/bin/agent-factory team` (each session links the CLI there, in your data folder, when it starts; with the `data_dir` option set, it's `<data_dir>/bin/agent-factory`). Run it in a terminal of its own: a split beside your sessions (`tmux split-window -h`, a split in iTerm or VS Code's terminal) or a separate window. One heading per chief, its roles under it; press `1` to `9` to fold or unfold a chief, `a` to fold all, `q` to close. Folds are kept between runs. On Windows, where Python has no curses, it reprints every second and doesn't fold. `agent-factory team --once` prints it once. With the `summary` layout, `/agent-factory:panel` with no argument prints the command.
  - Turn the panel off for every session with the plugin's `team_panel` option (`/config`).
  - `/agent-factory:panel pane`, `summary`, `live` or `folded` switches the current session to that layout (and turns the panel on); `/agent-factory:panel off` turns it off. With no argument it says whether it is on and which layout it uses.
  - It needs Claude Code 2.1.287 or later, and doesn't draw under `claude -p`, `--bare`, `--safe-mode` or `disableAllHooks`.
  - Only one agent list shows at a time: while the team panel is on, the rows of Claude Code's own agent list (under the prompt, the desktop app's Background tasks, VS Code's running subagents) are hidden. They come back when you turn the panel off. A hidden agent still appears in Claude Code's full agent list.
- **Leads, workers and the brain are subagents, never teammates.** The factory starts them without a `name`, because with agent teams on (`CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1`) a named agent starts as a teammate, and a teammate gets no learned preferences, its report isn't recorded and the guard doesn't cover it. A hook refuses an Agent call that names a factory agent. The chief reaches a lead again with SendMessage to the agent ID its Agent call returned.

Each worker ends with a receipt: what it completed, what it changed, how it verified it, and what remains. Domain skills from Anthropic's knowledge-work plugins (engineering, design, marketing, product management) are used when installed.

## How it learns

Hooks record signals as you work: your prompts, rules you state ("always...", "never...", "from now on..."), each role's final report, tool calls that were denied (by auto mode, or reported by the role that was denied), and the outcome of tracked pull requests (for a project that hasn't opted in to version control learning, only whether you merged or closed the factory's own pull request). No hook reports a "No" at a permission prompt, so each role names the calls that were denied in its report. Saying the rule out loud ("always ask before pushing") is still the surest way to teach it. The brain agent reads these signals and writes lessons: one-line rules with a reason. When a role starts, the lessons that apply to it and to the current project are added to its context. Your own session gets every active and trial lesson at session start, and a note on any prompt after a lesson changes.

Lessons have a trust level:

- **active**: applied as a rule. A rule you state yourself is active at once.
- **trial**: inferred by the brain; applied and marked "on trial". It becomes active after three confirmations with no contradiction. A contradiction retires it, and a trial lesson unused for 60 days is retired.
- **proposed**: waits for you. A lesson that loosens a hard limit starts here, even when you stated it, and only you can accept it. The hard limits: pushing or opening pull requests without asking, merging, deploying or publishing, skipping review, skipping tests or checks, wider permissions, deleting data, branches or files outside the change, and messages or provider changes outside your machine. A contradicted active lesson also comes back here. Your session asks you about each proposed lesson once (Accept, Edit or Skip), so you rarely need `/agent-factory:brain` for it; a skipped one keeps waiting in the status line.

When you state a rule in a session, the session starts the brain in the background right away, so the rule becomes a lesson (or that one question) before the session ends.
- **retired**: no longer applied.

The same lesson learned in two or more projects is promoted to a lesson for all your projects.

### Learning from version control (opt-in)

The factory can also learn from a project's history: what you change in its work before you ship it, what you revert, and how you review. It is off for every project until you turn it on, during `/agent-factory:setup` or with `agent-factory project set vcs.level=<level>`:

| Level | Reads |
| --- | --- |
| `off` (default) | Nothing from your history. For the pull requests the factory opened it only notes whether you merged or closed them (and their title), not your comments, commits or checks |
| `local` | The same, plus git history in your clone: commits you add on top of the factory's work, and reverts or quick fixes after it merged. Needs no GitHub |
| `factory-prs` | Also, on pull requests the factory opened: your review comments with the file and code they were on, how many rounds of changes you asked for, commits you pushed before merging, and checks that failed on the factory's pushes. Needs `gh` |
| `all` | Also your reviews of pull requests the factory didn't open (yours and others'), issues you closed as not planned, and bugs traced back to factory work |

`vcs.third_party=yes` adds other people's and bots' comments (on `factory-prs` or `all`). They are evidence only: they can support a lesson your own words or actions point to, never make one. Everything read from version control is a correction or evidence, never a rule you stated, so its lessons start on trial. GitHub can't tell your own words from an agent's that posts under your login, so your reviews of other pull requests and your issue closes (level `all`) are evidence only, until something you say in a session points the same way.

To tell its commits from yours, the factory ends its own commit messages with an `Agent-Factory-Role:` trailer and records the branch head each time it hands work back (`agent-factory vcs handback`, and `prs track` for pull requests). `agent-factory vcs sync` reads what is new; the chief runs it when you say you reviewed or merged its work, and `/agent-factory:learn` runs it first. The first sync of a project looks back 30 days.

### How often the brain runs

Choose it with the plugin's `brain_runs` option in `/config` (a picker; it needs Claude Code 2.1.271 or later):

| Setting | The chief starts the brain |
| --- | --- |
| `after_each_report` | After every lead's report, when any signal waits (the earlier behaviour) |
| `when_pending` (default) | When 5 or more signals wait, or you stated a rule ("always...", "from now on...") |
| `daily` | At most once in 24 hours, when any signal waits |
| `manual` | Never on its own; only `/agent-factory:learn` runs it |

The session-start nudge to run the brain follows the same setting. `agent-factory brain due` prints whether the brain is due now and why; `agent-factory brain setting` prints the setting in force. Claude Code gives plugin options to hooks only, so each session start and each prompt records the setting in the data folder for the `agent-factory` command; a change in `/config` applies from your next prompt.

| Command | Does |
| --- | --- |
| `/agent-factory:remember <rule>` | Adds a rule you state, active at once |
| `/agent-factory:brain` | Lists lessons; accept, edit or forget them |
| `/agent-factory:learn` | Runs the brain now on pending signals |

Only your own session can accept or forget a lesson on your word. A hook blocks factory roles from doing it, from turning version control learning on or off, from editing lesson files, from force-pushing and from merging pull requests. Only lead-eng may push and open pull requests.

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
agent-factory queue list          # open items for this project, with each item's age (8d)
agent-factory queue show <id>
agent-factory queue done <id>     # you have dealt with it
```

A pull request the factory opens lists the queue items it resolves as `Resolves-Queue: q-...` lines in its description. When you merge it, `agent-factory prs sync` marks those items done, so the queue doesn't keep notes that are already fixed.

## Where data lives

Nothing is written into your repositories. Lessons, signals, project entries and the review queue live in one data folder:

1. `AGENT_FACTORY_DATA`, if set;
2. the plugin's `data_dir` option (`/config`), if set;
3. otherwise `~/.agent-factory`.

The `data_dir` option reaches only the plugin's hooks, so each session start records it in `~/.config/agent-factory/data_dir` for the `agent-factory` command in your terminal, and removes that file when the option is empty.

The folder belongs to the factory, not to Claude Code, so uninstalling or reinstalling the plugin never deletes what it learned, and a `--plugin-dir` load and a marketplace install share it. To remove everything, delete the folder yourself.

Everything is plain files: Markdown lessons and JSON Lines signals. `agent-factory export --out <dir>` copies the whole folder.

Version 0.3.0 kept each project's data in a `.agent-factory/` folder inside its repository, where `git clean -x` or a fresh clone could delete it. From 0.3.1, the first session start moves that data back to the data folder and removes the repository's folder. A file that already exists in the data folder is never overwritten; the repository's copy then stays where it is. The `/.agent-factory/` line 0.3.0 added to `.git/info/exclude` is harmless and stays.

The factory sends nothing anywhere itself. Roles use the same tools and services your session does, such as `gh` for pull requests.

## What gets recorded

In a registered project, and only there, the hooks save these signals to the data folder:

- every prompt you type in the main session, word for word (text you paste is kept but never read as a rule you stated);
- the final report of each factory role;
- tool calls auto mode denied;
- in a project you opted in to version control learning, what its level allows, when `vcs sync` runs (see [Learning from version control](#learning-from-version-control-opt-in)).

Each signal is capped at 4,000 characters. Harness messages such as background task notices are skipped. Nothing leaves your machine. Sessions in folders you haven't registered record nothing.

To stop recording in a project, run `agent-factory project remove` in it. Its lessons, queue and signals stay, and `project init` brings them back; `project remove --purge` deletes them too. Only your own session can remove a project; the guard blocks factory roles.

## The `agent-factory` command

The plugin puts `agent-factory` on the Bash tool's PATH, so roles and your session can run it. To run it in your own terminal, add the plugin's `bin` folder to your PATH, or call it by its full path; inside a session, `echo $AGENT_FACTORY_BIN` prints that folder. Run it inside a project's repository; `--help` on any command shows its options.

| Command | Does |
| --- | --- |
| `doctor` | Checks python, git, gh and the data folder |
| `paths` | Prints the data folder, this project's key and whether it is registered |
| `project init\|show\|list\|set\|remove` | Registers this project, shows it, lists all projects, changes a field, unregisters it (`--purge` also deletes its data) |
| `status` | One line of what is new since you last looked |
| `lesson list\|show` | This project's lessons and your lessons for all projects |
| `lesson export [--write <file>]` | Prints active lessons as Markdown bullets; `--write` puts them between `<!-- agent-factory:lessons start -->` and `end` markers under `## Standing rules` in the file, leaving the rest of it alone |
| `lesson add\|set\|accept\|forget\|promote` | Changes lessons. `accept`, `forget` and making a lesson active need your own session |
| `context --role <role>` | The lesson text a role receives when it starts |
| `queue list\|show\|add\|done` | The review queue |
| `prs track\|list\|sync` | Pull requests the factory opened, and their outcome (below `factory-prs` sync reads only whether they were merged or closed); a merged pull request marks its `Resolves-Queue:` items done |
| `vcs sync\|handback\|show` | Learning from version control: read what is new, record a handback, show the project's setting |
| `events pending` | Signals the brain hasn't read yet |
| `worktrees clean` | Removes finished implementer worktrees |
| `export --out <dir>` | Copies the data folder |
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
claude plugin marketplace update agent-plugins
claude plugin update agent-factory@agent-plugins
```

Restart Claude Code after updating. Updates never touch the data folder.

`claude plugin uninstall agent-factory@agent-plugins` removes the plugin and leaves the data folder. To erase what the factory learned, delete the folder that `agent-factory paths` prints (`~/.agent-factory` unless you changed it).

## Troubleshooting

- **Roles don't get my lessons.** Run `agent-factory paths` in the repository: `registered` must be `True`. Then run `agent-factory context --role lead-eng` to see the text that role receives. Lessons with status `proposed` or `retired` are not applied.
- **A rule I stated didn't become a lesson.** At session start, the factory starts the brain in the background when 15 or more signals are waiting or it hasn't run for a day. Run `/agent-factory:learn` to process them now, or use `/agent-factory:remember` to add the rule at once.
- **`agent-factory: command not found`.** Use `"$AGENT_FACTORY_BIN/agent-factory"`, or restart the session so the plugin's `bin` folder is on the PATH.
- **Pull request outcomes aren't recorded.** Syncing them needs `gh` signed in (`gh auth status`). Only merge or close is read until you set `factory-prs` or `all`: `agent-factory vcs show` prints the project's level.
- **Something else.** `agent-factory doctor` checks the machine; `/agent-factory:setup` shows the project as registered.

## License

MIT
