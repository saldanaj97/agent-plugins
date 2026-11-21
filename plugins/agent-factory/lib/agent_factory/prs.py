"""Tracks the pull requests the factory opened and records the user's decisions on them.

Only gh api is used (never gh pr). Comments carrying the factory marker are the factory's own
and are skipped: agents post as the same GitHub user as the user."""
from __future__ import annotations

import json
import re
import subprocess

from . import events, paths
from .projects import project_for_repo_slug, registered, slugify
from .util import AFError, locked, now_iso, read_json, write_json

MARKER = "<!-- agent-factory -->"
MAX_CHARS = 1500
URL_RE = re.compile(r"^https://github\.com/([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+)/pull/(\d+)/?$")


def store_path():
    return paths.state_dir() / "prs.json"


def _load():
    s = read_json(store_path(), {}) or {}
    if not isinstance(s.get("tracked"), dict):
        s["tracked"] = {}
    return s


def parse_url(url: str):
    u = re.split(r"[?#]", url.strip())[0].rstrip("/")
    u = re.sub(r"/(files|commits|checks)$", "", u)
    m = URL_RE.match(u)
    if not m:
        raise AFError(f"not a pull request URL: {url}")
    return m.group(1), m.group(2), int(m.group(3)), u


def _gh(args, paginate=False):
    cmd = ["gh", "api"] + (["--paginate"] if paginate else []) + list(args)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)
    except FileNotFoundError:
        raise AFError("gh is not installed; the prs commands need the GitHub CLI")
    except subprocess.SubprocessError as e:
        raise AFError(f"gh api failed: {e}")
    if r.returncode != 0:
        raise AFError(f"gh api {' '.join(args[:1])} failed: {r.stderr.strip()[:300]}")
    return r.stdout


def track(url: str, project=None) -> str:
    owner, name, number, clean = parse_url(url)
    tkey = f"{owner}/{name}#{number}"
    # The project whose remote is this repo wins; else the project the command ran in.
    project = project_for_repo_slug(slugify(f"{owner}-{name}")) or (project if registered(project) else None)
    paths.ensure_layout()
    with locked(paths.lock_file()):
        s = _load()
        if tkey in s["tracked"]:
            return f"already tracked: {clean}"
        s["tracked"][tkey] = {"url": clean, "project": project, "since": now_iso(), "tracked": now_iso()}
        write_json(store_path(), s)
    return f"tracking: {clean}"


def tracked():
    return _load()["tracked"]


def _comments(path, time_field):
    jq = '.[] | {t: .%s, u: .user.login, b: (.body // "")} | @json' % time_field
    out = []
    for line in _gh([path, "--jq", jq], paginate=True).splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            c = json.loads(line)
            if isinstance(c, str):
                c = json.loads(c)
        except ValueError:
            continue
        if isinstance(c, dict) and c.get("t"):
            out.append(c)
    return out


def sync():
    """Returns (lines, failed). Records one pr_outcome event per decision."""
    s = _load()
    items = dict(s["tracked"])
    if not items:
        return ["No pull requests tracked."], False
    try:
        me = _gh(["user", "--jq", ".login"]).strip()
    except AFError:
        me = ""
    lines, failed, updates, removed = [], False, {}, []
    for tkey, entry in sorted(items.items()):
        owner_repo, _, number = tkey.partition("#")
        api = f"repos/{owner_repo}"
        try:
            pr = json.loads(_gh([f"{api}/pulls/{number}"]))
            allc = (_comments(f"{api}/issues/{number}/comments", "created_at")
                    + _comments(f"{api}/pulls/{number}/reviews", "submitted_at")
                    + _comments(f"{api}/pulls/{number}/comments", "created_at"))
        except (AFError, ValueError):
            lines.append(f"PR {number} {owner_repo}: could not read it from GitHub, so it stays tracked")
            failed = True
            continue
        who = me or (pr.get("user") or {}).get("login") or ""
        since = entry.get("since") or ""
        mine = sorted(
            (c for c in allc
             if c.get("u") == who and c["t"] > since and MARKER not in (c.get("b") or "")
             and (c.get("b") or "").strip()),
            key=lambda c: c["t"],
        )
        words = " / ".join(" ".join(c["b"].split()) for c in mine)[:MAX_CHARS]
        if pr.get("merged"):
            decision = "merged"
        elif pr.get("state") == "closed":
            decision = "abandoned"
        else:
            decision = "feedback"
        if decision == "feedback" and not mine:
            lines.append(f"PR {number} {owner_repo}: open, nothing new from the user")
            continue
        title = pr.get("title") or ""
        text = f"PR #{number} {title} ({owner_repo}): {decision}"
        if words:
            text += f". The user's comments: {words}"
        project = entry.get("project")
        events.add_event(
            "pr_outcome", text, project=project if registered(project) else None,
            meta={"url": entry.get("url"), "repo": owner_repo, "number": int(number), "title": title,
                  "decision": decision, "comments": len(mine)},
        )
        if decision == "feedback":
            updates[tkey] = mine[-1]["t"]
            lines.append(f"PR {number} {owner_repo}: open, {len(mine)} new comments from the user recorded")
        else:
            removed.append(tkey)
            lines.append(f"PR {number} {owner_repo}: {decision}, recorded with {len(mine)} comments from the user")
    with locked(paths.lock_file()):
        s = _load()
        for k, t in updates.items():
            if k in s["tracked"]:
                s["tracked"][k]["since"] = t
        for k in removed:
            s["tracked"].pop(k, None)
        write_json(store_path(), s)
    return lines, failed
