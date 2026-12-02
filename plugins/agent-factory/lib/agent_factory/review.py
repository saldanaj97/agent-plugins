"""`agent-factory review`: risk-adaptive review (docs/risk-review.md). Phase 1a: the floor check.

The repository policy is read from the base side of the change (the base ref locally, the PR's
base branch on GitHub), so a change cannot lower its own classification by editing the policy;
editing the policy is itself in the review-policy category."""
from __future__ import annotations

import subprocess
from pathlib import Path

from . import review_policy as rp
from .util import AFError


def _git(root, *args, check=True):
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                       stdin=subprocess.DEVNULL)
    if check and r.returncode != 0:
        raise AFError(f"git {' '.join(args[:2])} failed: {r.stderr.strip()[:300]}")
    return r


def git_root(cwd=None) -> Path:
    r = _git(cwd or ".", "rev-parse", "--show-toplevel", check=False)
    if r.returncode != 0:
        raise AFError("not inside a git repository")
    return Path(r.stdout.strip())


def local_source(base, head="HEAD", cwd=None):
    """(diff text, repo policy text or None, where) for base...head in the cwd's repository."""
    root = git_root(cwd)
    _git(root, "rev-parse", "--verify", "--quiet", base + "^{commit}")
    diff = _git(root, "diff", "--no-color", "--no-ext-diff", "-M", f"{base}...{head}").stdout
    pol = _git(root, "show", f"{base}:{rp.REPO_POLICY_PATH}", check=False)
    text = pol.stdout if pol.returncode == 0 else None
    return diff, text, (f"{base}:{rp.REPO_POLICY_PATH}" if text is not None else None)


def pr_source(url):
    """(diff text, repo policy text or None, where, pr info) for a GitHub pull request."""
    from . import prs
    owner, name, number, clean = prs.parse_url(url)
    pr = prs._json([f"repos/{owner}/{name}/pulls/{number}"])
    diff = prs._gh(["-H", "Accept: application/vnd.github.v3.diff", f"repos/{owner}/{name}/pulls/{number}"])
    base = (pr.get("base") or {}).get("ref") or "main"
    try:
        text = prs._gh(["-H", "Accept: application/vnd.github.raw",
                        f"repos/{owner}/{name}/contents/{rp.REPO_POLICY_PATH}?ref={base}"])
        where = f"{owner}/{name}@{base}:{rp.REPO_POLICY_PATH}"
    except AFError as e:
        if "404" not in str(e) and "Not Found" not in str(e):
            raise
        text, where = None, None
    info = {"repo": f"{owner}/{name}", "number": number, "url": clean, "title": pr.get("title") or "",
            "base": base, "head_sha": (pr.get("head") or {}).get("sha"),
            "author": (pr.get("user") or {}).get("login")}
    return diff, text, where, info


def floor_report(diff_text, repo_policy_text=None, repo_policy_where=None, global_path=None):
    g = rp.load_global(global_path)
    repo_doc = rp.parse_policy(repo_policy_text, repo_policy_where or "repo policy") if repo_policy_text else None
    policy, warnings = rp.merge(g, repo_doc)
    out = rp.floor(diff_text, policy)
    out["policy"] = {"global_version": policy["version"], "repo_policy": repo_policy_where}
    out["warnings"] = warnings
    return out


def format_floor(r) -> str:
    cats = ", ".join(c["id"] for c in r["categories"]) or "none"
    lines = [f"floor: {r['floor']}  prior: {r['prior']}  categories: {cats}",
             f"{r['files']} files  +{r['additions']} -{r['deletions']}"
             + ("  (large)" if r["large"] else "") + ("  (all files low-eligible)" if r["low_eligible"] else "")]
    for c in r["categories"]:
        ev = "; ".join(
            f"{e['file']}" + (f":{e['line']}" if e.get("line") else "")
            + (f" path {e['pattern']}" if e["match"] == "path" else f" {e['match']} #{e['pattern_index']}")
            for e in c["evidence"])
        more = c["evidence_count"] - len(c["evidence"])
        lines.append(f"  {c['floor']:<8} {c['id']}: {ev}" + (f" (+{more} more)" if more > 0 else ""))
    lines.append("repo policy: " + (r["policy"]["repo_policy"] or "none"))
    for w in r["warnings"]:
        lines.append("warning: " + w)
    return "\n".join(lines)
