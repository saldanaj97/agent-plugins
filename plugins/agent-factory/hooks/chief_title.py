#!/usr/bin/env python3
"""UserPromptSubmit: title the session "chief · <project>" when the user loads the chief.

The title shows in the terminal tab, agent view and the desktop app's sidebar, so the
chief's session stands out from the others. A title the user set themselves is kept.
"""
import sys

sys.dont_write_bytecode = True  # keep the plugin folder free of __pycache__

import json
import os

from _common import factory_role, read_input, run

PREFIX = "chief · "


def project_name(cwd):
    from agent_factory import projects

    key = projects.project_key(cwd)
    if key and projects.registered(key):
        data = projects.load_project(key)
        if isinstance(data, dict) and data.get("name"):
            return str(data["name"])
    root = projects.repo_root(cwd)
    return (root.name if root is not None else os.path.basename(os.path.abspath(cwd))) or "project"


def main():
    data = read_input()
    if factory_role(data):
        return
    prompt = data.get("prompt")
    if not isinstance(prompt, str) or not prompt.lstrip().startswith("/agent-factory:chief"):
        return
    current = data.get("session_title") or ""
    if current and not current.startswith(PREFIX):
        return
    title = PREFIX + project_name(data.get("cwd") or os.getcwd())
    if title == current:
        return
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "sessionTitle": title}}))


run(main)
