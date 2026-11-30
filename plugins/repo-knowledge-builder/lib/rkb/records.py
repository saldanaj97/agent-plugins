"""Quiz records: one JSON + Markdown pair per PR, rounds appended.

Files: <records dir>/<repo>/pr-<n>.{json,md}, or branch-<name>.{json,md} before the PR exists
(merged into the PR's file once its number is known). The JSON is the source; the Markdown is
rendered from it on every write.
"""

import json
import os
import re
from datetime import date

from . import config, store

IDK = "I don't know (counts as a miss)"


def _safe(name):
    return re.sub(r"[^A-Za-z0-9._-]+", "-", name or "unknown").strip("-") or "unknown"


def paths(repo, pr=None, branch=None, sha=None):
    """pr-<n>, else branch-<name>, else commit-<sha12>."""
    d = os.path.join(config.records_dir(), _safe(repo))
    if pr:
        stem = f"pr-{pr}"
    elif branch:
        stem = f"branch-{_safe(branch)}"
    else:
        stem = f"commit-{(sha or 'unknown')[:12]}"
    return os.path.join(d, stem + ".json"), os.path.join(d, stem + ".md")


def load(repo, pr=None, branch=None, sha=None):
    """The PR's record. A branch record made before the PR existed is adopted; its files are
    removed only when the adopted record is saved."""
    jpath, _ = paths(repo, pr, branch, sha)
    rec = store._read_json(jpath)
    if rec:
        return rec
    if pr and branch:
        bj, bm = paths(repo, None, branch)
        rec = store._read_json(bj)
        if rec:
            rec["pr"] = pr
            rec["_adopted"] = [bj, bm]
            return rec
    return {"repo": repo, "pr": pr, "branch": branch, "sha": sha, "url": None, "title": None, "rounds": []}


def save(rec):
    adopted = rec.pop("_adopted", [])
    jpath, mpath = paths(rec["repo"], rec.get("pr"), rec.get("branch"), rec.get("sha"))
    store._write_json(jpath, rec)
    with open(mpath, "w", encoding="utf-8") as f:
        f.write(render(rec))
    for p in adopted:
        if p not in (jpath, mpath):
            try:
                os.remove(p)
            except OSError:
                pass
    return jpath, mpath


def totals(rec):
    quiz = [r for r in rec["rounds"] if r.get("kind") == "quiz"]
    return {
        "rounds": len(rec["rounds"]),
        "asked": sum(r.get("asked", 0) for r in quiz),
        "correct": sum(r.get("correct", 0) for r in quiz),
        "passed": any(r.get("passed") for r in quiz),
        "bypassed": any(r.get("kind") == "bypass" for r in rec["rounds"]),
        "topics": sorted({q.get("topic") for r in quiz for q in r.get("questions", []) if q.get("topic")}),
    }


def round_heading(r):
    if r.get("kind") == "bypass":
        return f"Round {r['n']} ({r['date']}): bypassed"
    return f"Round {r['n']} ({r['date']}): {r['correct']}/{r['asked']}"


def render(rec):
    t = totals(rec)
    name = f"PR #{rec['pr']}" if rec.get("pr") else f"branch {rec.get('branch')}"
    title = rec.get("title") or name
    out = [f"# Quiz: {title}", ""]
    meta = [f"Repo: {rec['repo']}", name]
    if rec.get("url"):
        meta.append(rec["url"])
    if rec.get("branch"):
        meta.append(f"branch `{rec['branch']}`")
    out += [" · ".join(meta), ""]
    scores = ", ".join(
        "bypassed" if r.get("kind") == "bypass" else f"{r['correct']}/{r['asked']}" + (" (stopped)" if r.get("stopped") else "")
        for r in rec["rounds"])
    status = "passed" if t["passed"] else ("bypassed" if t["bypassed"] else "not passed")
    out += [f"> **{t['rounds']} round(s):** {scores or 'none'}. **Result:** {status}.", ""]
    for r in rec["rounds"]:
        out.append(f"## {round_heading(r)}")
        out.append("")
        if r.get("commit"):
            out += [f"Commit `{r['commit']}`", ""]
        if r.get("kind") == "bypass":
            out += ["The user bypassed the quiz for this commit." + (f" Reason: {r['reason']}" if r.get("reason") else ""), ""]
            continue
        if r.get("stopped"):
            out += ["The user stopped this round; no pass.", ""]
        for q in r.get("questions", []):
            out.append(f"### Q{q['n']}" + (f" ({q['topic']})" if q.get("topic") else ""))
            out.append("")
            out.append(f"**Question:** {q['question']}")
            out.append("")
            if q.get("choices"):
                out.append("**Choices:** " + " · ".join(q["choices"]))
                out.append("")
            out.append(f"**Answer:** {q.get('answer') or '(none)'}")
            out.append("")
            out.append(f"**Grade:** {'correct' if q.get('grade') == 'correct' else 'miss'}")
            out.append("")
            out.append(f"**Correct answer:** {q.get('correct', '')}")
            out.append("")
            if q.get("why"):
                out.append(f"**Why:** {q['why']}")
                out.append("")
            if q.get("proof"):
                out.append("**Proof:**")
                out.append("")
                for p in q["proof"]:
                    out.append(f"- `{p.get('ref', '')}`" + (f": `{p['quote']}`" if p.get("quote") else ""))
                out.append("")
        if r.get("unasked"):
            out.append("**Planned but not asked:**")
            out.append("")
            for u in r["unasked"]:
                out.append(f"- {u.get('question', '')}" + (f" ({u['reason']})" if u.get("reason") else ""))
            out.append("")
    misses = [(r["n"], q) for r in rec["rounds"] if r.get("kind") == "quiz"
              for q in r.get("questions", []) if q.get("grade") != "correct"]
    if misses:
        out += ["## Study next", ""]
        for n, q in misses:
            topic = f"{q['topic']}: " if q.get("topic") else ""
            out.append(f"- R{n} Q{q['n']}: {topic}{q.get('correct', '')}")
        out.append("")
    return "\n".join(out)


