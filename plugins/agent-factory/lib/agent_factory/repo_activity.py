"""Tier "all": the user's activity on every pull request and issue of the project's GitHub repository.

Read-only, `gh api` REST calls only. Records:
- user_review: the user's reviews of pull requests the factory did not open;
- third_party_comment: other people's and bots' review comments on the user's own pull requests
  (only when the third_party switch is on);
- issue_outcome: an issue the user closed as not planned, or a bug traced to factory work.
Cursors (factory_work): "all:since" (the start of the last clean run) and "all:reported"
(what was already recorded, so nothing is recorded twice).
Everything read from GitHub is untrusted text. What the user's login wrote is marked trust "account",
not "user": the user's own agents post, review and close issues under the same login."""
from __future__ import annotations

import datetime
import json
import re
import subprocess

from . import events, factory_work, projects
from .util import AFError, now_iso

MARKER = "<!-- agent-factory -->"
LOOKBACK_DAYS = 30
PER_PAGE = 50
MAX_PAGES = 10
MAX_REPORTED = 2000
MAX_TEXT = 1500
MAX_COMMENT = 500
MAX_COMMENTS = 20

GITHUB_RE = re.compile(
    r"^(?:(?:https?|ssh|git)://(?:[^@/]+@)?github\.com[:/]|git@github\.com:|github\.com[:/])"
    r"([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+?)(?:\.git)?/?$"
)
PR_URL_RE = re.compile(r"https://github\.com/([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+)/pull/(\d+)")
SUGGESTION_RE = re.compile(r"```suggestion[^\n]*\n(.*?)```", re.S)
SHA_RE = re.compile(r"\b[0-9a-f]{7,40}\b")
REF_RE = re.compile(r"(?<![\w/])#(\d+)\b")
BUG_WORDS = ("bug", "regression", "defect")


def github_slug(url):
    """(owner, repo) for a GitHub remote URL in https, ssh or scp form, else None."""
    m = GITHUB_RE.match((url or "").strip())
    return (m.group(1), m.group(2)) if m else None


def _gh(args):
    cmd = ["gh", "api"] + list(args)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)
    except FileNotFoundError:
        raise AFError("gh is not installed; this tier needs the GitHub CLI")
    except subprocess.SubprocessError as e:
        raise AFError(f"gh api failed: {e}")
    if r.returncode != 0:
        raise AFError(f"gh api {args[0] if args else ''} failed: {r.stderr.strip()[:300]}")
    return r.stdout


def _objects(args):
    """Every JSON object in a list endpoint's output (one --jq '.[]' line each)."""
    out = []
    for line in _gh(list(args) + ["--jq", ".[]"]).splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if isinstance(o, dict):
            out.append(o)
    return out


def _pages(path, params, newer_than=None, time_field="updated_at"):
    """Items of a list endpoint, page by page, stopping once an item is older than newer_than."""
    items = []
    for page in range(1, MAX_PAGES + 1):
        got = _objects([f"{path}?{params}&per_page={PER_PAGE}&page={page}"])
        items.extend(got)
        if len(got) < PER_PAGE:
            break
        if newer_than and (got[-1].get(time_field) or "") < newer_than:
            break
    return items


def _login(o):
    return ((o or {}).get("user") or {}).get("login") or ""


def _is_bot(o):
    u = (o or {}).get("user") or {}
    return u.get("type") == "Bot" or str(u.get("login") or "").endswith("[bot]")


def _clip(s, n):
    return " ".join(str(s or "").split())[:n]


def _hunk_tail(h, n=6):
    return "\n".join(str(h or "").splitlines()[-n:])[:600]


def _comment_meta(c):
    body = c.get("body") or ""
    m = SUGGESTION_RE.search(body)
    return {
        "path": c.get("path"),
        "line": c.get("line") or c.get("original_line"),
        "diff_hunk": _hunk_tail(c.get("diff_hunk")),
        "suggestion": m.group(1)[:MAX_COMMENT] if m else None,
        "body": _clip(body, MAX_COMMENT),
    }


def _utc(days_ago):
    d = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days_ago)
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


class _Reported:
    """Keys of what was already recorded; saved after each event so a failed run doesn't repeat it."""

    def __init__(self, key):
        self.key = key
        v = factory_work.get_cursor(key, "all:reported", [])
        self.items = [str(x) for x in v] if isinstance(v, list) else []
        self.seen = set(self.items)

    def has(self, k):
        return k in self.seen

    def add(self, k):
        self.seen.add(k)
        self.items.append(k)
        del self.items[:-MAX_REPORTED]
        factory_work.set_cursor(self.key, "all:reported", self.items)


