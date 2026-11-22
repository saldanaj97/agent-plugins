"""`agent-factory vcs sync`: read each opted-in project's version control history and record
what is new as signals for the brain. What it reads depends on the project's vcs settings
(projects.VCS_LEVELS); a project left at "off" is never read."""
from __future__ import annotations

from . import projects


def _targets(keys):
    out = []
    for key in keys:
        data = projects.load_project(key) if projects.registered(key) else None
        if isinstance(data, dict):
            out.append(data)
    return out


def sync(keys, fetch=False):
    """keys: the project keys to read. Returns (lines, failed)."""
    from . import prs, repo_activity, vcs_local

    lines, failed = [], False
    for p in _targets(keys):
        key = p["key"]
        v = projects.vcs_settings(p)
        if v["level"] == "off":
            lines.append(f"{key}: version control learning is off "
                         f"(turn it on with: agent-factory project set vcs.level=<local|factory-prs|all>)")
            continue
        steps = [("local", lambda: vcs_local.sync(p, fetch=fetch))]
        if projects.vcs_allows(p, "factory-prs"):
            steps.append(("factory-prs", lambda: prs.sync(project=key)))
        if projects.vcs_allows(p, "all"):
            steps.append(("all", lambda: repo_activity.sync(p)))
        for tier, run in steps:
            try:
                got, bad = run()
            except Exception as e:  # one tier's failure must not stop the others
                got, bad = [f"failed: {e}"], True
            failed = failed or bad
            lines.extend(f"{key} [{tier}] {line}" for line in got)
    if not lines:
        lines.append("No registered projects to read.")
    return lines, failed
