#!/usr/bin/env python3
"""SubagentStart (^agent-factory:): inject the learned preferences for the role.

The text never names the role: a role ignores lines addressed to it by name.
"""
import sys

sys.dont_write_bytecode = True  # keep the plugin folder free of __pycache__

from _common import emit_context, factory_role, read_input, registered_project, run


def main():
    data = read_input()
    role = factory_role(data)
    if not role:
        return
    from agent_factory import api

    key = registered_project(api, data.get("cwd"))
    emit_context("SubagentStart", api.context_text(role, key))


run(main)
