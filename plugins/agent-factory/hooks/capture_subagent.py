#!/usr/bin/env python3
"""Record a factory role's final report as a signal.

SubagentStop (^agent-factory:): the report is last_assistant_message.
PostToolUse (SubagentHandback): in auto mode a subagent delivers its report through the
SubagentHandback tool instead, as tool_input.message, and last_assistant_message at
SubagentStop is only its closing text. The handback is recorded and leaves a marker so
the SubagentStop that follows doesn't record that closing text as a second report.

Each role puts a "Denied: <tool>: <what>" line in its report for every tool call the
permission system denied it. Those lines are also recorded as one tool_denied signal, since
no hook reports a "No" at a permission prompt.
"""
import sys

sys.dont_write_bytecode = True  # keep the plugin folder free of __pycache__

import re

from _common import factory_role, read_input, registered_project, run

ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
DENIED_RE = re.compile(r"^[\s>*_-]*Denied\**\s*:\**\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
NONE_RE = re.compile(r"^(none|nothing|no)\b", re.IGNORECASE)


def denied_lines(report):
    return [m.group(1) for m in DENIED_RE.finditer(report) if not NONE_RE.match(m.group(1))]


def marker(api, agent_id):
    if not isinstance(agent_id, str) or not ID_RE.match(agent_id):
        return None
    return api.data_dir() / "state" / "handback" / agent_id


def main():
    data = read_input()
    role = factory_role(data)
    if not role:
        return
    from agent_factory import api

    handback = data.get("hook_event_name") == "PostToolUse"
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
