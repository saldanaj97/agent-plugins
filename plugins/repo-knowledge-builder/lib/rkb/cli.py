"""rkb: the repo-knowledge-builder command line.

  rkb prepare [PR|sha|ref] [--base REF]   start a quiz round; prints what to ask about
  rkb record --round-file FILE            grade and record a round; writes the pass if it passed
  rkb bypass [PR|sha|ref] [REPO_DIR]      user only (the /repo-knowledge-builder:bypass skill)
  rkb status [--all]                      is the gate on here, and with what settings
  rkb stats [--repo NAME] [--json]        pass rate, bypass rate, topics missed
  rkb init [--answer-mode M] [...]        write a starter config for this repo
  rkb install-git-hook                    gate pushes to protected branches (any agent or tool)
  rkb git-pre-push REMOTE URL             what the git hook runs
  rkb check -- COMMAND                    show what the Claude hook would decide for COMMAND
"""

import argparse
import collections
import json
import os
import sys
import time

from . import config, gate, gitx, records, store

ZERO = "0" * 40


def _die(msg, code=1):
    print(msg, file=sys.stderr)
    return code


def _root(path=None):
    root = gitx.toplevel(path or os.getcwd())
    if not root:
        raise SystemExit(_die(f"Not inside a git repo ({path or os.getcwd()})."))
    return root


def _protected(root):
    """Long-lived branches; a record named after one would mix unrelated commits."""
    try:
        rc = config.load(root)
        names = set(rc["protected_branches"]) if rc.enabled else set()
    except config.ConfigError:
        names = set()
    return names | {"main", "master", "develop"}


def _target(root, ref, base=None):
    """A gate.Target for a PR number, PR URL, sha or ref."""
    if ref and gitx.pr_url_parts(ref):
        ref = str(gitx.pr_url_parts(ref)[1])
    if ref and ref.lstrip("#").isdigit() and len(ref.lstrip("#")) < 12:
        return gate.resolve_pr(root, ref.lstrip("#"), None, f"PR #{ref.lstrip('#')}")
    sha = gitx.rev(root, ref or "HEAD")
    if not sha:
        raise SystemExit(_die(f"Cannot resolve '{ref}' to a commit or PR in {root}."))
    branch = None
    current = gitx.git(root, "branch", "--show-current") or None
    if not ref or ref == "HEAD":
        branch = current
    elif gitx.rev(root, f"refs/heads/{ref}"):
        branch = ref
    elif current and gitx.rev(root, "HEAD") == sha and current not in _protected(root):
        branch = current  # a sha that is this branch's head: name the record by the branch
    base = base or gitx.default_base_ref(root)
    t = gate.Target(sha=sha, what=ref or "HEAD", branch=branch, base=base)
    # Use the PR for this branch when there is one, so the record is named by PR number.
    if branch:
        data = gitx.pr_view(root, branch)
        if data and data.get("headRefOid") == sha:
            return gate._pr_target(root, data, f"PR #{data.get('number')}")
    return t


# ---- prepare -------------------------------------------------------------------------------

RISK_WORDS = ("auth", "login", "session", "token", "secret", "password", "crypt", "permission", "role",
              "admin", "payment", "billing", "price", "migration", "schema", "sql", "query", "delete",
              "drop", "webhook", "lock", "concurren", "race", "retry", "cache", "security", "sanitiz",
              "escape", "valid", "limit", "money", "privacy", "hook", "guard", "sync")


def risk_rank(cfg, stats):
    pats = gate.skippable_globs(cfg)
    from . import globs
    ranked = []
    for path, n in stats:
        if globs.match_any(path, pats) and not globs.match_any(path, config.NEVER_SKIP):
            score, note = 0, "skip class"
        else:
            hits = [w for w in RISK_WORDS if w in path.lower()]
            score, note = n + 50 * len(hits), ",".join(hits)
        ranked.append((score, path, n, note))
    ranked.sort(key=lambda x: (-x[0], x[1]))
    return ranked


