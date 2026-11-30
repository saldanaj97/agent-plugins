"""How often the chief starts the brain: the plugin's brain_runs option.

Claude Code exports plugin options to hook processes only (CLAUDE_PLUGIN_OPTION_BRAIN_RUNS).
The SessionStart and UserPromptSubmit hooks record the value in the data dir, so the
`agent-factory` command the chief runs through Bash reads the same setting.
"""
from __future__ import annotations

import datetime
import os

from . import events, paths
from .util import locked, now_iso, parse_iso, read_json, write_json

ENV = "CLAUDE_PLUGIN_OPTION_BRAIN_RUNS"
SETTINGS = ("after_each_report", "when_pending", "daily", "manual")
DEFAULT = "when_pending"
PENDING_MIN = 5
DAILY_HOURS = 24


def _path():
    return paths.state_dir() / "settings.json"


def _valid(value):
    value = (value or "").strip().lower().replace("-", "_").replace(" ", "_")
    return value if value in SETTINGS else None


def recorded():
    return _valid((read_json(_path(), {}) or {}).get("brain_runs"))


def setting() -> str:
    """The option from the hook environment, else the recorded value, else the default.
    A value that isn't one of SETTINGS falls back to the default."""
    raw = os.environ.get(ENV)
    if raw is not None and raw.strip():
        return _valid(raw) or DEFAULT
    return recorded() or DEFAULT


def record() -> str:
    """Write the option to the data dir for the CLI. Hooks call this, and they see the option
    when it is set; with none set they get the default, which clears an older recorded value
    so a reset in /config takes effect. Returns the setting."""
    raw = os.environ.get(ENV)
    value = (_valid(raw) if raw is not None and raw.strip() else None) or DEFAULT
    if recorded() != value:
        paths.ensure_layout()
        with locked(paths.lock_file()):
            s = read_json(_path(), {}) or {}
            s["brain_runs"] = value
            s["brain_runs_recorded"] = now_iso()
            write_json(_path(), s)
    return value


def _hours_since(iso):
    dt = parse_iso(iso)
    if dt is None:
        return None
    return (datetime.datetime.now(datetime.timezone.utc) - dt).total_seconds() / 3600


def due(project=None) -> dict:
    """Whether the brain should run now under the setting, and why, for one project's
    signals (every project's when none is given)."""
    s = setting()
    blist = [events.bucket_name(project)] if project else events.buckets()
    pend = events.pending(blist)
    n = len(pend)
    stated = sum(1 for e in pend if e.get("kind") == "stated_rule_candidate")
    age = _hours_since(events.last_brain_run())
    if s == "manual":
        ok, why = False, "the brain runs only when the user runs /agent-factory:learn"
    elif n == 0:
        ok, why = False, "no signals are waiting"
    elif s == "after_each_report":
        ok, why = True, f"{n} signal{'s' if n != 1 else ''} waiting"
    elif s == "when_pending":
        if stated:
            ok, why = True, f"the user stated {stated} rule{'s' if stated != 1 else ''}"
        elif n >= PENDING_MIN:
            ok, why = True, f"{n} signals waiting (at least {PENDING_MIN})"
        else:
            ok, why = False, f"{n} signal{'s' if n != 1 else ''} waiting, fewer than {PENDING_MIN}"
    else:  # daily
        if age is None or age >= DAILY_HOURS:
            last = "has never run" if age is None else f"last ran {int(age)} hours ago"
            ok, why = True, f"{n} signal{'s' if n != 1 else ''} waiting and the brain {last}"
        else:
            ok, why = False, f"the brain ran {int(age)} hours ago; it runs at most once in {DAILY_HOURS} hours"
    return {"setting": s, "due": ok, "reason": why, "pending": n, "stated_rules": stated,
            "hours_since_last_run": None if age is None else round(age, 1)}


def due_line(project=None) -> str:
    d = due(project)
    return f"{'due' if d['due'] else 'not due'}: {d['reason']} (brain_runs: {d['setting']})"
