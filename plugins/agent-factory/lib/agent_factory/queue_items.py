"""The review queue: drafts and items for the user, D/projects/<key>/queue/<id>.md."""
from __future__ import annotations

import datetime
import secrets

from . import paths
from .projects import registered
from .util import AFError, locked, now_iso, read_doc, write_doc

KINDS = ("idea", "draft", "review", "incident", "note")
FIELDS = ("id", "title", "kind", "status", "created")


def _need(project):
    if not project:
        raise AFError("no project here; run inside a registered project or pass --project")
    paths.check_key(project)
    if not registered(project):
        raise AFError(f"project {project} is not registered; run: agent-factory project init")


def add_item(project, title, kind="note", body="") -> str:
    _need(project)
    title = " ".join((title or "").split())
    if not title:
        raise AFError("a queue item needs a title")
    if kind not in KINDS:
        raise AFError(f"kind must be one of {', '.join(KINDS)}")
    d = paths.queue_dir(project)
    d.mkdir(parents=True, exist_ok=True)
    with locked(paths.lock_file()):
        day = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
        while True:
            qid = f"q-{day}-{secrets.token_hex(3)}"
            if not (d / (qid + ".md")).exists():
                break
        meta = {"id": qid, "title": title, "kind": kind, "status": "open", "created": now_iso()}
        write_doc(d / (qid + ".md"), meta, body or "")
    return qid


def _load(path):
    meta, body = read_doc(path)
    item = {k: meta.get(k) for k in FIELDS}
    for k, v in meta.items():
        item.setdefault(k, v)
    item["body"] = body.strip("\n")
    item["path"] = str(path)
    return item


def list_items(project, include_done=False):
    _need(project)
    out = []
    for f in sorted(paths.queue_dir(project).glob("*.md")):
        try:
            item = _load(f)
        except OSError:
            continue
        if include_done or item.get("status") != "done":
            out.append(item)
    out.sort(key=lambda i: str(i.get("created") or ""))
    return out


def _find(project, qid):
    _need(project)
    p = paths.queue_dir(project) / (qid + ".md")
    if not qid or "/" in qid or not p.is_file():
        raise AFError(f"no queue item {qid} in {project}")
    return p


def show_item(project, qid):
    return _load(_find(project, qid))


def done_item(project, qid):
    with locked(paths.lock_file()):
        p = _find(project, qid)
        meta, body = read_doc(p)
        meta["status"] = "done"
        write_doc(p, meta, body)
    return _load(p)


def age_label(created, now=None) -> str:
    """How long ago an item was created, as 45m, 5h or 8d; "?" when the date can't be read."""
    try:
        t = datetime.datetime.strptime(str(created), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return "?"
    secs = int(((now or datetime.datetime.now(datetime.timezone.utc)) - t).total_seconds())
    if secs < 3600:
        return f"{max(secs, 0) // 60}m"
    if secs < 86400:
        return f"{secs // 3600}h"
    return f"{secs // 86400}d"
