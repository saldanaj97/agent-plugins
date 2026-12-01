# agent-plugins

Claude Code plugins for working with coding agents.

| Plugin | What it does |
|---|---|
| [agent-factory](plugins/agent-factory) | A software factory: a chief, five leads and their workers take work to an open pull request or a finished draft, and learn your preferences as they go. |
| [repo-knowledge-builder](plugins/repo-knowledge-builder) | A PR quiz gate: before an agent-written PR merges, you pass a short quiz on its diff, so you understand the code your agents write. |

## Install

```sh
claude plugin marketplace add saldanaj97/agent-plugins
claude plugin install agent-factory@agent-plugins
claude plugin install repo-knowledge-builder@agent-plugins
```

You can install either plugin on its own; neither depends on the other. Each plugin's README covers setup, settings and limits.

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