def cmd_prepare(a):
    root = _root(a.repo_dir)
    rc = config.load(root)
    if not rc.enabled:
        return _die(f"The PR quiz is not enabled for {root} ({rc.source}).")
    t = _target(root, a.target, a.base)
    repo = gitx.repo_name(root)
    rec = records.load(repo, t.pr, t.branch, t.sha)
    st = store.RepoStore(root)
    started = time.time()
    old = store._read_json(os.path.join(st.dir, "pending", f"{t.sha}.json"))
    if old and started - old.get("at_epoch", 0) < 24 * 3600:
        started = old["at_epoch"]  # a repeated prepare keeps answers already given this round
    pending = {"sha": t.sha, "pr": t.pr, "branch": t.branch, "url": t.url, "title": t.title,
               "base": t.base, "repo": repo, "at_epoch": started, "round": len(rec["rounds"]) + 1}
    store._write_json(os.path.join(st.dir, "pending", f"{t.sha}.json"), pending)
    q = rc["quiz"]
    local = gitx.rev(root, t.sha) is not None
    base = t.base if (t.base or "").startswith(("origin/", "refs/")) or not t.base else f"origin/{t.base}"
    mb = gitx.merge_base(root, base, t.sha) if local and base and gitx.rev(root, base) else None
    if mb:
        diff = f"git -C {root} diff {mb} {t.sha}"
        stats = gitx.file_stats(root, base, t.sha) or []
    elif t.pr:
        diff = f"gh pr diff {t.pr}   (run in {root}; the head commit is not fetched locally)"
        stats = [(p, 0) for p in (t.files or [])]
    else:
        diff = f"git -C {root} show {t.sha}"
        stats = []
    name = f"PR #{t.pr}" if t.pr else f"branch {t.branch or t.sha[:12]}"
    lines = [
        f"PR quiz: {repo} {name}" + (f" ({t.title})" if t.title else ""),
        f"Head commit: {t.sha}",
        f"Round: {pending['round']}" + (" (retake: ask new questions)" if rec["rounds"] else ""),
        f"Settings: {q['questions']} questions, answer mode {q['answer_mode']}, pass mark {q['pass_mark']}/{q['questions']}, "
        f"answer log {'required' if q['require_answer_log'] else 'not required'}.",
        f"Diff: {diff}",
        "",
        "Files, riskiest first (score = changed lines + 50 per risk word in the path):",
    ]
    for score, path, n, note in risk_rank(rc.cfg, stats)[:25]:
        lines.append(f"  {score:5d}  {path}  ({n} lines{', ' + note if note else ''})")
    prev = records.previous_questions(rec)
    if prev:
        lines += ["", "Questions from earlier rounds (do not reuse them or close variants):"]
        lines += [f"  - {p}" for p in prev]
    lines += ["", f"When the round ends, write the round file and run: rkb record --round-file <path>"]
    print("\n".join(lines))
    return 0


# ---- record --------------------------------------------------------------------------------

def _notion_hint(root, rc, mpath):
    n = config.notion_settings(root, rc)
    if not n:
        return []
    out = ["", f"Notion: file this round in the Notion data source {n['data_source']}, following the quiz "
           f"skill's references/notion.md. Record to copy from: {mpath}"]
    if n["project"]:
        out.append(f"Notion project hub for this repo: {n['project']}")
    else:
        out.append(f"Notion project hub: none on file for {' / '.join(n['keys']) or 'this repo'}. " + _hub_lookup_hint(n))
    return out


def _hub_lookup_hint(n):
    if n["projects_data_source"] and n.get("repo_url"):
        return (f"Look it up: query {n['projects_data_source']} for the row whose "
                f"{n['projects_match_property']} is {n['repo_url']}, then save it with "
                "`rkb notion set-project <hub url>` so later rounds find it.")
    return ("Find the repo's project page in Notion, then save it with `rkb notion set-project <hub url>`, "
            "or leave Project empty.")


