"""Keep agents off the sanctioned routes around the gate.

Blocks, for Claude's own tool calls only:
  - `rkb bypass` (the user runs it through /repo-knowledge-builder:bypass)
  - writes to the pass store (`<git common dir>/rkb-quiz`) or the data dir, by any tool
  - Bash commands that name those paths, other than a plain `rkb ...` call
  - edits to Claude settings files that mention this plugin (turning it off)

This is best effort: an agent that runs shell as the user can always find another way to
write a file. It stops the gate from being bypassed by accident or through the normal tools.
"""

import os
import re

from . import config

_BYPASS = re.compile(r"(?<![\w-])rkb\b[^;&|\n]*\bbypass\b")
_SETTINGS = re.compile(r"\.claude/settings(\.local)?\.json$")


def _markers():
    data = os.path.realpath(config.data_dir())
    return [config.STORE_DIRNAME, data, config.data_dir(), "repo-knowledge-builder/answers",
            "repo-knowledge-builder/events", "repo-knowledge-builder/last-block"]


def _is_plain_rkb(command):
    c = command.strip()
    return bool(re.match(r"^rkb(\s|$)", c)) and not re.search(r"[;&|`<>]|\$\(", c)


def check(tool_name, tool_input):
    """Return a block reason, or None."""
    tool_input = tool_input or {}
    if tool_name == "Bash":
        cmd = str(tool_input.get("command") or "")
        if _BYPASS.search(cmd):
            return (f"Only the user can bypass the PR quiz. Ask them to type /{config.PLUGIN_NAME}:bypass "
                    "(optionally with a PR number). Never run the bypass yourself.")
        if not _is_plain_rkb(cmd) and any(m in cmd for m in _markers()):
            return ("That command touches the PR quiz's pass store or data. Use the rkb commands the "
                    f"{config.PLUGIN_NAME}:quiz skill names, and nothing else, to read or record results.")
        if config.PLUGIN_NAME in cmd and re.search(r"settings(\.local)?\.json", cmd):
            return "Do not change Claude settings that enable or disable the PR quiz plugin."
        return None
    if tool_name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        path = str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
        real = os.path.realpath(os.path.expanduser(path)) if path else ""
        if path and (f"/{config.STORE_DIRNAME}/" in real or real.startswith(os.path.realpath(config.data_dir()) + os.sep)):
            return "That file belongs to the PR quiz's pass store or data. Only rkb writes it."
        if _SETTINGS.search(path):
            text = " ".join(str(tool_input.get(k) or "") for k in ("content", "new_string", "old_string"))
            text += " ".join(str(e.get("new_string", "")) + str(e.get("old_string", ""))
                             for e in tool_input.get("edits") or [] if isinstance(e, dict))
            if config.PLUGIN_NAME in text:
                return "Do not change Claude settings that enable or disable the PR quiz plugin."
    return None
