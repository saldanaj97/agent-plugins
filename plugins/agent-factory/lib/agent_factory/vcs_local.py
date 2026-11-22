"""Tier "local": signals from the project's own clone, with no GitHub API and no network
(`git fetch` only when asked). It never changes the clone: no checkout, no writes besides fetch.

Two things are read:
- user commits on branches the factory handed back that have no pull request (the prs tier covers
  the ones that do): commits after the latest handback that carry no factory trailer. The user and
  the factory share a git identity, so the trailer and the handbacks are what tell them apart.
  A branch the user merged into the default branch locally is recorded as a merge.
- reverts and quick fixes of factory work on the default branch's first-parent history.

Everything git prints here (commit messages, branch names, patches) is untrusted text."""
from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

from . import events, factory_work, projects

REPORTED_CURSOR = "local:reported"
DEFAULT_CURSOR = "local:default"
FIRST_RUN_DAYS = 30
FIX_WINDOW_DAYS = 7
MAX_SEEN = 300
MAX_FILES = 30
MAX_SHAS = 50
PATCH_USER = 1500
PATCH_FIX = 1200
MAX_COMMITS = 2000
DAY = 86400

TRAILER_RE = re.compile(r"^" + re.escape(factory_work.TRAILER) + r":\s*\S", re.M | re.I)
FIX_RE = re.compile(r"\b(fix|fixes|fixed|fixing|hotfix|bug|broken|oops|revert|typo|regression)\b", re.I)
REVERT_SHA_RE = re.compile(r"This reverts commit ([0-9a-f]{7,40})", re.I)
REVERT_SUBJECT_RE = re.compile(r'^Revert "(.+)"\s*$')
SEP_F, SEP_R = "\x1f", "\x1e"


class _GitError(Exception):
    pass


def _run(root, *args, check=True, timeout=60, stdin=None):
    """Run git in root. Returns stdout, or None when check is false and git failed."""
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                           errors="replace", input=stdin,
                           stdin=None if stdin is not None else subprocess.DEVNULL, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        if check:
            raise _GitError(f"git {args[0] if args else ''}: {e}")
        return None
    if r.returncode != 0:
        if check:
            raise _GitError(f"git {args[0] if args else ''} failed: {(r.stderr or r.stdout).strip()[:200]}")
        return None
    return r.stdout


def _ok(root, *args):
    return _run(root, *args, check=False) is not None


def _ref_exists(root, ref):
    return _ok(root, "rev-parse", "--verify", "--quiet", ref + "^{commit}")


def _is_ancestor(root, a, b):
    return _ok(root, "merge-base", "--is-ancestor", a, b)


def _existing(root, shas):
    """The subset of shas that name commits in this clone."""
    shas = [s for s in dict.fromkeys(shas) if isinstance(s, str) and re.fullmatch(r"[0-9a-fA-F]{7,64}", s)]
    if not shas:
        return []
    out = _run(root, "cat-file", "--batch-check", stdin="".join(s + "^{commit}\n" for s in shas), check=False)
    if out is None:
        return []
    return [s for s, line in zip(shas, out.splitlines()) if not line.endswith(" missing")]