def cmd_record(a):
    try:
        with open(a.round_file, encoding="utf-8") as f:
            rf = json.load(f)
    except (OSError, ValueError) as e:
        return _die(f"Cannot read the round file: {e}")
    root = _root(a.repo_dir)
    rc = config.load(root)
    if not rc.enabled:
        return _die(f"The PR quiz is not enabled for {root}.")
    sha = str(rf.get("sha") or "")
    st = store.RepoStore(root)
    pending = store._read_json(os.path.join(st.dir, "pending", f"{sha}.json"))
    if not gitx.SHA_RE.match(sha) or not pending:
        return _die(f"No prepared round for commit '{sha}'. Run `rkb prepare <PR|sha>` first and use the full "
                    "sha it prints.")
    rec = records.load(pending["repo"], pending.get("pr"), pending.get("branch"), sha)
    prev = {records._norm(p) for p in records.previous_questions(rec)}
    for q in rf.get("questions") or []:
        if isinstance(q, dict) and records._norm(q.get("question")) in prev:
            return _die(f"'{q.get('question')}' was asked in an earlier round. Retakes need fresh questions.")
    entries = [e for e in store.recent_answers() if e.get("at_epoch", 0) >= pending["at_epoch"] - 5]
    try:
        qs, asked, correct, stopped, passed = records.grade_round(rf, rc["quiz"], entries)
    except records.RoundError as e:
        return _die(f"Round not recorded: {e}")
    for k in ("url", "title"):
        rec[k] = rf.get(k) or rec.get(k) or pending.get(k)
    rec["branch"] = rec.get("branch") or pending.get("branch")
    r = records.add_round(rec, "quiz", sha, asked=asked, correct=correct, stopped=stopped, passed=passed,
                          questions=qs, unasked=rf.get("unasked") or [])
    jpath, mpath = records.save(rec)
    if passed:
        st.write_pass(sha, "pass", score=f"{correct}/{asked}", pr=rec.get("pr"), round=r["n"])
    store.log_event("round", repo=rec["repo"], sha=sha, pr=rec.get("pr"), branch=rec.get("branch"),
                    asked=asked, correct=correct, passed=passed, stopped=stopped,
                    missed_topics=[q.get("topic") for q in qs if q["grade"] != "correct" and q.get("topic")])
    try:
        os.remove(os.path.join(st.dir, "pending", f"{sha}.json"))
    except OSError:
        pass
    q = rc["quiz"]
    out = [f"Round {r['n']}: {correct}/{asked}" + (" (stopped)" if stopped else "") +
           (f" — PASSED (pass mark {q['pass_mark']}/{q['questions']}). The gate will let {sha[:12]} through."
            if passed else f" — not passed (pass mark {q['pass_mark']}/{q['questions']}). Offer a retake with fresh questions.")]
    for item in qs:
        out.append(f"  Q{item['n']}: {item['grade']}" + ("" if item["grade"] == "correct" else f" — right answer: {item['correct']}"))
    out += [f"Record: {mpath}"] + _notion_hint(root, rc, mpath)
    print("\n".join(out))
    return 0


# ---- bypass (user only) --------------------------------------------------------------------

def cmd_bypass(a):
    targets, root = [], None
    if not a.target and not a.repo_dir:
        lb = store.last_block()
        if lb and os.path.isdir(lb.get("root", "")):
            root = lb["root"]
            targets = [gate.Target(**{k: t.get(k) for k in ("sha", "what", "pr", "branch", "base", "url", "title")})
                       for t in lb.get("targets", [])]
    if not targets:
        repo_dir = a.repo_dir
        if a.target and os.path.isdir(os.path.expanduser(a.target)) and not a.repo_dir:
            repo_dir, a.target = a.target, None
        root = _root(os.path.expanduser(repo_dir) if repo_dir else None)
        targets = [_target(root, a.target)]
    st = store.RepoStore(root)
    repo = gitx.repo_name(root)
    for t in targets:
        st.write_pass(t.sha, "bypass", pr=t.pr, reason=a.reason or "")
        rec = records.load(repo, t.pr, t.branch, t.sha)
        if t.url:
            rec["url"] = t.url
        if t.title:
            rec["title"] = t.title
        records.add_round(rec, "bypass", t.sha, reason=a.reason or "")
        records.save(rec)
        store.log_event("bypass", repo=repo, sha=t.sha, pr=t.pr, branch=t.branch, reason=a.reason or "")
        print(f"Quiz bypassed for {repo} " + (f"PR #{t.pr} " if t.pr else "") + f"({t.sha}). Recorded.")
    return 0


