"""Removes the worktrees of finished implementers once their work is merged.

Claude Code keeps a subagent's worktree while it holds commits, and its own sweep removes it
only after cleanupPeriodDays (30 by default). This removes it as soon as nothing would be lost:
the worktree is a subagent's (under <main checkout>/.claude/worktrees/, named agent-<hex>, with the
CLAUDE_BASE marker Claude Code writes into a worktree it creates), unlocked, clean, and its HEAD is
either on the default branch or the head of a merged pull request (a squash merge).
It never forces, unlocks or deletes branches; git refuses what isn't safe and that is reported.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from .projects import remote_url, repo_root
from .util import AFError

SUBAGENT_RE = re.compile(r"^agent-[0-9a-f]{8,}$")
GITHUB_RE = re.compile(r"github\.com[/:]([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+?)(?:\.git)?/?$")


def _git(root, *args, timeout=60):
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)
    return r.returncode, (r.stdout if r.returncode == 0 else r.stderr).strip()


def _entries(root):
    rc, out = _git(root, "worktree", "list", "--porcelain")
    if rc != 0:
        raise AFError(f"git worktree list failed: {out}")
    entries, cur = [], {}
    for line in out.splitlines() + [""]:
        if not line:
            if cur:
                entries.append(cur)
            cur = {}
            continue
        key, _, value = line.partition(" ")
        cur[key] = value
    return entries


def _default_ref(root, main_branch, has_remote):
    if has_remote:
        rc, out = _git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
        if rc == 0 and out:
            return out
        for name in ("origin/main", "origin/master"):
            if _git(root, "rev-parse", "--verify", "--quiet", name)[0] == 0:
                return name
    rc, configured = _git(root, "config", "--get", "init.defaultBranch")
    for name in ([configured] if rc == 0 and configured else []) + ["main", "master"]:
        if _git(root, "rev-parse", "--verify", "--quiet", "refs/heads/" + name)[0] == 0:
            return name
    return main_branch


def _merged_pr_heads(slug, branch):
    """Head SHAs of merged pull requests from this branch; None when GitHub can't be asked."""
    owner = slug.split("/")[0]
    cmd = ["gh", "api", "-X", "GET", f"repos/{slug}/pulls", "-f", f"head={owner}:{branch}",
           "-f", "state=closed", "--jq", ".[] | select(.merged_at) | .head.sha"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return {s.strip() for s in r.stdout.splitlines() if s.strip()}


def clean(cwd, dry_run=False):
    """Returns (rows, notes). Each row: {path, branch, action, reason}; action is removed,
    would-remove or kept."""
    root = repo_root(cwd)
    if root is None:
        raise AFError("not inside a git repository")
    base = (root / ".claude" / "worktrees").resolve()
    entries = _entries(root)
    main_branch = (entries[0].get("branch") or "").replace("refs/heads/", "") if entries else ""
    url = remote_url(root)
    notes = []
    if url:
        rc, out = _git(root, "fetch", "origin", "--quiet", timeout=120)
        if rc != 0:
            notes.append(f"git fetch failed, so remote branches may be stale: {out[:200]}")
    default = _default_ref(root, main_branch, bool(url))
    m = GITHUB_RE.search(url or "")
    slug = f"{m.group(1)}/{m.group(2)}" if m else None

    rc, here = _git(cwd, "rev-parse", "--show-toplevel")
    here = Path(here).resolve() if rc == 0 else None

    rows = []
    for e in entries[1:]:
        path = Path(e.get("worktree", ""))
        try:
            inside = path.resolve().is_relative_to(base)
        except (OSError, ValueError):
            inside = False
        if not inside or not SUBAGENT_RE.match(path.name):
            continue
        rc, gitdir = _git(path, "rev-parse", "--absolute-git-dir")
        if rc != 0 or not (Path(gitdir) / "CLAUDE_BASE").is_file():
            continue
        branch = (e.get("branch") or "").replace("refs/heads/", "") or None
        head = e.get("HEAD", "")
        row = {"path": str(path), "branch": branch, "action": "kept", "reason": ""}
        rows.append(row)
        if here is not None and path.resolve() == here:
            row["reason"] = "this command runs in it"
            continue
        if "locked" in e:
            row["reason"] = "locked: an agent may still be running in it"
            continue
        if "prunable" in e:
            row["reason"] = "its folder is gone; git worktree prune clears the entry"
            continue
        rc, out = _git(path, "status", "--porcelain")
        if rc != 0:
            row["reason"] = f"git status failed: {out[:200]}"
            continue
        if out:
            row["reason"] = "has uncommitted changes or untracked files"
            continue
        merged = bool(default) and _git(root, "merge-base", "--is-ancestor", head, default)[0] == 0
        why = f"every commit is on {default}"
        if not merged and slug and branch:
            heads = _merged_pr_heads(slug, branch)
            if heads is None:
                notes.append(f"could not ask GitHub about {branch}, so squash merges weren't checked")
            elif head in heads:
                merged, why = True, "its pull request was merged"
        if not merged:
            row["reason"] = f"not merged into {default or 'the default branch'}"
            continue
        if dry_run:
            row["action"], row["reason"] = "would-remove", why
            continue
        rc, out = _git(root, "worktree", "remove", str(path))
        if rc == 0:
            row["action"], row["reason"] = "removed", why
        else:
            row["reason"] = f"git refused to remove it: {out[:200]}"
    return rows, notes
