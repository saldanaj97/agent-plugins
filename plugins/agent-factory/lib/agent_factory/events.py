"""Raw signals: append-only JSONL per bucket and month, plus the brain's cursor.

A project's bucket is <project folder>/signals/; the user's (_user) is <data dir>/events/_user/."""
from __future__ import annotations

import datetime
import fcntl
import json
import os
import secrets
import time
from pathlib import Path

from . import paths
from .util import AFError, locked, now_iso, read_json, write_json

KINDS = (
    "prompt", "stated_rule_candidate", "subagent_report", "permission_denied",
    "tool_denied", "pr_outcome", "lesson_feedback", "note",
)
MAX_TEXT = 4000


def bucket_name(project) -> str:
    if not project or project == paths.USER_BUCKET:
        return paths.USER_BUCKET
    return paths.check_key(project)


def add_event(kind, text, project=None, session_id=None, agent_type=None, meta=None) -> str:
    if kind not in KINDS:
        raise AFError(f"event kind must be one of {', '.join(KINDS)}")
    if meta is None:
        meta = {}
    if not isinstance(meta, dict):
        raise AFError("event meta must be a JSON object")
    bucket = bucket_name(project)
    ms = int(time.time() * 1000)
    eid = f"e-{ms}-{secrets.token_hex(2)}"
    ts = datetime.datetime.fromtimestamp(ms / 1000, datetime.timezone.utc)
    event = {
        "id": eid,
        "ts": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "kind": kind,
        "project": None if bucket == paths.USER_BUCKET else bucket,
        "session_id": session_id or None,
        "agent_type": agent_type or None,
        "text": ("" if text is None else str(text))[:MAX_TEXT],
        "meta": meta,
    }
    line = json.dumps(event, ensure_ascii=False) + "\n"
    paths.ensure_layout()
    d = paths.bucket_dir(bucket)
    d.mkdir(parents=True, exist_ok=True)
    path = d / (ts.strftime("%Y-%m") + ".jsonl")
    with open(path, "a", encoding="utf-8") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    return eid


def buckets():
    """The user's bucket and every registered project's, where they hold signals."""
    out = [paths.USER_BUCKET] if (paths.events_dir() / paths.USER_BUCKET).is_dir() else []
    for key in sorted(paths.load_registry()):
        d = paths.project_dir_or_none(key)
        if d is not None and (d / "signals").is_dir():
            out.append(key)
    return out


def read_bucket(bucket: str):
    out = []
    if bucket == paths.USER_BUCKET:
        d = paths.bucket_dir(bucket)
    else:
        d = paths.project_dir_or_none(bucket)
        d = d / "signals" if d is not None else None
    if d is None or not d.is_dir():
        return out
    for f in sorted(d.glob("*.jsonl")):
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict) and e.get("id"):
                    out.append(e)
    return out


def _ms(eid) -> int:
    try:
        return int(str(eid).split("-")[1])
    except (IndexError, ValueError):
        return 0


def state_path() -> Path:
    return paths.state_dir() / "brain.json"


def load_state() -> dict:
    s = read_json(state_path(), {}) or {}
    if not isinstance(s.get("cursor"), dict):
        s["cursor"] = {}
    s.setdefault("last_run", None)
    return s


def _after_cursor(events, cursor):
    if not cursor:
        return events
    for i, e in enumerate(events):
        if e.get("id") == cursor:
            return events[i + 1:]
    cm = _ms(cursor)
    return [e for e in events if _ms(e.get("id")) > cm]


def pending(bucket_list, limit=None):
    """Events after the brain's cursor, oldest first, across the given buckets."""
    cursor = load_state()["cursor"]
    out = []
    for b in bucket_list:
        out += _after_cursor(read_bucket(b), cursor.get(b))
    out.sort(key=lambda e: (_ms(e.get("id")), e.get("id")))
    if limit is not None and limit >= 0:
        out = out[:limit]
    return out


def count_pending(bucket_list) -> int:
    return len(pending(bucket_list))


def mark_done(upto: str, project=None):
    """Move the cursor of the bucket holding upto to it. Returns (bucket, moved, remaining)."""
    cands = [bucket_name(project)] if project else buckets()
    for b in cands:
        evs = read_bucket(b)
        ids = [e.get("id") for e in evs]
        if upto not in ids:
            continue
        paths.ensure_layout()
        with locked(paths.lock_file()):
            s = load_state()
            cur = s["cursor"].get(b)
            moved = True
            if cur in ids and ids.index(cur) > ids.index(upto):
                moved = False
            elif cur and cur not in ids and _ms(cur) > _ms(upto):
                moved = False
            if moved:
                s["cursor"][b] = upto
            s["last_run"] = now_iso()
            write_json(state_path(), s)
        return b, moved, count_pending([b])
    where = f"project {project}" if project else "any project"
    raise AFError(f"no event {upto} in {where}")


def last_brain_run():
    return load_state().get("last_run")