# ---- status / stats ------------------------------------------------------------------------

def _git_hook_state(root):
    hooks = gitx.git(root, "rev-parse", "--path-format=absolute", "--git-path", "hooks") or ""
    common = gitx.common_dir(root) or ""
    ours = os.path.join(common, "hooks", "rkb-pre-push")
    if not os.path.isfile(ours):
        return "not installed"
    pre = os.path.join(hooks, "pre-push")
    try:
        with open(pre, encoding="utf-8") as f:
            if "rkb-pre-push" in f.read():
                return f"installed ({pre})"
    except OSError:
        pass
    return f"script at {ours}, but {pre} does not call it"


def cmd_status(a):
    if a.all:
        repos = store.registered_repos()
        if not repos:
            print("No repos seen yet. The gate registers a repo the first time it checks a command there.")
            return 0
        print(f"{'gate':5} {'repo':28} path")
        for path, e in sorted(repos.items(), key=lambda kv: kv[1].get("name", "")):
            state = "?"
            if os.path.isdir(path):
                try:
                    state = "on" if config.load(path).enabled else "off"
                except config.ConfigError:
                    state = "bad"
            print(f"{state:5} {e.get('name', ''):28} {path}")
        return 0
    root = _root(a.repo_dir)
    try:
        rc = config.load(root)
    except config.ConfigError as e:
        print(f"Gate: CONFIG ERROR — {e}\nGated commands in this repo are blocked until it is fixed.")
        return 1
    store.register_repo(root, rc.enabled)
    print(f"Repo: {root} ({gitx.repo_name(root)})")
    print(f"Gate: {'ON' if rc.enabled else 'off'} — {rc.source}")
    if rc.worktree_differs:
        print(f"Note: this checkout's {config.CONFIG_PATH} differs from {rc.base_ref}; changes apply once merged.")
    if rc.enabled:
        c = rc.cfg
        q = c["quiz"]
        print(f"Triggers: {', '.join(c['triggers'])}")
        if "git-push-protected" in c["triggers"]:
            print(f"Protected branches: {', '.join(c['protected_branches'])}; git hook: {_git_hook_state(root)}")
        print(f"Quiz: {q['questions']} questions, {q['answer_mode']}, pass {q['pass_mark']}/{q['questions']}, "
              f"answer log {'required' if q['require_answer_log'] else 'optional'}")
        s = c["skip"]
        print(f"Skip classes: {', '.join(s['classes']) or 'none'}" + (f"; extra globs: {', '.join(s['globs'])}" if s["globs"] else "")
              + (f"; never skip: {', '.join(s['never'])}" if s["never"] else "")
              + (f"; trivial ≤ {s['trivial_max_lines']} lines" if s["trivial_max_lines"] else ""))
        st = store.RepoStore(root)
        try:
            n = len(os.listdir(os.path.join(st.dir, "passes")))
        except OSError:
            n = 0
        print(f"Passes and bypasses stored: {n} ({st.dir})")
    print(f"Records: {config.records_dir()}")
    n = config.notion_settings(root, rc if rc.enabled else None)
    if n:
        print(f"Notion: on — data source {n['data_source']}; project hub {n['project'] or 'not on file (rkb notion)'}")
    else:
        print(f"Notion: off ({config.notion_path()} not enabled, no notion_data_source option)")
    return 0


