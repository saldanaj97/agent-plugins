"""The one-line status: what is new since the user last saw it."""
from __future__ import annotations

import datetime

from . import brain_policy, events, lessons, paths
from .projects import registered
from .util import iso_after, locked, now_iso, parse_iso, read_json, write_json


def seen_path():
    return paths.state_dir() / "seen.json"


def last_seen(project=None):
    """When the user last saw the status for this project; falls back to the old global value."""
    s = read_json(seen_path(), {}) or {}
    if project:
        per = s.get("projects")
        if isinstance(per, dict) and per.get(project):
            return per[project]
    return s.get("last_status_shown")


def mark_seen(project=None):
    """Mark one project as seen; with no project, only the global (legacy) value moves."""
    paths.ensure_layout()
    with locked(paths.lock_file()):
        s = read_json(seen_path(), {}) or {}
        now = now_iso()
        if project:
            per = s.get("projects")
            if not isinstance(per, dict):
                per = {}
            per[project] = now
            s["projects"] = per
        else:
            s["last_status_shown"] = now
        write_json(seen_path(), s)


def _plural(n, one, many):
    return f"{n} {one if n == 1 else many}"


def _age(iso):
    dt = parse_iso(iso)
    if dt is None:
        return ""
    days = (datetime.datetime.now(datetime.timezone.utc) - dt).days
    if days < 1:
        return "today"
    return _plural(days, "day", "days")


def status_info(project=None) -> dict:
    proj = project if (project and registered(project)) else None
    seen = last_seen(proj)
    ls = lessons.list_lessons(project=proj)
    learned = [l for l in ls if l["source"] == "inferred" and l["status"] in ("active", "trial")
               and iso_after(l.get("created"), seen)]
    review_total = [l for l in ls if l["status"] == "proposed"]
    review_new = [l for l in review_total if iso_after(l.get("updated"), seen)]
    stamps = [t for t in (parse_iso(l.get("created") or l.get("updated")) for l in review_total) if t]
    oldest = min(stamps).strftime("%Y-%m-%dT%H:%M:%SZ") if stamps else None
    queue_open, queue_new = [], []
    if proj:
        from .queue_items import list_items
        queue_open = list_items(proj)
        queue_new = [i for i in queue_open if iso_after(i.get("created"), seen)]
    blist = [proj] if proj else events.buckets()
    parts = []
    if learned:
        parts.append(_plural(len(learned), "new lesson learned", "new lessons learned"))
    if review_total:
        age = _age(oldest)
        note = (age + ", " if age else "") + "/agent-factory:brain"
        parts.append(_plural(len(review_total), "lesson waits", "lessons wait") + f" for your answer ({note})")
    if queue_new:
        parts.append(_plural(len(queue_new), "new item", "new items") + " in the review queue")
    line = ("agent-factory: " + ", ".join(parts) + ".") if parts else ""
    return {
        "line": line,
        "project": proj,
        "new_lessons": len(learned),
        "proposed_new": len(review_new),
        "proposed_total": len(review_total),
        "proposed_oldest": oldest,
        "queue_open": len(queue_open),
        "queue_new": len(queue_new),
        "pending_events": events.count_pending(blist),
        "last_brain_run": events.last_brain_run(),
        "brain_runs": brain_policy.setting(),
        "last_seen": seen,
    }


def registered_key(project):
    return project if (project and registered(project)) else None


def status_line(project=None, mark=False) -> str:
    line = status_info(project)["line"]
    # Marking with no registered project would move the global fallback and hide every
    # other project's new items, so only a registered project is marked.
    key = registered_key(project)
    if mark and line and key:
        mark_seen(key)
    return line
