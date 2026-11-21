#!/usr/bin/env python3
"""PermissionDenied: record a tool call auto mode denied as a signal, in registered projects only.

It fires only for auto mode's denials, not when the user refuses a permission prompt."""
import sys

sys.dont_write_bytecode = True  # keep the plugin folder free of __pycache__

import json

from _common import read_input, registered_project, run


def describe(tool, tool_input):
    if not isinstance(tool_input, dict):
        return tool
    for field in ("command", "file_path", "notebook_path", "url", "pattern"):
        value = tool_input.get(field)
        if isinstance(value, str) and value:
            return "%s: %s" % (tool, value)
    return "%s: %s" % (tool, json.dumps(tool_input)[:1000])


def main():
    data = read_input()
    from agent_factory import api

    key = registered_project(api, data.get("cwd"))
    if not key:
        return
    tool = data.get("tool_name") or "unknown tool"
    api.add_event(
        "permission_denied",
        describe(tool, data.get("tool_input")),
        project=key,
        session_id=data.get("session_id"),
        agent_type=data.get("agent_type") or None,
        meta={"tool_name": tool, "reason": data.get("reason") or "", "permission_mode": data.get("permission_mode") or ""},
    )


run(main)