def cmd_stats(a):
    evs = [e for e in store.events() if not a.repo or e.get("repo") == a.repo]
    by_repo = collections.defaultdict(lambda: collections.Counter())
    prs = collections.defaultdict(dict)
    topics = collections.Counter()
    for e in evs:
        r = e.get("repo", "?")
        c = by_repo[r]
        key = (r, e.get("pr") or e.get("branch") or e.get("sha"))
        if e["kind"] == "round":
            c["rounds"] += 1
            c["rounds_passed"] += bool(e.get("passed"))
            c["asked"] += e.get("asked", 0)
            c["correct"] += e.get("correct", 0)
            st = prs[r].setdefault(key, {"rounds": 0})
            st["rounds"] += 1
            if e.get("passed") and "outcome" not in st:
                st["outcome"] = "pass"
                st["first_try"] = st["rounds"] == 1
            topics.update(e.get("missed_topics") or [])
        elif e["kind"] == "bypass":
            c["bypasses"] += 1
            prs[r].setdefault(key, {"rounds": 0}).setdefault("outcome", "bypass")
        elif e["kind"] == "skip":
            c["skips"] += 1
        elif e["kind"] == "block":
            c["blocks"] += 1
    summary = {}
    for r, c in by_repo.items():
        outcomes = [p.get("outcome") for p in prs[r].values() if p.get("outcome")]
        n_pass, n_byp = outcomes.count("pass"), outcomes.count("bypass")
        summary[r] = {
            "rounds": c["rounds"], "round_pass_rate": round(c["rounds_passed"] / c["rounds"], 2) if c["rounds"] else None,
            "answer_accuracy": round(c["correct"] / c["asked"], 2) if c["asked"] else None,
            "commits_passed": n_pass, "commits_bypassed": n_byp,
            "bypass_rate": round(n_byp / (n_pass + n_byp), 2) if (n_pass + n_byp) else None,
            "first_try_passes": sum(1 for p in prs[r].values() if p.get("first_try")),
            "skips": c["skips"], "blocks": c["blocks"],
        }
    if a.json:
        print(json.dumps({"repos": summary, "missed_topics": topics.most_common()}, indent=2))
        return 0
    if not summary:
        print("No quiz activity recorded yet.")
        return 0
    pct = lambda v: "-" if v is None else f"{round(v * 100)}%"
    print(f"{'repo':24} {'rounds':>6} {'pass%':>6} {'acc%':>5} {'passed':>6} {'bypass':>6} {'byp%':>5} {'skips':>5}")
    for r, s in sorted(summary.items()):
        print(f"{r:24} {s['rounds']:>6} {pct(s['round_pass_rate']):>6} {pct(s['answer_accuracy']):>5} "
              f"{s['commits_passed']:>6} {s['commits_bypassed']:>6} {pct(s['bypass_rate']):>5} {s['skips']:>5}")
    if topics:
        print("\nTopics missed most:")
        for t, n in topics.most_common(10):
            print(f"  {n:3d}  {t}")
    return 0


# ---- init / git hook -----------------------------------------------------------------------

def cmd_init(a):
    root = _root(a.repo_dir)
    path = os.path.join(root, config.CONFIG_PATH)
    if os.path.exists(path) and not a.force:
        return _die(f"{path} already exists (use --force to overwrite).")
    cfg = {"enabled": True, "triggers": a.triggers or config.DEFAULTS["triggers"],
           "quiz": {"answer_mode": a.answer_mode, "questions": a.questions, "pass_mark": a.pass_mark or min(config.DEFAULTS["quiz"]["pass_mark"], a.questions)}}
    config.validate(config._merge(config.DEFAULTS, cfg))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
        f.write("\n")
    print(f"Wrote {path}. Commit it; the gate reads it from the base branch once merged.")
    return 0


HOOK_SCRIPT = """#!/bin/sh
# repo-knowledge-builder: PR quiz gate for pushes to protected branches. Installed by `rkb install-git-hook`.
cli="$(command -v rkb 2>/dev/null)"
[ -n "$cli" ] || cli="$(cat "${XDG_DATA_HOME:-$HOME/.local/share}/repo-knowledge-builder/cli-path" 2>/dev/null)"
if [ -z "$cli" ] || [ ! -x "$cli" ]; then
  echo "PR quiz gate: cannot find rkb (start a Claude Code session with the repo-knowledge-builder plugin once, or remove this hook)." >&2
  exit 1
fi
exec "$cli" git-pre-push "$@"
"""


