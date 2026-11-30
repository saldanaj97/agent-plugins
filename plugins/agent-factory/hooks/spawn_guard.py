#!/usr/bin/env python3
"""PreToolUse (Agent): start factory agents as subagents, never as teammates.

With agent teams on (CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1), an Agent call that passes
a `name` starts a teammate instead of a subagent. A factory role started that way gets
no SubagentStart or SubagentStop hooks, so no learned preferences, no recorded report
and no guard. This hook refuses an Agent call for an agent-factory: type that passes a
name, with a reason that tells Claude to call again without one. It never rewrites the
call. Any failure lets the call through: the hook must not break a session.
"""
import sys

sys.dont_write_bytecode = True  # keep the plugin folder free of __pycache__

from _common import read_input

PREFIX = "agent-factory:"


def main():
    data = read_input()
    if (data.get("tool_name") or "") not in ("Agent", "Task"):
        return
    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    kind = tool_input.get("subagent_type")
    name = tool_input.get("name")
    if isinstance(kind, str) and kind.startswith(PREFIX) and isinstance(name, str) and name.strip():
        sys.stderr.write(
            "Start factory agents without a name: a named agent starts as a teammate when agent teams "
            "are on, and then it gets no learned preferences and its report isn't recorded. Call Agent "
            "again with the same arguments minus `name`, keep the agent ID it returns, and reach the "
            "agent later with SendMessage to that ID.\n")
        sys.exit(2)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except BaseException as exc:  # a broken hook must not break the session
        try:
            sys.stderr.write("agent-factory spawn guard error: %s\n" % (exc,))
        except Exception:
            pass
    sys.exit(0)
