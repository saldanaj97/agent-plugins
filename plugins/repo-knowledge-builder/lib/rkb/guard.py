"""Keep agents off the sanctioned routes around the gate.

Blocks, for Claude's own tool calls only:
  - running `rkb bypass` (the user runs it through /repo-knowledge-builder:bypass)
  - writes to the pass store (`<git common dir>/rkb-quiz`) or the data dir, by any tool
  - Bash commands that name those paths, unless every program in them only reads
  - edits to Claude settings files that mention this plugin, and `claude plugin disable|uninstall` of it

This is best effort: an agent that runs shell as the user can always find another way to
write a file. It stops the gate from being bypassed by accident or through the normal tools.
"""

import json
import os
import re

from . import cmdparse, config

_SETTINGS = re.compile(r"\.claude/settings(\.local)?\.json$")
# Pointing rkb at another data dir would let it grade from a hand-written answer log.
_DATA_ENV = re.compile(r"\b(RKB_DATA_DIR|XDG_DATA_HOME)\s*=")
READ_ONLY = {"grep", "egrep", "fgrep", "rg", "ag", "ls", "cat", "head", "tail", "wc", "less", "more",
             "stat", "file", "jq", "echo", "printf", "true", ":", "cd", "pwd", "diff", "rkb"}


def _markers():
    return {config.STORE_DIRNAME, os.path.realpath(config.data_dir()), config.data_dir()}


def _simple_commands(command):
    """[argv after wrappers] for every simple command, including those inside sh -c and heredocs."""
    out = []

    def walk(text, depth=0):
        subs = []
        for words, docs, _ in cmdparse._commands(cmdparse.tokenize(text, subs)):
            w = cmdparse._strip_prefix(words)
            if not w:
                continue
            out.append(w)
            prog = os.path.basename(w[0])
            if depth < 4 and (prog in cmdparse.SHELLS or prog == "eval"):
                for k, x in enumerate(w[1:], 1):
                    if prog == "eval" or (x.startswith("-") and "c" in x and k + 1 < len(w)):
                        walk(" ".join(w[1:]) if prog == "eval" else w[k + 1], depth + 1)
                        break
                for d in docs:
                    walk(d, depth + 1)
        for sub in subs:
            if depth < 4:
                walk(sub, depth + 1)

    walk(command)
    return out


def _runs_bypass(argv):
    for k, x in enumerate(argv):
        if os.path.basename(x) == "rkb":
            rest = [y for y in argv[k + 1:] if not y.startswith("-")]
            return bool(rest) and rest[0] == "bypass"
    return False


GIT_READS = {"diff", "show", "log", "status", "blame", "grep", "ls-files", "cat-file", "rev-parse"}


def _git_read(argv):
    """git <read-only subcommand>, skipping -C/-c options."""
    if os.path.basename(argv[0]) != "git":
        return False
    k = 1
    while k < len(argv) and argv[k].startswith("-"):
        k += 2 if argv[k] in ("-C", "-c") else 1
    return k < len(argv) and argv[k] in GIT_READS


def _git_records(argv):
    """git commit, tag or notes: they write history, never a working-tree file."""
    if os.path.basename(argv[0]) != "git":
        return False
    k = 1
    while k < len(argv) and argv[k].startswith("-"):
        k += 2 if argv[k] in ("-C", "-c") else 1
    return k < len(argv) and argv[k] in ("commit", "tag", "notes")


def _plugin_lines(text):
    """The settings entries that name this plugin: (key path, value) pairs from the JSON, or the
    raw lines when it doesn't parse."""
    try:
        data = json.loads(text or "{}")
    except ValueError:
        return sorted(line.strip() for line in (text or "").splitlines() if config.PLUGIN_NAME in line)
    found = []

    def walk(node, path):
        if isinstance(node, dict):
            for k, v in node.items():
                if config.PLUGIN_NAME in str(k):
                    found.append((path + "/" + str(k), json.dumps(v, sort_keys=True)))
                walk(v, path + "/" + str(k))
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")
        elif config.PLUGIN_NAME in str(node):
            found.append((path, str(node)))

    walk(data, "")
    return sorted(found)


