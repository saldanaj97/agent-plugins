---
name: panel
description: Switch agent-factory's live team panel for this session to its summary line, the team pane or a band above the prompt (live or folded), or turn it off. The user runs this; don't run it yourself.
argument-hint: summary|pane|live|folded|off
disable-model-invocation: true
---

The team panel didn't answer this command, so its code isn't loaded in this session. Tell the user, in two lines:

- The team panel needs Claude Code 2.1.287 or later, in the terminal, the desktop app or VS Code. It doesn't load under `claude -p`, `--bare`, `--safe-mode`, or with `disableAllHooks` set.
- `/plugin` lists agent-factory; if it's disabled there, enable it and restart the session.
