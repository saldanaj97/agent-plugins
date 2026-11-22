"""What the factory handed back and what of it merged, per project, so version control signals
can tell the factory's commits from the user's (both use the same git identity).

Two marks identify factory work:
- the commit trailer TRAILER ("Agent-Factory-Role: <role>"), which the implementer and lead-eng
  add to every commit they make;
- handbacks: the branch head each time the factory hands work back (lead-eng runs
  `agent-factory vcs handback`, and `prs track` records the pull request's head). Every commit up
  to a handback's sha is the factory's; commits after the latest one on that branch are not.

The store also holds each scanner's cursor, so a sync reads only what is new.
Store: <data dir>/state/factory_work.json
  {"projects": {key: {"handbacks": [...], "merges": [...], "cursors": {name: value}}}}"""
from __future__ import annotations

from . import paths
from .util import AFError, locked, now_iso, read_json, write_json

TRAILER = "Agent-Factory-Role"
MAX_HANDBACKS = 500  # per project; the oldest go first
MAX_MERGES = 500


def store_path():
    return paths.state_dir() / "factory_work.json"


def _load():
    s = read_json(store_path(), {}) or {}
    if not isinstance(s.get("projects"), dict):
        s["projects"] = {}
    return s


def _proj(s, project):
    key = paths.check_key(project)
    p = s["projects"].setdefault(key, {})
    for k, d in (("handbacks", []), ("merges", []), ("cursors", {})):
        if not isinstance(p.get(k), type(d)):
            p[k] = d
    return p


def _update(project, fn):
    paths.ensure_layout()
    with locked(paths.lock_file()):
        s = _load()
        out = fn(_proj(s, project))
        write_json(store_path(), s)
    return out


def record_handback(project, branch, sha, pr=None, role=None) -> dict:
    """Record that the factory handed back branch at sha (optionally as pull request URL pr).
    Recording the same branch and sha again is a no-op that returns the existing entry."""
    if not branch or not sha:
        raise AFError("a handback needs a branch and a commit sha")

    def fn(p):
        for h in p["handbacks"]:
            if h.get("branch") == branch and h.get("sha") == sha:
                if pr and not h.get("pr"):
                    h["pr"] = pr
                return h
        h = {"branch": branch, "sha": sha, "pr": pr, "role": role, "ts": now_iso()}
        p["handbacks"].append(h)
        del p["handbacks"][:-MAX_HANDBACKS]
        return h
    return _update(project, fn)


def record_merge(project, pr, merge_sha, head_sha=None, base=None, merged_at=None) -> dict:
    """Record that factory work merged: pull request URL pr (or a branch name for local merges)."""
    if not pr or not merge_sha:
        raise AFError("a merge needs a pull request or branch and a merge commit sha")

    def fn(p):
        for m in p["merges"]:
            if m.get("pr") == pr:
                m.update({"merge_sha": merge_sha, "head_sha": head_sha or m.get("head_sha"),
                          "base": base or m.get("base"), "merged_at": merged_at or m.get("merged_at")})
                return m
        m = {"pr": pr, "merge_sha": merge_sha, "head_sha": head_sha, "base": base,
             "merged_at": merged_at or now_iso()}
        p["merges"].append(m)
        del p["merges"][:-MAX_MERGES]
        return m
    return _update(project, fn)


def handbacks(project, branch=None, pr=None) -> list:
    """Handbacks oldest first, filtered by branch and/or pull request URL when given."""
    p = _load()["projects"].get(project) or {}
    out = [h for h in p.get("handbacks") or [] if isinstance(h, dict)]
    if branch:
        out = [h for h in out if h.get("branch") == branch]
    if pr:
        out = [h for h in out if h.get("pr") == pr]
    return out


def latest_handback(project, branch=None, pr=None):
    hs = handbacks(project, branch=branch, pr=pr)
    return hs[-1] if hs else None


def merges(project) -> list:
    p = _load()["projects"].get(project) or {}
    return [m for m in p.get("merges") or [] if isinstance(m, dict)]


def handback_shas(project) -> set:
    return {h["sha"] for h in handbacks(project) if h.get("sha")}


def get_cursor(project, name, default=None):
    p = _load()["projects"].get(project) or {}
    return (p.get("cursors") or {}).get(name, default)


def set_cursor(project, name, value) -> None:
    def fn(p):
        p["cursors"][name] = value
    _update(project, fn)
