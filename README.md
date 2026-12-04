# agent-plugins

Claude Code plugins for working with coding agents.

| Plugin | What it does |
|---|---|
| [agent-factory](plugins/agent-factory) | A software factory: a chief, six leads and their workers take work to an open pull request or a finished draft, and learn your preferences as they go. |
| [repo-knowledge-builder](plugins/repo-knowledge-builder) | A PR quiz gate: before an agent-written PR merges, you pass a short quiz on its diff, so you understand the code your agents write. |

## Install

```sh
claude plugin marketplace add saldanaj97/agent-plugins
claude plugin install agent-factory@agent-plugins
claude plugin install repo-knowledge-builder@agent-plugins
```

You can install either plugin on its own; neither depends on the other. Each plugin's README covers setup, settings and limits.

### Agent-factory in Codex

Install `agent-factory@agent-plugins` from this marketplace in Codex, then review and trust its hooks in Codex settings. The Codex plugin shares the factory data folder, project registrations, lesson context and prompt signals with Claude Code. In registered projects, both runtimes record prompts and queue standing rules for the brain. The team panel, role guards, subagent hooks and interactive proposal workflow belong to Claude Code.

The Codex manifest explicitly loads `hooks/codex.json`. When a shared hook registration changes in `hooks/hooks.json`, run `python3 plugins/agent-factory/hooks/build_codex_manifest.py` and commit the generated file. The agent-factory test suite checks that it stays in sync.

## Update

```sh
claude plugin marketplace update agent-plugins
claude plugin update agent-factory@agent-plugins
claude plugin update repo-knowledge-builder@agent-plugins
```

## Develop

Load a plugin from a checkout for one session with `claude --plugin-dir ./plugins/<name>`. Each plugin has its own tests:

```sh
(cd plugins/agent-factory && python3 -m unittest discover -s tests -p 'test_*.py')
(cd plugins/repo-knowledge-builder && python3 -m unittest discover -s tests -p 'test_*.py')
claude plugin validate .
```

## License

MIT
