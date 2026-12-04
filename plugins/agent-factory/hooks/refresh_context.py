#!/usr/bin/env python3
"""UserPromptSubmit: tell the main session when its learned preferences changed.

Main session only, registered projects only. SessionStart records which lessons the
session was given; this compares them with the lessons now and adds context only when
they differ (or when the status line has something new). Silent otherwise.
"""
import sys

sys.dont_write_bytecode = True  # keep the plugin folder free of __pycache__

from _common import IS_CODEX, emit_context, factory_role, read_input, registered_project, run


def main():
    data = read_input()
    if factory_role(data):
        return
    session = data.get("session_id")
    if not isinstance(session, str) or not session:
        return
    from agent_factory import api

    if not IS_CODEX:
        try:
            # The brain_runs option reaches hooks only; record it for the chief's CLI.
            api.record_brain_runs()
        except Exception:
            pass
    key = registered_project(api, data.get("cwd"))
    if not key:
        return
    line = api.status_line(key, mark_seen=False) or ""
    text = api.session_refresh_text(key, session, line, claude_workflow=not IS_CODEX)
    if text and line and line in text:
        try:
            api.status_line(key, mark_seen=True)
        except Exception:
            pass
    emit_context("UserPromptSubmit", text)


run(main)
