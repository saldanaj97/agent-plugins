#!/usr/bin/env python3
"""PostToolUse hook (AskUserQuestion): keep the user's answers to quiz questions.

`rkb record` grades a round from these captured answers, not from what the agent reports.
Only questions whose header starts with "Quiz" are kept. Never blocks.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"))


def _answers(payload):
    ti = payload.get("tool_input") or {}
    if isinstance(ti.get("answers"), dict) and ti["answers"]:
        return ti["answers"]
    tr = payload.get("tool_response")
    if isinstance(tr, dict):
        for k in ("answers", "userAnswers"):
            if isinstance(tr.get(k), dict) and tr[k]:
                return tr[k]
    return {}


def main():
    try:
        payload = json.loads(sys.stdin.read())
        ti = payload.get("tool_input") or {}
        qs = [q for q in ti.get("questions") or [] if isinstance(q, dict)
              and str(q.get("header", "")).lower().startswith("quiz")]
        if not qs:
            return 0
        from rkb import store

        answers = _answers(payload)
        wanted = {q.get("question") for q in qs}
        tr = payload.get("tool_response")
        store.log_answers({
            "session_id": payload.get("session_id"),
            "cwd": payload.get("cwd"),
            "questions": [{"question": q.get("question"), "header": q.get("header"),
                           "options": [o.get("label") for o in q.get("options") or [] if isinstance(o, dict)]}
                          for q in qs],
            "answers": {k: v for k, v in answers.items() if k in wanted},
            "response_keys": sorted(tr.keys()) if isinstance(tr, dict) else type(tr).__name__,
        })
    except Exception as e:  # never block the session over logging
        print(f"repo-knowledge-builder: could not log quiz answers: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