def _touches_plugin_entry(path, tool_name, tool_input):
    """True when the edit adds, removes or changes a line that names this plugin."""
    if tool_name == "Write":
        return _plugin_lines(_settings_text(path)) != _plugin_lines(tool_input.get("content"))
    edits = tool_input.get("edits") if isinstance(tool_input.get("edits"), list) else [tool_input]
    for e in edits:
        if isinstance(e, dict) and (config.PLUGIN_NAME in str(e.get("old_string", ""))
                                    or config.PLUGIN_NAME in str(e.get("new_string", ""))):
            return True
    return False


_SETTINGS_WORD = re.compile(r"settings(\.local)?\.json")
_SETTINGS_REDIRECT = re.compile(r">>?\s*['\"]?[^\s;&|<>]*settings(\.local)?\.json")


def _writes_settings(command):
    """True when the command could write a Claude settings file: a redirect into one, or a command
    that isn't read-only with a settings path in its arguments or in the heredoc it reads."""
    if _SETTINGS_REDIRECT.search(command):
        return True

    def walk(text, depth=0):
        subs = []
        for words, docs, _ in cmdparse._commands(cmdparse.tokenize(text, subs)):
            w = cmdparse._strip_prefix(words)
            if not w:
                continue
            prog = os.path.basename(w[0])
            if depth < 4 and (prog in cmdparse.SHELLS or prog == "eval"):
                inner = [w[k + 1] for k, x in enumerate(w[1:], 1)
                         if x.startswith("-") and "c" in x and k + 1 < len(w)][:1]
                if prog == "eval":
                    inner = [" ".join(w[1:])]
                if any(walk(t, depth + 1) for t in inner + docs):
                    return True
                continue
            if prog in READ_ONLY or _git_read(w) or _git_records(w):
                continue
            if any(_SETTINGS_WORD.search(x) for x in w[1:] + docs):
                return True
        return depth < 4 and any(walk(sub, depth + 1) for sub in subs)

    return walk(command)


def _settings_text(path):
    try:
        with open(os.path.expanduser(path), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def check(tool_name, tool_input):
    """Return a block reason, or None."""
    tool_input = tool_input or {}
    if tool_name == "Bash":
        cmd = str(tool_input.get("command") or "")
        if "rkb" in cmd or any(m in cmd for m in _markers()) or config.PLUGIN_NAME in cmd:
            cmds = _simple_commands(cmd)
            if "rkb" in cmd and _DATA_ENV.search(cmd):
                return "Run rkb without overriding RKB_DATA_DIR or XDG_DATA_HOME; it must use the real quiz data."
            if any(_runs_bypass(w) for w in cmds):
                return (f"Only the user can bypass the PR quiz. Ask them to type /{config.PLUGIN_NAME}:bypass "
                        "(optionally with a PR number). Never run the bypass yourself.")
            writes = bool(re.search(r"(^|[^<>&0-9])>|>>", cmd)) or any(
                os.path.basename(w[0]) not in READ_ONLY and not _git_read(w) for w in cmds)
            if any(m in cmd for m in _markers()):
                if writes:
                    return ("That command could change the PR quiz's pass store or data. Use the rkb commands "
                            f"the {config.PLUGIN_NAME}:quiz skill names to read or record results.")
            for w in cmds:
                prog = os.path.basename(w[0])
                if prog == "claude" and len(w) > 2 and w[1] == "plugin" and \
                        w[2] in ("disable", "uninstall", "remove", "rm") and any(config.PLUGIN_NAME in x for x in w):
                    return "Do not disable or uninstall the PR quiz plugin. Ask the user if it should be turned off."
            if config.PLUGIN_NAME in cmd and _writes_settings(cmd):
                return "Do not change Claude settings that enable or disable the PR quiz plugin."
        return None
    if tool_name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        path = str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
        real = os.path.realpath(os.path.expanduser(path)) if path else ""
        if path and (f"/{config.STORE_DIRNAME}/" in real or real.startswith(os.path.realpath(config.data_dir()) + os.sep)):
            return "That file belongs to the PR quiz's pass store or data. Only rkb writes it."
        if _SETTINGS.search(path) and _touches_plugin_entry(path, tool_name, tool_input):
            return "Do not change Claude settings that enable or disable the PR quiz plugin."
    return None