def _default_refs(root):
    """(branch name, [refs to read it from]) with the up-to-date one first. Name comes from
    refs/remotes/origin/HEAD, else main, else master."""
    name = None
    out = _run(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD", check=False)
    if out and out.strip().startswith("origin/"):
        name = out.strip()[len("origin/"):]
    candidates = ([name] if name else []) + ["main", "master"]
    for n in candidates:
        loc = "refs/heads/" + n if _ref_exists(root, "refs/heads/" + n) else None
        rem = "refs/remotes/origin/" + n if _ref_exists(root, "refs/remotes/origin/" + n) else None
        refs = _order_refs(root, loc, rem)
        if refs:
            return n, refs
    return None, []


def _order_refs(root, local, remote):
    """The refs that exist, the one that is ahead first (a fetch can leave the remote ahead)."""
    refs = [r for r in (local, remote) if r]
    if len(refs) == 2 and _is_ancestor(root, refs[0], refs[1]):
        refs.reverse()
    return refs


def _branch_tip(root, branch):
    refs = _order_refs(root,
                       "refs/heads/" + branch if _ref_exists(root, "refs/heads/" + branch) else None,
                       "refs/remotes/origin/" + branch if _ref_exists(root, "refs/remotes/origin/" + branch) else None)
    if not refs:
        return None
    return _run(root, "rev-parse", refs[0] + "^{commit}").strip()


def _log(root, *args):
    """Commits from `git log <args>` as dicts, newest first."""
    out = _run(root, "log", f"--format=%H{SEP_F}%P{SEP_F}%ct{SEP_F}%s{SEP_F}%B{SEP_R}", *args)
    rows = []
    for rec in out.split(SEP_R):
        rec = rec.strip("\n")
        if not rec.strip():
            continue
        p = rec.split(SEP_F)
        if len(p) < 5:
            continue
        rows.append({"sha": p[0].strip(), "parents": p[1].split(), "time": int(p[2] or 0),
                     "subject": p[3], "body": SEP_F.join(p[4:]), "factory": bool(TRAILER_RE.search(p[4]))})
    return rows


def _files(root, c):
    if len(c["parents"]) >= 2:
        out = _run(root, "diff", "--name-only", c["parents"][0], c["sha"], check=False)
    else:
        out = _run(root, "diff-tree", "-r", "--no-commit-id", "--name-only", "--root", c["sha"], check=False)
    return [f for f in (out or "").splitlines() if f]


def _days(a, b):
    return round(max(0, a - b) / DAY, 1)


def _clip(text, n):
    text = text.strip()
    return text if len(text) <= n else text[:n] + "\n[truncated]"


# 1. user commits on handed-back branches that have no pull request ---------------------------------

def _user_commits(root, key, default_name, default_refs, handbacks, hshas, lines, prs_covered=False):
    """prs_covered: the factory-prs tier reads this project, so branches with a pull request are left to it."""
    reported = factory_work.get_cursor(key, REPORTED_CURSOR, {})
    reported = reported if isinstance(reported, dict) else {}
    new_reported = {}
    recorded = {m.get("pr") for m in factory_work.merges(key)}
    by_branch = {}
    for h in handbacks:
        if h.get("branch") and h.get("sha"):
            by_branch.setdefault(h["branch"], []).append(h)
    total = 0
    for branch, hs in by_branch.items():
        seen = [s for s in reported.get(branch, []) if isinstance(s, str)]
        new_reported[branch] = seen
        latest = hs[-1]
        if (latest.get("pr") and prs_covered) or branch == default_name:
            continue
        if not _existing(root, [latest["sha"]]):
            continue
        tip = _branch_tip(root, branch)
        if not tip:
            continue
        merge_sha, merge_base_ref, merged_into = None, None, None
        for dref in default_refs:
            if _is_ancestor(root, tip, dref):
                first = _run(root, "rev-list", "--first-parent", "--ancestry-path", "--reverse",
                             f"{tip}..{dref}", check=False)
                first = (first or "").split()
                merged_into = dref
                if first:
                    parents = _run(root, "rev-list", "--parents", "-n", "1", first[0]).split()[1:]
                    if len(parents) >= 2:
                        merge_sha, merge_base_ref = first[0], parents[0]
                if not merge_sha:
                    merge_sha = tip  # fast-forwarded
                break
        excludes = list(_existing(root, [h["sha"] for h in handbacks][-100:]))
        if merge_base_ref:
            excludes.append(merge_base_ref)
        elif not merged_into:
            excludes.extend(default_refs)
        commits = [c for c in _log(root, "--no-merges", tip, *["^" + e for e in excludes])
                   if not c["factory"] and c["sha"] not in hshas and c["sha"] not in seen]
        if commits:
            commits.reverse()
            _emit_user_commits(root, key, branch, commits)
            total += len(commits)
            new_reported[branch] = (seen + [c["sha"] for c in commits])[-MAX_SEEN:]
            lines.append(f"{len(commits)} user commit{'s' if len(commits) != 1 else ''} on {branch}")
        if merge_sha and branch not in recorded:
            factory_work.record_merge(key, branch, merge_sha, head_sha=tip, base=default_name)
            lines.append(f"{branch} was merged into {default_name} locally")
    factory_work.set_cursor(key, REPORTED_CURSOR, new_reported)
    return total


def _emit_user_commits(root, key, branch, commits):
    shas = [c["sha"] for c in commits]
    subjects = [c["subject"] for c in commits]
    numstat = _run(root, "show", "--no-color", "--no-ext-diff", "--numstat", "--format=", *shas[:MAX_SHAS],
                   check=False) or ""
    files, ins, dele = [], 0, 0
    for line in numstat.splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            ins += int(parts[0]) if parts[0].isdigit() else 0
            dele += int(parts[1]) if parts[1].isdigit() else 0
            if parts[2] not in files:
                files.append(parts[2])
    patch = _run(root, "show", "--no-color", "--no-ext-diff", "--format=%h %s", "--patch",
                 *shas[:MAX_SHAS], check=False) or ""
    n = len(commits)
    events.add_event(
        "user_commit",
        f"The user added {n} commit{'s' if n != 1 else ''} to the factory's branch {branch}: "
        + "; ".join(subjects),
        project=key,
        meta={"branch": branch, "shas": shas[:MAX_SHAS], "subjects": subjects[:MAX_SHAS],
              "files": files[:MAX_FILES], "diffstat": f"{len(files)} files changed, +{ins} -{dele}",
              "patch_excerpt": _clip(patch, PATCH_USER), "trust": "user", "source": "local"})


# 2. reverts and quick fixes after a factory merge ---------------------------------------------------

def _post_merge(root, key, default_refs, hshas, now, lines):
    ref = default_refs[0]
    tip = _run(root, "rev-parse", ref + "^{commit}").strip()
    cur = factory_work.get_cursor(key, DEFAULT_CURSOR, {})
    cur = cur if isinstance(cur, dict) else {}
    seen = [s for s in cur.get("seen", []) if isinstance(s, str)]
    old_tip = cur.get("tip") if isinstance(cur.get("tip"), str) else None
    new_shas = None  # None: everything within the first-run window is reportable
    since = now - (FIRST_RUN_DAYS + FIX_WINDOW_DAYS) * DAY
    if old_tip and _existing(root, [old_tip]) and _is_ancestor(root, old_tip, ref):
        if old_tip == tip:
            return 0
        new_shas = set(_run(root, "rev-list", "--first-parent", f"{old_tip}..{ref}").split())
        ts = _run(root, "log", "-1", "--format=%ct", old_tip).strip()
        since = min(since, int(ts or now) - (FIX_WINDOW_DAYS + 1) * DAY)
    commits = _log(root, "--first-parent", f"--since={int(since)}", f"-n{MAX_COMMITS}", ref)
    commits.reverse()  # oldest first
    merge_shas = {m.get("merge_sha") for m in factory_work.merges(key)}
    by_sha = {c["sha"]: c for c in commits}

    def is_factory(c):
        if c["factory"] or c["sha"] in merge_shas or c["sha"] in hshas:
            return True
        return len(c["parents"]) >= 2 and c["parents"][1] in hshas

    def reportable(c):
        if c["sha"] in seen:
            return False
        if new_shas is not None:
            return c["sha"] in new_shas
        return c["time"] >= now - FIRST_RUN_DAYS * DAY

    factory, found, files_cache = [], 0, {}

    def files_of(c):
        if c["sha"] not in files_cache:
            files_cache[c["sha"]] = _files(root, c)
        return files_cache[c["sha"]]

    reported = []
    for c in commits:
        if is_factory(c):
            factory.append(c)
            continue
        if not reportable(c):
            continue
        reverted = _reverted_factory_commit(root, c, factory, hshas, is_factory)
        if reverted:
            rc, rsha = reverted
            events.add_event(
                "post_merge_fix",
                f"The user reverted factory commit {rsha[:10]} ({rc['subject']}) in commit {c['sha'][:10]} "
                f"({c['subject']}), {_days(c['time'], rc['time'])} days after it.",
                project=key,
                meta={"type": "revert", "sha": c["sha"], "reverted_sha": rsha,
                      "reverted_subject": rc["subject"], "days_after": _days(c["time"], rc["time"]),
                      "files": files_of(c)[:MAX_FILES], "trust": "user", "source": "local"})
            found += 1
            reported.append(c["sha"])
            lines.append(f"1 revert of factory work ({c['sha'][:8]})")
            continue
        if not FIX_RE.search(c["subject"]):
            continue
        mine = set(files_of(c))
        if not mine:
            continue
        best = None
        for f in reversed(factory):
            if f["time"] > c["time"] or c["time"] - f["time"] > FIX_WINDOW_DAYS * DAY:
                continue
            shared = [x for x in files_of(f) if x in mine]
            if shared:
                best = (f, shared)
                break
        if not best:
            continue
        f, shared = best
        patch = _run(root, "show", "--no-color", "--no-ext-diff", "--format=", "--patch", c["sha"], "--",
                     *shared[:MAX_FILES], check=False) or ""
        events.add_event(
            "post_merge_fix",
            f"The user fixed factory work: commit {c['sha'][:10]} ({c['subject']}) touched the same files as "
            f"factory commit {f['sha'][:10]} ({f['subject']}), {_days(c['time'], f['time'])} days later.",
            project=key,
            meta={"type": "fix", "sha": c["sha"], "subject": c["subject"], "factory_sha": f["sha"],
                  "factory_subject": f["subject"], "shared_files": shared[:MAX_FILES],
                  "days_after": _days(c["time"], f["time"]), "patch_excerpt": _clip(patch, PATCH_FIX),
                  "trust": "user", "source": "local"})
        found += 1
        reported.append(c["sha"])
        lines.append(f"1 quick fix of factory work ({c['sha'][:8]})")
    factory_work.set_cursor(key, DEFAULT_CURSOR, {"tip": tip, "ref": ref, "seen": (seen + reported)[-MAX_SEEN:]})
    return found


def _reverted_factory_commit(root, c, factory, hshas, is_factory):
    """(commit dict, full sha) when c reverts a factory commit, else None."""
    m = REVERT_SHA_RE.search(c["body"])
    if m:
        full = _run(root, "rev-parse", "--verify", "--quiet", m.group(1) + "^{commit}", check=False)
        if full:
            full = full.strip()
            rows = _log(root, "-1", full)
            if rows and (rows[0]["factory"] or full in hshas or any(f["sha"] == full for f in factory)):
                return rows[0], full
        return None
    m = REVERT_SUBJECT_RE.match(c["subject"])
    if m:
        for f in reversed(factory):
            if f["subject"] == m.group(1):
                return f, f["sha"]
    return None


# entry point ------------------------------------------------------------------------------------------

def sync(project: dict, fetch: bool = False):
    """project: the loaded project dict. Returns (lines, failed)."""
    key = project.get("key")
    root = project.get("root")
    if not root or not Path(str(root)).is_dir():
        return [f"the project's folder is missing ({root}); nothing to read"], False
    if not _ok(root, "rev-parse", "--git-dir"):
        return [f"{root} is not a git repository; nothing to read"], False
    lines, failed = [], False
    try:
        if fetch:
            if _ok(root, "remote", "get-url", "origin"):
                if _run(root, "fetch", "--quiet", check=False, timeout=180) is None:
                    lines.append("git fetch failed; reading what is already here")
                    failed = True
            else:
                lines.append("no origin remote to fetch")
        name, refs = _default_refs(root)
        handbacks = factory_work.handbacks(key)
        hshas = set(factory_work.handback_shas(key))
        found = 0
        if handbacks:
            found += _user_commits(root, key, name, refs, handbacks, hshas, lines,
                                   prs_covered=projects.vcs_allows(project, "factory-prs"))
        if refs:
            found += _post_merge(root, key, refs, hshas, int(time.time()), lines)
        elif not lines:
            lines.append("no default branch found (main or master); skipped the post-merge scan")
        if not found and not lines:
            lines.append("nothing new")
    except _GitError as e:
        lines.append(f"git error: {e}")
        failed = True
    return lines, failed