def cmd_install_git_hook(a):
    root = _root(a.repo_dir)
    common = gitx.common_dir(root)
    ours = os.path.join(common, "hooks", "rkb-pre-push")
    os.makedirs(os.path.dirname(ours), exist_ok=True)
    with open(ours, "w", encoding="utf-8") as f:
        f.write(HOOK_SCRIPT)
    os.chmod(ours, 0o755)
    hooks_path = gitx.git(root, "config", "--get", "core.hooksPath")
    line = '"$(git rev-parse --git-common-dir)/hooks/rkb-pre-push" "$@" || exit 1'
    if hooks_path:
        print(f"Wrote {ours}.\nThis repo uses core.hooksPath={hooks_path}, so add this line near the top of its "
              f"pre-push hook (before anything that reads stdin):\n  {line}")
        return 0
    pre = os.path.join(common, "hooks", "pre-push")
    if os.path.exists(pre):
        with open(pre, encoding="utf-8") as f:
            if "rkb-pre-push" not in f.read():
                print(f"Wrote {ours}.\n{pre} already exists; add this line near its top:\n  {line}")
                return 0
    with open(pre, "w", encoding="utf-8") as f:
        f.write('#!/bin/sh\nexec "$(git rev-parse --git-common-dir)/hooks/rkb-pre-push" "$@"\n')
    os.chmod(pre, 0o755)
    print(f"Installed {pre}. Pushes to {', '.join(config.load(root)['protected_branches']) if config.load(root).enabled else 'protected branches'} now need a quiz pass.")
    return 0


def cmd_git_pre_push(a):
    root = _root()
    try:
        rc = config.load(root)
    except config.ConfigError as e:
        return _die(f"Push blocked: PR quiz config error: {e}")
    if not rc.enabled or "git-push-protected" not in rc["triggers"]:
        sys.stdin.read()
        return 0
    # Only pushes to the repo itself (origin) are gated, not pushes to a fork's main.
    origin_url = gitx.git(root, "remote", "get-url", "origin")
    if origin_url and a.remote != "origin" and gitx.slug(a.url or "") != gitx.slug(origin_url):
        sys.stdin.read()
        return 0
    targets = []
    for line in sys.stdin.read().splitlines():
        parts = line.split()
        if len(parts) != 4:
            continue
        _lref, lsha, rref, rsha = parts
        branch = rref[len("refs/heads/"):] if rref.startswith("refs/heads/") else None
        if not branch or branch not in rc["protected_branches"] or lsha == ZERO:
            continue
        if rsha != ZERO and gitx.rev(root, rsha):
            files = [p for p in (gitx.git(root, "diff", "--no-renames", "--name-only", rsha, lsha) or "").splitlines() if p]
            lines = gitx.changed_lines(root, rsha, lsha)
            base = rsha
        else:
            base = gitx.default_base_ref(root)
            files = gitx.changed_files(root, base, lsha) if base else None
            lines = gitx.changed_lines(root, base, lsha) if base else None
        targets.append(gate.Target(sha=lsha, what=f"push to {branch}", branch=None, base=base,
                                   files=files, lines=lines))
    if not targets:
        return 0
    try:
        for note in gate.check_targets(root, rc, targets):
            print(note, file=sys.stderr)
    except gate.Blocked as b:
        gate.record_block(b)
        print(str(b).replace(" Retry this command.", ""), file=sys.stderr)
        print(f"Outside Claude Code, the user can bypass with: rkb bypass {targets[0].sha} {root}", file=sys.stderr)
        return 1
    return 0


