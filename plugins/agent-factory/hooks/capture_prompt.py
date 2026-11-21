#!/usr/bin/env python3
"""UserPromptSubmit: record the user's prompt as a signal, in registered projects only.

Main session only. A prompt that reads like a standing rule is also recorded as a
stated_rule_candidate for the brain to weigh.
"""
import sys

sys.dont_write_bytecode = True  # keep the plugin folder free of __pycache__

import re

from _common import factory_role, read_input, registered_project, run

PASTED = re.compile(r"<pasted_content id=\"[^\"]*\">[\s\S]*?</pasted_content id=\"[^\"]*\">")
SYNTHETIC = re.compile(r"\s*<(task-notification|scheduled-prompt|agent-message|cross-session-message|system-reminder)\b")
RULE = re.compile(
    r"\b(always|never|don[’']?t|do not|stop|from now on|going forward|in the future|"
    r"i prefer|i'?d prefer|i'?d rather|i want you to|make sure to|make sure you|remember to|please avoid)\b",
    re.IGNORECASE,
)


def rule_sentences(prompt):
    """Sentences of the user's own words (pasted text removed) that read like a standing rule."""
    own = PASTED.sub(" ", prompt)
    sentences = re.split(r"(?<=[.!?])\s+|\n+", own)
    return [s.strip() for s in sentences if s.strip() and RULE.search(s)]


def main():
    data = read_input()
    if factory_role(data):
        return
    prompt = data.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return
    # Harness-generated turns (background task notices, scheduled prompts, messages from
    # other sessions) are not the user's words.
    if SYNTHETIC.match(prompt):
        return
    from agent_factory import api

    key = registered_project(api, data.get("cwd"))
    if not key:
        return
    session = data.get("session_id")
    api.add_event("prompt", prompt, project=key, session_id=session)
    # /agent-factory:remember records the rule itself.
    if prompt.lstrip().startswith("/agent-factory:"):
        return
    matched = rule_sentences(prompt)
    if matched:
        api.add_event(
            "stated_rule_candidate",
            "\n".join(matched),
            project=key,
            session_id=session,
            meta={"prompt_excerpt": prompt[:500]},
        )


run(main)