# ---- verifying and grading a round -------------------------------------------------------

class RoundError(Exception):
    pass


def _norm(s):
    return re.sub(r"\s+", " ", str(s or "")).strip().casefold()


def logged_answer(question, entries):
    """The newest captured answer to this exact question text, or None."""
    want = _norm(question)
    for e in reversed(entries):
        answers = e.get("answers") or {}
        for k, v in answers.items():
            if _norm(k) == want:
                return v if isinstance(v, str) else ", ".join(map(str, v)) if isinstance(v, list) else str(v)
    return None


def grade_round(rf, quiz_cfg, entries):
    """Validate a round file against the captured answers and grade it.

    Returns (questions, asked, correct, stopped, passed). Raises RoundError.
    """
    qs = rf.get("questions")
    if not isinstance(qs, list) or not qs:
        raise RoundError("the round file has no questions")
    mode = quiz_cfg["answer_mode"]
    need_log = quiz_cfg["require_answer_log"]
    out, correct = [], 0
    stopped = bool(rf.get("stopped"))
    for i, q in enumerate(qs, 1):
        if not isinstance(q, dict) or not q.get("question"):
            raise RoundError(f"question {i} has no question text")
        answer = logged_answer(q["question"], entries)
        if answer is None:
            if need_log:
                raise RoundError(
                    f"Q{i}: no answer to this exact question text was captured from AskUserQuestion. Ask every "
                    "quiz question through AskUserQuestion (header 'Quiz N') and copy the question text exactly "
                    "into the round file.")
            answer = q.get("answer")
        if _norm(answer) == "stop" or _norm(answer).startswith("stop the quiz"):
            stopped = True
            break
        item = {"n": i, "question": q["question"], "answer": answer, "topic": q.get("topic"),
                "correct": q.get("correct"), "why": q.get("why"), "proof": q.get("proof") or []}
        if mode == "choices":
            choices = q.get("choices")
            if not isinstance(choices, list) or q.get("correct") not in choices:
                raise RoundError(f"Q{i}: in choices mode, 'choices' must list the options and include 'correct'")
            item["choices"] = choices
            ok = _norm(answer) == _norm(q["correct"])
        else:
            if q.get("grade") not in ("correct", "miss"):
                raise RoundError(f"Q{i}: in free-text mode, set 'grade' to 'correct' or 'miss'")
            ok = q["grade"] == "correct" and _norm(answer) not in ("", _norm(IDK), "i don't know")
        item["grade"] = "correct" if ok else "miss"
        correct += ok
        out.append(item)
    asked = len(out)
    passed = (not stopped) and asked >= quiz_cfg["questions"] and correct >= quiz_cfg["pass_mark"]
    return out, asked, correct, stopped, passed


def add_round(rec, kind, commit, **fields):
    n = len(rec["rounds"]) + 1
    r = {"n": n, "kind": kind, "date": date.today().isoformat(), "commit": commit, **fields}
    rec["rounds"].append(r)
    return r


def previous_questions(rec):
    return [q["question"] for r in rec["rounds"] for q in r.get("questions", [])]


def all_records():
    root = config.records_dir()
    out = []
    try:
        repos = os.listdir(root)
    except OSError:
        return out
    for repo in repos:
        d = os.path.join(root, repo)
        if not os.path.isdir(d):
            continue
        for n in os.listdir(d):
            if n.endswith(".json"):
                r = store._read_json(os.path.join(d, n))
                if isinstance(r, dict) and "rounds" in r:
                    out.append(r)
    return out


def dumps(obj):
    return json.dumps(obj, indent=2)
