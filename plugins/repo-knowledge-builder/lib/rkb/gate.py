"""The gate: decide whether a gated call may run.

A target (one PR head commit) passes when the repo's store has a pass or bypass for its full
sha, or when every file it changes is skippable, or when it is under the trivial-size limit.
Anything the gate cannot resolve in an enabled repo blocks.
"""

import os
from dataclasses import dataclass, field
from typing import Optional

from . import cmdparse, config, gitx, globs, store


class Blocked(Exception):
    def __init__(self, message, targets=None, root=None):
        super().__init__(message)
        self.targets = targets or []
        self.root = root


@dataclass
class Target:
    sha: str
    what: str
    pr: Optional[int] = None
    branch: Optional[str] = None
    base: Optional[str] = None
    url: Optional[str] = None
    title: Optional[str] = None
    files: Optional[list] = None   # None = unknown
    lines: Optional[int] = None    # None = unknown
    extra: dict = field(default_factory=dict)

    def as_dict(self):
        return {"sha": self.sha, "what": self.what, "pr": self.pr, "branch": self.branch,
                "base": self.base, "url": self.url, "title": self.title}


# ---- skip rules ----------------------------------------------------------------------------

def skippable_globs(cfg):
    pats = []
    for c in cfg["skip"]["classes"]:
        pats += config.SKIP_CLASSES[c]
    return pats + list(cfg["skip"]["globs"])


def skip_reason(cfg, files, lines):
    """Why a target needs no quiz, or None."""
    limit = cfg["skip"]["trivial_max_lines"]
    never = config.NEVER_SKIP + list(cfg["skip"]["never"])
    if files is not None and any(globs.match_any(p, never) for p in files):
        return None
    if files:
        pats = skippable_globs(cfg)
        if all(globs.match_any(p, pats) for p in files):
            return "every changed file is in a skip class (" + ", ".join(cfg["skip"]["classes"]) + \
                   (" or skip.globs" if cfg["skip"]["globs"] else "") + ")"
    if limit and files is not None and lines is not None and lines <= limit:
        return f"trivial: {lines} changed lines (limit {limit})"
    return None


# ---- resolving targets ---------------------------------------------------------------------

def _pr_target(root, data, what):
    files = [f.get("path") for f in (data.get("files") or []) if isinstance(f, dict) and f.get("path")]
    # gh lists at most 100 files; a longer list may be cut off, so treat it as unknown.
    if len(files) >= 100:
        files = None
    # gh lists only a rename's new path; a local diff without rename detection has both.
    base = f"origin/{data.get('baseRefName')}" if data.get("baseRefName") else None
    if base and gitx.rev(root, data["headRefOid"]) and gitx.rev(root, base):
        local = gitx.changed_files(root, base, data["headRefOid"])
        if local is not None:
            files = local
    elif files and any(str(f.get("changeType", "")).upper() in ("RENAMED", "COPIED")
                       for f in data.get("files") or [] if isinstance(f, dict)):
        files = None
    lines = None
    if isinstance(data.get("additions"), int) and isinstance(data.get("deletions"), int):
        lines = data["additions"] + data["deletions"]
    return Target(sha=data["headRefOid"], what=what, pr=data.get("number"), branch=data.get("headRefName"),
                  base=data.get("baseRefName"), url=data.get("url"), title=data.get("title"),
                  files=files, lines=lines)


def resolve_pr(root, selector=None, repo=None, what=None):
    data = gitx.pr_view(root, selector, repo)
    if not data:
        raise Blocked(f"{what}: cannot resolve the PR's head commit (gh pr view failed), "
                      "so the quiz pass cannot be checked.", root=root)
    return _pr_target(root, data, what)


def resolve_create(root, call, what):
    if call.head:
        branch = call.head.split(":", 1)[-1]
        sha = gitx.rev(root, f"refs/heads/{branch}") or gitx.rev(root, f"refs/remotes/origin/{branch}")
    else:
        branch = gitx.git(root, "branch", "--show-current") or None
        sha = gitx.rev(root, "HEAD")
    if not sha:
        raise Blocked(f"{what}: cannot resolve the head commit, so the quiz pass cannot be checked.", root=root)
    base = None
    if call.base:
        base = call.base if gitx.rev(root, f"origin/{call.base}") is None else f"origin/{call.base}"
    base = base or gitx.default_base_ref(root)
    files = gitx.changed_files(root, base, sha) if base else None
    lines = gitx.changed_lines(root, base, sha) if base else None
    return Target(sha=sha, what=what, branch=branch, base=base, files=files, lines=lines)


def _stack_prs(data):
    """Open PR numbers in stack order from `gh stack view --json`, or None if unrecognized."""
    items = None
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        for key in ("branches", "prs", "pullRequests", "stack", "entries"):
            if isinstance(data.get(key), list):
                items = data[key]
                break
    if items is None:
        return None
    out = []
    for it in items:
        if not isinstance(it, dict):
            return None
        pr = it.get("pr") if isinstance(it.get("pr"), dict) else it.get("pullRequest") if isinstance(it.get("pullRequest"), dict) else it
        num = pr.get("number", pr.get("prNumber"))
        state = str(pr.get("state", pr.get("status", "open"))).lower()
        if num is None:
            continue
        if not isinstance(num, int) and not str(num).isdigit():
            return None
        if "merged" in state or "closed" in state:
            continue
        out.append(int(num))
    return out


