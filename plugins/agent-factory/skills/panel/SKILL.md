---
name: panel
description: Turn agent-factory's live team panel on or off for this session, open it as a side pane, or switch its terminal layout (sidebar, live or folded). The user runs this; don't run it yourself.
argument-hint: on|off|pane|sidebar|live|folded
disable-model-invocation: true
---

The team panel didn't answer this command, so its code isn't loaded in this session. Tell the user, in two lines:

- The team panel needs Claude Code 2.1.287 or later, in the terminal, the desktop app or VS Code. It doesn't load under `claude -p`, `--bare`, `--safe-mode`, or with `disableAllHooks` set.
- `/plugin` lists agent-factory; if it's disabled there, enable it and restart the session.
