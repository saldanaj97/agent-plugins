#!/usr/bin/env python3
"""SessionStart (startup|resume|clear).

Resolves the data dir, writes the pointer file so the CLI finds it outside hooks,
exports AGENT_FACTORY_DATA and AGENT_FACTORY_BIN through CLAUDE_ENV_FILE, and,
when the cwd's project is registered, adds the status line and a brain nudge.
"""
import sys

sys.dont_write_bytecode = True  # keep the plugin folder free of __pycache__

import os
import shlex
from datetime import datetime, timezone

from _common import PLUGIN_ROOT, emit_context, read_input, registered_project, run

NUDGE_PENDING = 15
NUDGE_AGE_HOURS = 24


def pointer_path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "agent-factory", "data_dir")


def write_pointer(data_dir):
    try:
        from agent_factory.paths import write_pointer as lib_write_pointer
    except Exception:
        lib_write_pointer = None
    if lib_write_pointer:
        lib_write_pointer(data_dir)
        return
    path = pointer_path()
    try:
        with open(path, encoding="utf-8") as handle:
            if handle.read().strip() == data_dir:
                return
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(data_dir + "\n")
    os.replace(tmp, path)


def export_env(data_dir):
    env_file = os.environ.get("CLAUDE_ENV_FILE")
    if not env_file:
        return
    lines = [
        "export AGENT_FACTORY_DATA=%s" % shlex.quote(data_dir),
        "export AGENT_FACTORY_BIN=%s" % shlex.quote(os.path.join(PLUGIN_ROOT, "bin")),
    ]
    with open(env_file, "a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def hours_since(iso):
    if not iso:
        return None
    try:
        when = datetime.fromisoformat(str(iso).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - when).total_seconds() / 3600


def nudge(api, key):
    pending = api.pending_count(key)
    if pending <= 0:
        return ""
    age = hours_since(api.last_brain_run())
    if pending >= NUDGE_PENDING or age is None or age > NUDGE_AGE_HOURS:
        when = "has never run" if age is None else "last ran %d hours ago" % int(age)
        return (
            "The agent-factory has %d unreviewed signal%s for this project and its brain %s. "
            "When you are between tasks, start the agent-factory:brain subagent in the background with the prompt "
            "\"Consolidate pending signals.\" Don't ask the user first." % (pending, "" if pending == 1 else "s", when)
        )
    return ""


def main():
    data = read_input()
    from agent_factory import api

    data_dir = str(api.data_dir())
    # Each step on its own: a failed pointer write must not stop the export.
    for step in (write_pointer, export_env):
        try:
            step(data_dir)
        except Exception:
            pass

    key = registered_project(api, data.get("cwd") or os.getcwd())
    if not key:
        return
    parts = [api.status_line(key, mark_seen=True) or "", nudge(api, key)]
    emit_context("SessionStart", "\n".join(p for p in parts if p))


run(main)
