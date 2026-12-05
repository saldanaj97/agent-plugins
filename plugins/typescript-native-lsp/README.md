# typescript-native-lsp

Gives Claude Code TypeScript and JavaScript code intelligence from the language server that matches each project's own TypeScript.

| Project has | Server started by `scripts/ts-lsp` |
|---|---|
| TypeScript 7+ in `node_modules` | The project's own `tsc --lsp --stdio` |
| TypeScript 6 or older in `node_modules` | `typescript-language-server --stdio`, which uses the project's `tsserver` |
| No TypeScript of its own | The global `tsc --lsp --stdio` |

The script looks for the nearest `node_modules/typescript` at or above the folder Claude Code was started in. In a monorepo where packages pin different TypeScript versions, it picks one server for the whole session.

It replaces the official `typescript-lsp` plugin, which runs `typescript-language-server`. That server needs the JavaScript `tsserver`, and TypeScript 7 no longer ships it.

## Requirements

- TypeScript 7 or later, with `tsc` on your `PATH`, for example `brew install typescript`.
- For projects on TypeScript 6 or older: `typescript-language-server` on your `PATH` (`npm i -g typescript-language-server`). Without it, those projects fall back to the global TypeScript 7.

Check them with:

```sh
tsc --version          # Version 7.x
tsc --lsp --help       # lists the lsp flags
typescript-language-server --version
```

## Install

```sh
claude plugin marketplace add saldanaj97/plugins
claude plugin install typescript-native-lsp@agent-plugins
claude plugin disable typescript-lsp@claude-plugins-official
```

Restart Claude Code afterwards. Keep only one TypeScript LSP plugin enabled, because both claim the same file extensions.
