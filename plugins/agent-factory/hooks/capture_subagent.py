#!/usr/bin/env python3
"""Record a factory role's final report as a signal.

SubagentStop (^agent-factory:): the report is last_assistant_message.
PostToolUse (SubagentHandback): in auto mode a subagent delivers its report through the
SubagentHandback tool instead, as tool_input.message, and last_assistant_message at
SubagentStop is only its closing text. The handback is recorded and leaves a marker so
the SubagentStop that follows doesn't record that closing text as a second report.
"""
import sys

sys.dont_write_bytecode = True  # keep the plugin folder free of __pycache__

import re

from _common import factory_role, read_input, registered_project, run

ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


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
    api.add_event(
        "subagent_report",
        report,
        project=key,
        session_id=data.get("session_id"),
        agent_type=data.get("agent_type"),
        meta=meta,
    )
    if handback:
        mark = marker(api, data.get("agent_id"))
        if mark is not None:
            mark.parent.mkdir(parents=True, exist_ok=True)
            mark.touch()


run(main)
