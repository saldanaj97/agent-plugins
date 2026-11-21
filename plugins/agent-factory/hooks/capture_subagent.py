#!/usr/bin/env python3
"""SubagentStop (^agent-factory:): record the role's final report as a signal."""
import sys

sys.dont_write_bytecode = True  # keep the plugin folder free of __pycache__

from _common import factory_role, read_input, registered_project, run


def main():
    data = read_input()
    role = factory_role(data)
    if not role:
        return
    report = data.get("last_assistant_message")
    if not isinstance(report, str) or not report.strip():
        return
    from agent_factory import api

    key = registered_project(api, data.get("cwd"))
    if not key:
        return
    meta = {"role": role}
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


run(main)
