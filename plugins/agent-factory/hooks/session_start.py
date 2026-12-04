#!/usr/bin/env python3
"""SessionStart (startup|resume|clear).

Resolves the data dir, makes the pointer file record the data_dir option so the CLI
finds it outside hooks, exports AGENT_FACTORY_DATA and AGENT_FACTORY_BIN through
CLAUDE_ENV_FILE, and, when the cwd's project is registered, adds the status line and
the lessons that apply to the session, and a brain nudge.
"""
import sys

sys.dont_write_bytecode = True  # keep the plugin folder free of __pycache__

import os
import shlex
from datetime import datetime, timezone

from _common import IS_CODEX, PLUGIN_ROOT, emit_context, read_input, registered_project, run

NUDGE_PENDING = 15
NUDGE_AGE_HOURS = 24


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
    try:
        policy = api.brain_due(key)
    except Exception:
        policy = {"setting": "after_each_report", "due": True}
    if policy["setting"] == "manual":
        return ""
    if policy["setting"] == "after_each_report":
        due = pending >= NUDGE_PENDING or age is None or age > NUDGE_AGE_HOURS
    else:
        due = policy["due"]
    if due:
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

    if not IS_CODEX:
        setup_claude_session(api)

    key = registered_project(api, data.get("cwd") or os.getcwd())
    if not key:
        return
    line = api.status_line(key, mark_seen=True) or ""
    lessons = ""
    try:
        # Lessons for this session, plus the state the refresh hook compares later prompts with.
        session = data.get("session_id")
        lessons = api.session_context_text(
            key, session if isinstance(session, str) else None, line, claude_workflow=not IS_CODEX,
        )
    except Exception:
        pass
    parts = [line, lessons]
    if not IS_CODEX:
        parts.append(nudge(api, key))
    emit_context("SessionStart", "\n".join(p for p in parts if p))


def setup_claude_session(api):
    # Sync the pointer first: a stale one would otherwise decide the folder exported below.
    # Each step on its own: a failed pointer write must not stop the export.
    try:
        api.sync_pointer()
    except Exception:
        pass
    try:
        api.record_brain_runs()
    except Exception:
        pass
    data_dir = str(api.data_dir())
    # Bring back project data that version 0.3.0 kept inside repositories. No-op once done.
    try:
        api.migrate_repo_folders()
    except Exception:
        pass
    try:
        export_env(data_dir)
    except Exception:
        pass
    # One path to start the team view from a Rex pane or float: <data dir>/bin/agent-factory.
    try:
        from agent_factory import team
        team.link_bin(str(PLUGIN_ROOT))
    except Exception:
        pass


run(main)