def _factory_refs(key, owner, repo):
    """What counts as factory work in this repo: PR numbers, PR URLs, commit shas."""
    from . import prs

    full = f"{owner}/{repo}".lower()
    numbers, urls, shas = set(), set(), set()

    def add_url(u):
        m = PR_URL_RE.search(u or "")
        if m and f"{m.group(1)}/{m.group(2)}".lower() == full:
            numbers.add(int(m.group(3)))
            urls.add(m.group(0).lower())

    for tkey, entry in (prs.tracked() or {}).items():
        base, _, num = str(tkey).partition("#")
        if base.lower() == full and num.isdigit():
            numbers.add(int(num))
        add_url((entry or {}).get("url"))
    for h in factory_work.handbacks(key):
        add_url(h.get("pr"))
        if h.get("sha"):
            shas.add(str(h["sha"]).lower())
    for m in factory_work.merges(key):
        add_url(m.get("pr"))
        for f in ("merge_sha", "head_sha"):
            if m.get(f):
                shas.add(str(m[f]).lower())
    return numbers, urls, shas


def _reviews(api, number, since, me):
    """The user's reviews and review comments on a pull request after since."""
    reviews = [r for r in _objects([f"{api}/pulls/{number}/reviews?per_page=100"])
               if (r.get("submitted_at") or "") > since and MARKER not in (r.get("body") or "")]
    comments = [c for c in _objects([f"{api}/pulls/{number}/comments?per_page=100&since={since}"])
                if (c.get("created_at") or "") > since and MARKER not in (c.get("body") or "")]
    return reviews, comments


def _scan_prs(project, owner, repo, me, since, reported, lines):
    key = project["key"]
    api = f"repos/{owner}/{repo}"
    third_party = projects.vcs_allows(project, "third_party")
    fnumbers, furls, _ = _factory_refs(key, owner, repo)
    n_user = n_third = 0
    for pr in _pages(api + "/pulls", "state=all&sort=updated&direction=desc", since):
        if (pr.get("updated_at") or "") <= since:
            break
        number = pr.get("number")
        url = pr.get("html_url") or f"https://github.com/{owner}/{repo}/pull/{number}"
        if number in fnumbers or url.lower() in furls:
            continue
        author = _login(pr)
        own = author == me
        title = _clip(pr.get("title"), 200)
        reviews, comments = _reviews(api, number, since, me)
        if not own:
            mine_r = [r for r in reviews if _login(r) == me]
            mine_c = [c for c in comments if _login(c) == me]
            if not mine_r and not mine_c:
                continue
            latest = max([r.get("submitted_at") or "" for r in mine_r] +
                         [c.get("created_at") or "" for c in mine_c])
            rk = f"review:{number}:{latest}"
            if reported.has(rk):
                continue
            mine_r.sort(key=lambda r: r.get("submitted_at") or "")
            state = (mine_r[-1].get("state") if mine_r else "COMMENTED") or "COMMENTED"
            cm = [_comment_meta(c) for c in mine_c[:MAX_COMMENTS]]
            words = " / ".join(x for x in [_clip(r.get("body"), MAX_COMMENT) for r in mine_r] +
                               [x["body"] for x in cm] if x)[:MAX_TEXT]
            text = f"The user reviewed PR #{number} {title} by {author} ({owner}/{repo}): {state}."
            if words:
                text += f" Their comments: {words}"
            events.add_event("user_review", text, project=key, meta={
                "url": url, "repo": f"{owner}/{repo}", "number": number, "title": title,
                "author": author, "own_pr": False, "review_state": state, "comments": cm,
                "trust": "account"})
            reported.add(rk)
            n_user += 1
        elif third_party:
            oc = [c for c in comments if _login(c) != me]
            orv = [r for r in reviews if _login(r) != me and (r.get("body") or "").strip()]
            if not oc and not orv:
                continue
            latest = max([r.get("submitted_at") or "" for r in orv] +
                         [c.get("created_at") or "" for c in oc])
            rk = f"tpc:{number}:{latest}"
            if reported.has(rk):
                continue
            authors, bots = [], {}
            for o in oc + orv:
                who = _login(o)
                if who and who not in authors:
                    authors.append(who)
                    bots[who] = _is_bot(o)
            cm = [dict(_comment_meta(c), author=_login(c)) for c in oc[:MAX_COMMENTS]]
            cm += [{"author": _login(r), "review_state": r.get("state"),
                    "body": _clip(r.get("body"), MAX_COMMENT)} for r in orv[:MAX_COMMENTS]]
            trust = "bot" if authors and all(bots.values()) else "third_party"
            words = " / ".join(f"{c['author']}: {c['body']}" for c in cm if c.get("body"))[:MAX_TEXT]
            text = (f"{', '.join(authors)} commented on the user's own PR #{number} {title} "
                    f"({owner}/{repo}). Comments: {words}")
            events.add_event("third_party_comment", text, project=key, meta={
                "url": url, "repo": f"{owner}/{repo}", "number": number, "title": title,
                "authors": authors, "bot": bots, "comments": cm, "own_pr": True, "trust": trust})
            reported.add(rk)
            n_third += 1
    if n_user:
        lines.append(f"{n_user} review{'s' if n_user != 1 else ''} by the user recorded")
    if n_third:
        lines.append(f"{n_third} third-party comment group{'s' if n_third != 1 else ''} on the user's PRs recorded")


def _issue_comments(api, number):
    return _objects([f"{api}/issues/{number}/comments?per_page=100"])


