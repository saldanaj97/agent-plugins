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
FENCED = re.compile(r"```[\s\S]*?(```|$)")
QUOTED = re.compile(r"^\s*>.*$", re.MULTILINE)
SYNTHETIC = re.compile(r"\s*<(task-notification|scheduled-prompt|agent-message|cross-session-message|system-reminder)\b")
# A phrase that marks a rule for future work. Enough on its own.
STANDING = re.compile(
    r"\b(from now on|going forward|from here on|in the future|by default|as a rule|"
    r"i prefer|i'?d prefer|i'?d rather|remember to|please avoid)\b"
    # "every time you open a PR", not "every time I run it" or "whenever you're ready".
    r"|\b(every time|each time|whenever)\s+you\b(?!['’]re)",
    re.IGNORECASE,
)
# "Always" and "never" as an instruction, at the start of a clause or after you/we/please/should:
# "never force push", "from now on, always add". Not "it always fails" or "never mind".
ALWAYS_NEVER = re.compile(
    r"(?:^\s*|[,;:(]\s*|\b(?:please|you|we|and|but|so|should|must|to)\s+)(always|never)\b(?!\s+mind)",
    re.IGNORECASE,
)
# A prohibition counts only in its general form: "stop adding emojis", "don't use semicolons".
# "Stop when done", "don't worry", "don't push." and "don't change that file" are about the task at hand.
PROHIBITION = re.compile(
    r"\b(stop|quit)\s+\w+ing\b|\b(don[’']?t|do not)\s+(?!worry|know|think|see|have|need|mind|forget)\w+\s+\w+",
    re.IGNORECASE,
)
TASK_BOUND = re.compile(
    r"\b(this|that|these|those|here|yet|now|today|tonight|anymore|this time|for now)\b", re.IGNORECASE
)


def is_rule(sentence):
    if STANDING.search(sentence) or ALWAYS_NEVER.search(sentence):
        return True
    return bool(PROHIBITION.search(sentence)) and not TASK_BOUND.search(sentence)


def rule_sentences(prompt):
    """Sentences of the user's own words (pasted, fenced and quoted text removed) that read like a standing rule."""
    own = QUOTED.sub(" ", FENCED.sub(" ", PASTED.sub(" ", prompt)))
    sentences = re.split(r"(?<=[.!?])\s+|\n+", own)
    return [s.strip() for s in sentences if s.strip() and is_rule(s)]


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
