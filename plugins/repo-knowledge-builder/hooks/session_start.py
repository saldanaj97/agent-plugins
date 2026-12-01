#!/usr/bin/env python3
"""SessionStart hook: pass user options to rkb, remember where rkb lives, and tell the agent
when the session's repo has the PR quiz gate on. Never blocks."""
import json
import os
import shlex
import sys

ROOT = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "lib"))

OPTIONS = ("default_enabled", "records_dir", "notion_data_source")


def main():
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        payload = {}
    try:
        from rkb import config, gitx, store

        env_file = os.environ.get("CLAUDE_ENV_FILE")
        if env_file:
            with open(env_file, "a", encoding="utf-8") as f:
                for k in OPTIONS:
                    v = os.environ.get(f"CLAUDE_PLUGIN_OPTION_{k.upper()}")
                    if v:
                        f.write(f"export RKB_{k.upper()}={shlex.quote(v)}\n")
        d = config.data_dir()
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "cli-path"), "w", encoding="utf-8") as f:
            f.write(os.path.realpath(os.path.join(ROOT, "bin", "rkb")) + "\n")
        cwd = payload.get("cwd") or os.getcwd()
        root = gitx.toplevel(cwd)
        if not root:
            return 0
        rc = config.load(root)
        store.register_repo(root, rc.enabled)
        if rc.enabled:
            q = rc["quiz"]
            msg = (f"This repo has the PR quiz gate on ({', '.join(rc['triggers'])}). When a gated command is "
                   f"blocked, run the `{config.PLUGIN_NAME}:quiz` skill: {q['questions']} questions, "
                   f"{q['answer_mode'].replace('_', ' ')}, pass {q['pass_mark']}/{q['questions']}. "
                   f"Only the user can bypass it (/{config.PLUGIN_NAME}:bypass).")
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": msg}}))
    except Exception as e:
        print(f"repo-knowledge-builder: session start: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
