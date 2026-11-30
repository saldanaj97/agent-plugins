#!/usr/bin/env python3
"""PreToolUse hook (Bash, Write, Edit, MultiEdit, NotebookEdit).

Exit 2 blocks the call and shows stderr to the agent. In a repo with the gate on, any error
while checking a command that looks gated blocks too (fail closed); everything else exits 0.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"))

LOOKS_GATED = re.compile(r"gh.*\b(pr|stack)\b.*\b(merge|create|new)\b", re.S)


def deny(msg):
    print(msg, file=sys.stderr)
    sys.exit(2)


def main():
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw)
    except ValueError:
        if LOOKS_GATED.search(raw):
            deny("PR quiz gate: could not parse the hook input, so a possible gh pr merge/create is blocked.")
        return 0
    tool = payload.get("tool_name") or ""
    ti = payload.get("tool_input") or {}
    cmd = str(ti.get("command") or "") if tool == "Bash" else ""
    try:
        from rkb import gate, guard

        reason = guard.check(tool, ti)
        if reason:
            deny(reason)
        if tool != "Bash" or "gh" not in cmd:
            return 0
        cwd = payload.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
        try:
            gate.check_command(cmd, cwd)
        except gate.Blocked as b:
            try:
                gate.record_block(b)
            except Exception:
                pass
            msg = str(b)
            if not b.targets:
                msg += ("\nIf this should go through anyway, only the user can skip the quiz: "
                        "/repo-knowledge-builder:bypass <PR number or sha> <repo path>. Never work around it yourself.")
            deny(msg)
        return 0
    except SystemExit:
        raise
    except Exception as e:  # fail closed for anything that looks gated
        if LOOKS_GATED.search(cmd):
            deny(f"PR quiz gate error ({type(e).__name__}: {e}). The command is blocked to be safe; "
                 "run `rkb status` in the repo to see what is wrong.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
