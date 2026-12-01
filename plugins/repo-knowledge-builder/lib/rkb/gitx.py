"""Thin git and gh helpers. Every call is bounded and returns None on failure."""

import json
import os
import re
import shutil
import subprocess

SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def run(args, cwd=None, timeout=15, stdin=None):
    """Run a command; return stdout (stripped) or None on any failure."""
    try:
        r = subprocess.run(
            args, cwd=cwd, input=stdin, capture_output=True, text=True, timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if r.returncode != 0:
        return None
    return r.stdout.strip()


def git(cwd, *args, timeout=15):
    return run(["git", "-C", str(cwd), *args], timeout=timeout)


def toplevel(path):
    """The checkout containing path, or its nearest existing ancestor (a dir made later in the command)."""
    if not path:
        return None
    p = os.path.abspath(os.path.expanduser(path))
    while not os.path.isdir(p):
        parent = os.path.dirname(p)
        if parent == p:
            return None
        p = parent
    return git(p, "rev-parse", "--show-toplevel")


def common_dir(root):
    d = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if d:
        return d
    d = git(root, "rev-parse", "--git-common-dir")
    if not d:
        return None
    return d if os.path.isabs(d) else os.path.normpath(os.path.join(root, d))


def main_worktree(root):
    """Path of the repo's main checkout (the parent of the common .git dir)."""
    out = git(root, "worktree", "list", "--porcelain")
    if out:
        for line in out.splitlines():
            if line.startswith("worktree "):
                return line[len("worktree "):]
    return root


def rev(root, ref):
    if not ref:
        return None
    sha = git(root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}")
    return sha if sha and SHA_RE.match(sha) else None


def default_base_ref(root):
    """origin's default branch as a ref (origin/main), or None."""
    head = git(root, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD")
    if head:
        return head
    for cand in ("origin/main", "origin/master", "main", "master"):
        if rev(root, cand):
            return cand
    return None


def show(root, ref, path):
    """Contents of path at ref, or None if absent."""
    return git(root, "show", f"{ref}:{path}")


def merge_base(root, a, b):
    return git(root, "merge-base", a, b)


def changed_files(root, base, head):
    """Files changed on head since its merge base with base; None if unknown."""
    mb = merge_base(root, base, head)
    if not mb:
        return None
    out = git(root, "diff", "--no-renames", "--name-only", mb, head)
    if out is None:
        return None
    return [p for p in out.splitlines() if p]


def changed_lines(root, base, head):
    """Added plus deleted lines on head since its merge base with base; None if unknown."""
    mb = merge_base(root, base, head)
    if not mb:
        return None
    out = git(root, "diff", "--no-renames", "--numstat", mb, head)
    if out is None:
        return None
    total = 0
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            total += int(parts[0]) + int(parts[1])
    return total


def file_stats(root, base, head):
    """[(path, added+deleted)] on head since its merge base with base, or None."""
    mb = merge_base(root, base, head)
    if not mb:
        return None
    out = git(root, "diff", "--no-renames", "--numstat", mb, head)
    if out is None:
        return None
    stats = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3:
            n = sum(int(x) for x in parts[:2] if x.isdigit())
            stats.append((parts[2], n))
    return stats


def slug(value):
    """owner/name from a remote URL, a --repo value or a PR URL; lowercased; None if none."""
    if not value:
        return None
    v = value.strip()
    m = re.match(r"^(?:https?://|ssh://)?(?:[^/@]+@)?[^/:]+[:/]([^/]+)/([^/#?]+)", v)
    if m and ("://" in v or "@" in v or v.count("/") >= 2):
        owner, name = m.group(1), m.group(2)
    else:
        parts = [p for p in v.split("/") if p]
        if len(parts) < 2:
            return None
        owner, name = parts[-2], parts[-1]
    name = re.sub(r"\.git$", "", name)
    return f"{owner}/{name}".lower()


def pr_url_parts(value):
    """(slug, number) from https://github.com/o/r/pull/12, else None."""
    m = re.match(r"^https?://[^/]+/([^/]+)/([^/]+)/pull/(\d+)", value or "")
    if not m:
        return None
    return f"{m.group(1)}/{m.group(2)}".lower(), int(m.group(3))


def remote_slugs(root):
    out = git(root, "remote", "-v")
    if not out:
        return set()
    return {s for s in (slug(line.split()[1]) for line in out.splitlines() if len(line.split()) > 1) if s}


def repo_name(root):
    origin = git(root, "remote", "get-url", "origin")
    s = slug(origin) if origin else None
    if s:
        return s.split("/")[1]
    return os.path.basename(main_worktree(root).rstrip("/"))


def gh_bin():
    return shutil.which("gh") or "gh"


def gh_json(root, args, timeout=10):
    """Run gh with --json output; return parsed JSON or None."""
    out = run([gh_bin(), *args], cwd=root, timeout=timeout, stdin="")
    if out is None:
        return None
    try:
        return json.loads(out)
    except ValueError:
        return None


PR_FIELDS = "number,headRefOid,headRefName,baseRefName,url,title,additions,deletions,files"


def pr_view(root, selector=None, repo=None):
    args = ["pr", "view"]
    if selector:
        args.append(str(selector))
    if repo:
        args += ["--repo", repo]
    args += ["--json", PR_FIELDS]
    data = gh_json(root, args)
    if not isinstance(data, dict) or not SHA_RE.match(str(data.get("headRefOid", ""))):
        return None
    return data