def resolve_stack(root, call, what):
    data = gitx.gh_json(root, ["stack", "view", "--json"])
    prs = _stack_prs(data) if data is not None else None
    if not prs:
        raise Blocked(f"{what}: cannot list the stack's open PRs (gh stack view --json), so the quiz "
                      "passes cannot be checked. Merge the PRs one at a time with gh pr merge, from a "
                      "checkout of the stack.", root=root)
    if call.selector:
        if not call.selector.isdigit() or int(call.selector) not in prs:
            raise Blocked(f"{what}: {call.selector} is not a PR in the current stack ({prs}); run it "
                          "from a checkout of that stack with a PR number, or with no argument.", root=root)
        prs = prs[:prs.index(int(call.selector)) + 1]
    return [resolve_pr(root, str(n), None, f"{what} (PR #{n})") for n in prs]


# ---- the hook entry point ------------------------------------------------------------------

def _root_for(call_dir, repo_flag, base_cwd):
    """The checkout a gh call acts on, or None when no enabled repo is involved."""
    d = call_dir if call_dir is not None else base_cwd
    root = gitx.toplevel(d) if d else None
    if repo_flag:
        want = gitx.slug(repo_flag)
        if root and want in gitx.remote_slugs(root):
            return root
        return store.repo_for_slug(want) if want else None
    return root


def _selector_repo(call):
    """A PR URL selector names its repo."""
    parts = gitx.pr_url_parts(call.selector)
    if parts:
        return parts[0], str(parts[1])
    return call.repo, call.selector


def check_command(command, cwd):
    """Raise Blocked if the command runs a gated call that has no pass. Returns skip notes."""
    res = cmdparse.parse(command, cwd)
    notes = []
    for m in res.mentions:
        if m.dir == cmdparse.UNKNOWN:
            if _unknown_dir_matters(cwd):
                raise Blocked(f"{m.kind.replace('-', ' ')}: {m.why}, after a cd the hook cannot follow.")
            continue
        root = gitx.toplevel(m.dir or cwd) if (m.dir or cwd) else None
        if not root:
            continue
        rc = config.load(root)
        if rc.enabled and m.kind in rc["triggers"]:
            raise Blocked(f"{m.kind.replace('-', ' ')}: {m.why}. Call gh directly in its own command "
                          "(and move any text that mentions it into a file).", root=root)
    for call in res.calls:
        repo, selector = _selector_repo(call) if call.kind != "gh-pr-create" else (call.repo, call.selector)
        what = f"{call.kind.replace('-', ' ', 2)}{' ' + selector if selector else ''}"
        if call.dir == cmdparse.UNKNOWN:
            if _unknown_dir_matters(cwd):
                raise Blocked(f"{what}: it runs after a cd the hook cannot follow ($VAR or a substitution); "
                              "cd to a literal path.", root=gitx.toplevel(cwd) if cwd else None)
            continue
        root = _root_for(call.dir, repo, cwd)
        if not root:
            continue
        rc = config.load(root)
        store.register_repo(root, rc.enabled)
        if not rc.enabled or call.kind not in rc["triggers"]:
            continue
        if call.kind == "gh-pr-merge":
            targets = [resolve_pr(root, selector, repo, what)]
        elif call.kind == "gh-pr-create":
            targets = [resolve_create(root, call, what)]
        else:
            targets = resolve_stack(root, call, what)
        notes += check_targets(root, rc, targets)
    return notes


def _unknown_dir_matters(cwd):
    """A call in an unknown directory blocks when the session's repo, or any repo on record, is gated."""
    root = gitx.toplevel(cwd) if cwd else None
    if root:
        return config.load(root).enabled
    return any(e.get("enabled") for e in store.registered_repos().values())


def check_targets(root, rc, targets):
    st = store.RepoStore(root)
    missing, notes = [], []
    for t in targets:
        if st.has_pass(t.sha):
            continue
        why = skip_reason(rc.cfg, t.files, t.lines)
        if why:
            notes.append(f"Quiz skipped for {t.what}: {why}.")
            store.log_event("skip", repo=gitx.repo_name(root), sha=t.sha, pr=t.pr, branch=t.branch, reason=why)
            continue
        missing.append(t)
    if missing:
        raise Blocked(block_message(root, rc, missing), targets=missing, root=root)
    return notes


def block_message(root, rc, targets):
    q = rc["quiz"]
    lines = []
    for t in targets:
        pr = f" (PR #{t.pr})" if t.pr else ""
        lines.append(f"Blocked: {t.what}{pr} needs a quiz pass for head commit {t.sha}.")
    first = targets[0]
    arg = str(first.pr) if first.pr else first.sha
    lines += [
        "",
        f"Run the PR quiz now: invoke the skill `{config.PLUGIN_NAME}:quiz` with argument `{arg}` "
        f"(repo {root}). It asks the user {q['questions']} questions ({q['answer_mode'].replace('_', ' ')}, "
        f"pass mark {q['pass_mark']}/{q['questions']}) and records the result with `rkb record`.",
        "Then retry this command.",
        f"Only the user can skip the quiz, by typing /{config.PLUGIN_NAME}:bypass. Never bypass, write "
        "pass files, or work around this gate yourself.",
    ]
    return "\n".join(lines)


def record_block(err):
    if not err.root or not err.targets:
        return
    store.save_last_block({"root": err.root, "targets": [t.as_dict() for t in err.targets]})
    for t in err.targets:
        store.log_event("block", repo=gitx.repo_name(err.root), sha=t.sha, pr=t.pr, branch=t.branch)
