#!/usr/bin/env python3
"""Record a factory role's final report as a signal.

SubagentStop (^agent-factory:): the report is last_assistant_message.
PostToolUse (SubagentHandback): in auto mode a subagent delivers its report through the
SubagentHandback tool instead, as tool_input.message, and last_assistant_message at
SubagentStop is only its closing text. The handback is recorded and leaves a marker so
the SubagentStop that follows doesn't record that closing text as a second report.

PostToolUse (Agent|Task): a role's Agent call that started a background agent is noted as
that role's child. Claude Code starts a nested agent in the background, and a lead that waits
on one ends a turn while the child runs; SubagentStop fires for that turn too, with text like
"Waiting for the implementer's receipt." So a SubagentStop whose role still has a child in
background_tasks (the session's in-flight work, which lists no owner) is not its report: the
role resumes when the child finishes, and its later SubagentStop carries the real one.

Each role puts a "Denied: <tool>: <what>" line in its report for every tool call the
permission system denied it. Those lines are also recorded as one tool_denied signal, since
no hook reports a "No" at a permission prompt.
"""
import sys

sys.dont_write_bytecode = True  # keep the plugin folder free of __pycache__

import re
import time

from _common import factory_role, read_input, registered_project, run

ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
DENIED_RE = re.compile(r"^[\s>*_-]*Denied\**\s*:\**\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
NONE_RE = re.compile(r"^(none|nothing|no)\b", re.IGNORECASE)


def denied_lines(report):
    return [m.group(1) for m in DENIED_RE.finditer(report) if not NONE_RE.match(m.group(1))]


CHILD_TOOLS = ("Agent", "Task")
CHILDREN_KEEP_DAYS = 7


def valid_id(value):
    return isinstance(value, str) and bool(ID_RE.match(value))


def marker(api, agent_id):
    if not valid_id(agent_id):
        return None
    return api.data_dir() / "state" / "handback" / agent_id


def children_dir(api):
    return api.data_dir() / "state" / "children"


def note_child(api, data):
    """Record the background agent a role's Agent call started, under the role's agent ID."""
    parent = data.get("agent_id")
    response = data.get("tool_response")
    if not valid_id(parent) or not isinstance(response, dict):
        return
    child = response.get("agentId")
    if not valid_id(child) or not (response.get("isAsync") or response.get("status") == "async_launched"):
        return
    root = children_dir(api)
    d = root / parent
    d.mkdir(parents=True, exist_ok=True)
    (d / child).touch()
    # Children are kept after a report, since a lead may resume the same worker with
    # SendMessage; parents untouched for a week are dropped.
    cutoff = time.time() - CHILDREN_KEEP_DAYS * 86400
    for old in root.iterdir():
        try:
            if old != d and old.is_dir() and old.stat().st_mtime < cutoff:
                for f in old.iterdir():
                    f.unlink()
                old.rmdir()
        except OSError:
            pass


def waiting_on_child(api, data):
    """True when this agent still has a child of its own running: its turn ended mid-wait."""
    agent_id = data.get("agent_id")
    tasks = data.get("background_tasks")
    if not valid_id(agent_id) or not isinstance(tasks, list):
        return False
    d = children_dir(api) / agent_id
    if not d.is_dir():
        return False
    mine = {f.name for f in d.iterdir()}
    live = {t.get("id") for t in tasks if isinstance(t, dict)}
    return bool(mine & live)


def main():
    data = read_input()
    role = factory_role(data)
    if not role:
        return
    from agent_factory import api

    if data.get("hook_event_name") == "PostToolUse" and data.get("tool_name") in CHILD_TOOLS:
        note_child(api, data)
        return
    handback = data.get("hook_event_name") == "PostToolUse"
    if handback and data.get("tool_name") != "SubagentHandback":
        return
    if handback:
        tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
        report = tool_input.get("message")
    else:
        mark = marker(api, data.get("agent_id"))
        if mark is not None and mark.exists():
            try:
                mark.unlink()
            except OSError:
                pass
            return
        if waiting_on_child(api, data):
            return
        report = data.get("last_assistant_message")
    if not isinstance(report, str) or not report.strip():
        return

    key = registered_project(api, data.get("cwd"))
    if not key:
        return
    meta = {"role": role}
    if handback:
        meta["via"] = "SubagentHandback"
    for field in ("agent_id", "agent_transcript_path"):
        if data.get(field):
            meta[field] = data[field]
    # The brain's own report is not recorded: it would be a pending signal that starts the
    # next brain run. Its denied calls below still are.
    if role != "brain":
        api.add_event(
            "subagent_report",
            report,
            project=key,
            session_id=data.get("session_id"),
            agent_type=data.get("agent_type"),
            meta=meta,
        )
    denied = denied_lines(report)
    if denied:
        api.add_event(
            "tool_denied",
            "\n".join(denied),
            project=key,
            session_id=data.get("session_id"),
            agent_type=data.get("agent_type"),
            meta={"role": role, "count": len(denied), "permission_mode": data.get("permission_mode") or "",
                  "agent_id": data.get("agent_id") or ""},
        )
    if handback:
        mark = marker(api, data.get("agent_id"))
        if mark is not None:
            mark.parent.mkdir(parents=True, exist_ok=True)
            mark.touch()


run(main)