def _scan_issues(project, owner, repo, me, since, reported, lines):
    key = project["key"]
    api = f"repos/{owner}/{repo}"
    third_party = projects.vcs_allows(project, "third_party")
    n_np = n_bug = 0

    # Closed as not planned by the user.
    for it in _pages(api + "/issues", f"state=closed&since={since}&sort=updated&direction=desc", since):
        if "pull_request" in it or it.get("state_reason") != "not_planned":
            continue
        number = it.get("number")
        rk = f"issue:{number}:not_planned"
        if reported.has(rk):
            continue
        closer = _login({"user": it.get("closed_by")})
        if not closer:
            try:
                closer = _login({"user": json.loads(_gh([f"{api}/issues/{number}"])).get("closed_by")})
            except ValueError:
                closer = ""
        if closer != me:
            continue
        closed_at = it.get("closed_at") or ""
        if closed_at and closed_at <= since:
            continue
        mine = [c for c in _issue_comments(api, number) if _login(c) == me
                and MARKER not in (c.get("body") or "") and (c.get("body") or "").strip()]
        reason = _clip(mine[-1].get("body"), MAX_COMMENT) if mine else ""
        title = _clip(it.get("title"), 200)
        labels = [l.get("name") for l in it.get("labels") or [] if isinstance(l, dict)]
        text = f"The user closed issue #{number} {title} ({owner}/{repo}) as not planned."
        if reason:
            text += f" Their reason: {reason}"
        events.add_event("issue_outcome", text, project=key, meta={
            "type": "not_planned", "url": it.get("html_url"), "number": number, "title": title,
            "labels": labels, "reason": reason, "trust": "account"})
        reported.add(rk)
        n_np += 1

    # Bugs traced to factory work.
    fnumbers, furls, fshas = _factory_refs(key, owner, repo)
    if fnumbers or furls or fshas:
        for it in _pages(api + "/issues", f"state=all&since={since}&sort=updated&direction=desc", since):
            if "pull_request" in it:
                continue
            labels = [str(l.get("name") or "") for l in it.get("labels") or [] if isinstance(l, dict)]
            if not any(w in l.lower() for l in labels for w in BUG_WORDS):
                continue
            number = it.get("number")
            rk = f"issue:{number}:bug"
            if reported.has(rk):
                continue
            opened_by = _login(it)
            by_user = opened_by == me
            if not by_user and not third_party:
                continue
            text = (it.get("body") or "")
            if it.get("comments"):
                text += "\n" + "\n".join(c.get("body") or "" for c in _issue_comments(api, number))
            low = text.lower()
            refs = []
            for m in PR_URL_RE.finditer(text):
                if f"{m.group(1)}/{m.group(2)}".lower() == f"{owner}/{repo}".lower() \
                        and m.group(0).lower() in furls:
                    refs.append(m.group(0))
            for m in REF_RE.finditer(text):
                n = int(m.group(1))
                if n in fnumbers and n != number:
                    refs.append(f"#{n}")
            for m in SHA_RE.finditer(low):
                if any(s.startswith(m.group(0)) for s in fshas):
                    refs.append(m.group(0))
            refs = list(dict.fromkeys(refs))
            if not refs:
                continue
            title = _clip(it.get("title"), 200)
            events.add_event(
                "issue_outcome",
                f"Issue #{number} {title} ({owner}/{repo}), opened by {opened_by}, is labelled as a bug "
                f"and refers to factory work: {', '.join(refs)}.",
                project=key, meta={
                    "type": "bug_from_factory_work", "url": it.get("html_url"), "number": number,
                    "title": title, "factory_refs": refs, "opened_by": opened_by,
                    "trust": "account" if by_user else "third_party"})
            reported.add(rk)
            n_bug += 1
    if n_np:
        lines.append(f"{n_np} issue{'s' if n_np != 1 else ''} closed as not planned")
    if n_bug:
        lines.append(f"{n_bug} bug{'s' if n_bug != 1 else ''} traced to factory work")


def sync(project: dict):
    """project: the loaded project dict. Returns (lines, failed)."""
    if not isinstance(project, dict) or not project.get("key"):
        return ["no project to read"], False
    if not projects.vcs_allows(project, "all"):
        return ["skipped: the project is not at level all"], False
    slug = github_slug(project.get("remote") or "")
    if not slug:
        return ["skipped: the project has no GitHub remote, so pull requests and issues can't be read"], False
    owner, repo = slug
    key = project["key"]
    started = now_iso()
    since = factory_work.get_cursor(key, "all:since") or _utc(LOOKBACK_DAYS)
    lines = []
    try:
        me = _gh(["user", "--jq", ".login"]).strip()
        if not me:
            raise AFError("could not tell who the GitHub user is")
        reported = _Reported(key)
        _scan_prs(project, owner, repo, me, since, reported, lines)
        _scan_issues(project, owner, repo, me, since, reported, lines)
    except AFError as e:
        return lines + [f"could not read {owner}/{repo} from GitHub ({e}); will retry from the same point"], True
    factory_work.set_cursor(key, "all:since", started)
    if not lines:
        lines.append("nothing new")
    return lines, False
