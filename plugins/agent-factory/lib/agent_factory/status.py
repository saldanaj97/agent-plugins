"""The one-line status: what is new since the user last saw it."""
from __future__ import annotations

from . import events, lessons, paths
from .projects import registered
from .util import iso_after, locked, now_iso, read_json, write_json


def seen_path():
    return paths.state_dir() / "seen.json"


def last_seen():
    s = read_json(seen_path(), {}) or {}
    return s.get("last_status_shown")


def mark_seen():
    paths.ensure_layout()
    with locked(paths.lock_file()):
        s = read_json(seen_path(), {}) or {}
        s["last_status_shown"] = now_iso()
        write_json(seen_path(), s)


def _plural(n, one, many):
    return f"{n} {one if n == 1 else many}"


def status_info(project=None) -> dict:
    seen = last_seen()
    proj = project if (project and registered(project)) else None
    ls = lessons.list_lessons(project=proj)
    learned = [l for l in ls if l["source"] == "inferred" and l["status"] in ("active", "trial")
               and iso_after(l.get("created"), seen)]
    review_new = [l for l in ls if l["status"] == "proposed" and iso_after(l.get("updated"), seen)]
    review_total = [l for l in ls if l["status"] == "proposed"]
    queue_open, queue_new = [], []
    if proj:
        from .queue_items import list_items
        queue_open = list_items(proj)
        queue_new = [i for i in queue_open if iso_after(i.get("created"), seen)]
    blist = [proj] if proj else events.buckets()
    parts = []
    if learned:
        parts.append(_plural(len(learned), "new lesson learned", "new lessons learned"))
    if review_new:
        parts.append(_plural(len(review_new), "lesson awaits", "lessons await") + " your review (/agent-factory:brain)")
    if queue_new:
        parts.append(_plural(len(queue_new), "new item", "new items") + " in the review queue")
    line = ("agent-factory: " + ", ".join(parts) + ".") if parts else ""
    return {
        "line": line,
        "project": proj,
        "new_lessons": len(learned),
        "proposed_new": len(review_new),
        "proposed_total": len(review_total),
        "queue_open": len(queue_open),
        "queue_new": len(queue_new),
        "pending_events": events.count_pending(blist),
        "last_brain_run": events.last_brain_run(),
        "last_seen": seen,
    }


def status_line(project=None, mark=False) -> str:
    line = status_info(project)["line"]
    if mark and line:
        mark_seen()
    return line
