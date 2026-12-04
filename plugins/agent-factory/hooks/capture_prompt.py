#!/usr/bin/env python3
"""UserPromptSubmit: record the user's prompt as a signal, in registered projects only.

Main session only. A prompt that reads like a standing rule is also recorded as a
stated_rule_candidate for the brain to weigh, and the session is told to start the brain now,
so the rule becomes a lesson (or a question for the user) within this session.
"""
import sys

sys.dont_write_bytecode = True  # keep the plugin folder free of __pycache__

import re

from _common import IS_CODEX, emit_context, factory_role, read_input, registered_project, run

PASTED = re.compile(r"<pasted_content id=\"[^\"]*\">[\s\S]*?</pasted_content id=\"[^\"]*\">")
FENCED = re.compile(r"```[\s\S]*?(```|$)")
QUOTED = re.compile(r"^\s*>.*$", re.MULTILINE)
# Harness wrappers: turns the harness or another party wrote, not the user. relay and wake
# carry a coordinator's or a channel member's message.
SYNTHETIC = re.compile(
    r"<(task-notification|scheduled-prompt|agent-message|cross-session-message|system-reminder|"
    r"relay|wake)\b",
    re.IGNORECASE,
)
# The record of a local slash command (/clear and the like) can come in front of what the user
# typed. It is removed, and the user's own text after it is kept.
LOCAL_COMMAND = re.compile(
    r"\s*<(local-command-caveat|local-command-stdout|local-command-stderr|command-name|command-message|command-args)>"
    r"[\s\S]*?</\1>",
    re.IGNORECASE,
)
# Attachments the client puts in front of a prompt: @/path/file.png or @"/path with spaces/file.png".
ATTACHMENTS = re.compile(r"\s*(?:@(?:\"[^\"]*\"|\S+)\s*)*")
# A note a side agent offers the user; it is the agent's text, not the user's.
SIDE_NOTE = re.compile(r"\s*Here is a note offered by a side agent:", re.IGNORECASE)
# A phrase that marks a rule for future work. Enough on its own.
STANDING = re.compile(
    r"\b(from now on|going forward|from here on|in the future|by default|as a rule|"
    r"i prefer|i'?d prefer|i'?d rather|remember to|please avoid)\b"
    # "every time you open a PR", not "every time I run it" or "whenever you're ready".
    r"|\b(every time|each time|whenever)\s+you\b(?!['’]re)"
    r"|\b(don[’']?t|do not)\s+ever\b",
    re.IGNORECASE,
)
# "lets avoid ci on github actions", "make sure to run /prune-tests after writing tests",
# "lets make sure we are using virtual environments". Rules for how to work, kept apart from
# task instructions by NARROW_TASK_BOUND ("make sure that you figure out this" is about one job).
SOFT_RULE = re.compile(
    r"\b(let[’']?s|lets|we should|we['’]?ll want to)\s+(avoid|not\s+use|stay away from)\b"
    r"|\bmake sure\s+(to\s+\w+|that\s+(we|you|i|all|every|each)\b|we\b|you\b)",
    re.IGNORECASE,
)
NARROW_TASK_BOUND = re.compile(r"\b(this|these|those|here|yet|today|tonight|right now|this time)\b", re.IGNORECASE)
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


BRAIN_NOW = (
    "The user's prompt states a standing rule; the agent-factory recorded it. Follow it for the rest of "
    "this session. When you are between steps, start the agent-factory:brain subagent in the background "
    "with the prompt \"Consolidate pending signals.\" so it becomes a lesson. Don't ask the user first, "
    "don't wait for it, and don't start a second one while one runs."
)


def is_rule(sentence):
    if STANDING.search(sentence) or ALWAYS_NEVER.search(sentence):
        return True
    if SOFT_RULE.search(sentence) and not NARROW_TASK_BOUND.search(sentence):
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
    # The client may put @file attachments in front of the text, so look past them.
    while True:
        m = LOCAL_COMMAND.match(prompt)
        if not m:
            break
        prompt = prompt[m.end():]
    if not prompt.strip():
        return
    body = prompt[ATTACHMENTS.match(prompt).end():]
    if SYNTHETIC.match(body) or SIDE_NOTE.match(body):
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
        # Turn it into a lesson now, not at the next session's start, so a rule that needs the
        # user's yes is asked about while they still remember saying it.
        context = "The user's prompt states a standing rule. Follow it in this session."
        emit_context("UserPromptSubmit", context if IS_CODEX else BRAIN_NOW)


run(main)
