"""Shared helpers for the agent-factory hooks.

Each hook runs as `python3 ${CLAUDE_PLUGIN_ROOT}/hooks/<name>.py`, so this file's
folder is on sys.path. It puts the plugin's lib/ on sys.path so hooks can use
agent_factory.api, reads the hook input, and keeps a broken hook from ever
failing a session.
"""
import json
import os
import sys

IS_CODEX = os.environ.get("AGENT_FACTORY_RUNTIME") == "codex"
ROOT_ENV = "PLUGIN_ROOT" if IS_CODEX else "CLAUDE_PLUGIN_ROOT"
PLUGIN_ROOT = os.environ.get(ROOT_ENV) or os.path.dirname(
    os.path.dirname(os.path.realpath(__file__))
)
LIB = os.path.join(PLUGIN_ROOT, "lib")
if LIB not in sys.path:
    sys.path.insert(0, LIB)

AGENT_PREFIX = "agent-factory:"


def read_input():
    """The hook's JSON input as a dict; {} when stdin is empty or not JSON."""
    try:
        data = json.load(sys.stdin)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def factory_role(data):
    """The bare role name when the hook fired inside a factory agent, else None."""
    agent_type = data.get("agent_type") or ""
    if isinstance(agent_type, str) and agent_type.startswith(AGENT_PREFIX):
        return agent_type[len(AGENT_PREFIX):] or None
    return None


def registered_project(api, cwd):
    """The project key for cwd when that project is registered, else None."""
    if not cwd:
        return None
    key = api.project_key(cwd)
    if key and api.project_registered(key):
        return key
    return None


def emit_context(event, text):
    """Print hookSpecificOutput JSON that adds text to the session context."""
    if text:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}))


def run(main):
    """Run a non-blocking hook: whatever goes wrong, exit 0 so the session goes on."""
    try:
        main()
    except SystemExit:
        raise
    except BaseException as exc:  # never fail a session
        try:
            sys.stderr.write("agent-factory hook: %s\n" % (exc,))
        except Exception:
            pass
    sys.exit(0)