def cmd_notion(a):
    f = config.notion_file()
    if a.action == "set-project":
        if not a.value:
            return _die("Usage: rkb notion set-project <hub url> [--repo owner/name]")
        key = a.repo.strip().lower() if a.repo else ""
        if not key:
            root = _root(a.repo_dir)
            origin = gitx.git(root, "remote", "get-url", "origin")
            key = gitx.slug(origin) if origin else gitx.repo_name(root)
        f["projects"][key] = a.value
        config.save_notion_file(f)
        print(f"Saved Notion project hub for {key}: {a.value} ({config.notion_path()})")
        return 0
    if a.action in ("enable", "disable"):
        if a.action == "enable":
            if a.data_source:
                f["data_source"] = a.data_source
            if a.projects_data_source:
                f["projects_data_source"] = a.projects_data_source
            if not f["data_source"]:
                return _die("Give the quiz records data source: rkb notion enable --data-source collection://...")
        f["enabled"] = a.action == "enable"
        config.save_notion_file(f)
        print(f"Notion filing {'on' if f['enabled'] else 'off'} ({config.notion_path()}).")
        return 0
    root = gitx.toplevel(a.repo_dir or os.getcwd())
    rc = None
    if root:
        try:
            rc = config.load(root)
        except config.ConfigError:
            rc = None
    n = config.notion_settings(root, rc if rc and rc.enabled else None)
    print(f"Settings file: {config.notion_path()}")
    print(json.dumps(f, indent=2, sort_keys=True))
    if not n:
        print("\nNotion filing: off")
        return 0
    print(f"\nNotion filing: on — data source {n['data_source']}")
    if root:
        print(f"This repo ({' / '.join(n['keys'])}): project hub {n['project'] or 'none on file'}")
        if not n["project"]:
            print(_hub_lookup_hint(n))
    return 0


def cmd_check(a):
    words = a.command[1:] if a.command[:1] == ["--"] else a.command
    cmd = " ".join(words)
    try:
        notes = gate.check_command(cmd, os.getcwd())
    except gate.Blocked as b:
        print(f"BLOCK\n{b}")
        return 2
    print("ALLOW" + ("\n" + "\n".join(notes) if notes else ""))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="rkb", description="repo-knowledge-builder: the PR quiz gate.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("prepare")
    s.add_argument("target", nargs="?")
    s.add_argument("--base")
    s.add_argument("-C", "--repo-dir")
    s.set_defaults(fn=cmd_prepare)
    s = sub.add_parser("record")
    s.add_argument("--round-file", required=True)
    s.add_argument("-C", "--repo-dir")
    s.set_defaults(fn=cmd_record)
    s = sub.add_parser("bypass")
    s.add_argument("target", nargs="?")
    s.add_argument("repo_dir", nargs="?")
    s.add_argument("--reason")
    s.set_defaults(fn=cmd_bypass)
    s = sub.add_parser("status")
    s.add_argument("--all", action="store_true")
    s.add_argument("-C", "--repo-dir")
    s.set_defaults(fn=cmd_status)
    s = sub.add_parser("stats")
    s.add_argument("--repo")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_stats)
    s = sub.add_parser("init")
    s.add_argument("--answer-mode", choices=config.ANSWER_MODES, default="choices")
    s.add_argument("--questions", type=int, default=5)
    s.add_argument("--pass-mark", type=int)
    s.add_argument("--triggers", nargs="*", choices=config.TRIGGERS)
    s.add_argument("--force", action="store_true")
    s.add_argument("-C", "--repo-dir")
    s.set_defaults(fn=cmd_init)
    s = sub.add_parser("install-git-hook")
    s.add_argument("-C", "--repo-dir")
    s.set_defaults(fn=cmd_install_git_hook)
    s = sub.add_parser("git-pre-push")
    s.add_argument("remote", nargs="?")
    s.add_argument("url", nargs="?")
    s.set_defaults(fn=cmd_git_pre_push)
    s = sub.add_parser("notion")
    s.add_argument("action", nargs="?", default="show", choices=["show", "set-project", "enable", "disable"])
    s.add_argument("value", nargs="?")
    s.add_argument("--repo", help="owner/name key for set-project (default: this repo's origin)")
    s.add_argument("--data-source")
    s.add_argument("--projects-data-source")
    s.add_argument("-C", "--repo-dir")
    s.set_defaults(fn=cmd_notion)
    s = sub.add_parser("check")
    s.add_argument("command", nargs=argparse.REMAINDER)
    s.set_defaults(fn=cmd_check)
    a = p.parse_args(argv)
    try:
        return a.fn(a)
    except config.ConfigError as e:
        return _die(f"Config error: {e}")
    except gate.Blocked as e:
        return _die(str(e))
