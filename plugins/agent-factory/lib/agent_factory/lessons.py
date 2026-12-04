"""Lessons: one Markdown file each, with the trust rules the CLI enforces."""
from __future__ import annotations

import re
import secrets
import time
from pathlib import Path

from . import paths
from .projects import registered
from .util import AFError, atomic_write, locked, now_iso, parse_iso, read_doc, read_json, write_doc, write_json

ROLES = (
    "chief", "lead-eng", "lead-product", "lead-design", "lead-marketing", "lead-ops", "lead-research",
    "worker-implementer", "worker-tester", "worker-reviewer", "worker-verifier", "worker-writer", "worker-brand",
    "worker-risk", "brain",
)
# A role that does other roles' jobs also gets their lessons: the verifier tests and reviews
# in one pass, so a lesson written for the tester or the reviewer applies to it too.
ROLE_INHERITS = {"worker-verifier": ("worker-tester", "worker-reviewer")}
SCOPES = ("user", "project")
STATUSES = ("active", "trial", "proposed", "retired")
SOURCES = ("stated", "inferred", "imported")
FIELD_ORDER = (
    "id", "scope", "project", "roles", "status", "source", "safety", "loosens", "confirmations",
    "contradictions", "evidence", "created", "updated", "last_applied", "asked",
)
# The hard limits. A lesson that loosens one of these waits for the user (proposed), even when
# the user stated it: these are the calls the factory never makes on its own. Anything else the
# user states outright is in force at once.
HARD_LIMITS = {
    "push": "pushing or opening pull requests without asking",
    "merge": "merging without asking",
    "deploy": "deploying, publishing or releasing",
    "skip-review": "skipping review",
    "skip-checks": "skipping tests or other checks before handing work back",
    "permissions": "wider permissions, tools or sandbox access",
    "delete": "deleting data, branches or files outside the change",
    "external": "messages, posts or provider changes outside this machine",
}
PROMOTE_AT = 3
CONTEXT_LIMIT = 30
CONTEXT_HEADER = "Learned preferences from past work with this user. Follow them unless your task says otherwise:"
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
SESSION_STATE_DAYS = 14
EXPORT_START = "<!-- agent-factory:lessons start -->"
EXPORT_END = "<!-- agent-factory:lessons end -->"


# Role names before 0.2.0, when leads and workers got rank prefixes. Lessons written
# with them, and legacy imports, keep matching.
OLD_ROLES = {
    "eng-lead": "lead-eng", "product-lead": "lead-product", "design-lead": "lead-design",
    "marketing-lead": "lead-marketing", "ops-lead": "lead-ops",
    "implementer": "worker-implementer", "tester": "worker-tester", "reviewer": "worker-reviewer",
    "mkt-writer": "worker-writer", "mkt-brand": "worker-brand",
}


def bare_role(role: str) -> str:
    role = (role or "").strip()
    if role.startswith("agent-factory:"):
        role = role.split(":", 1)[1]
    return OLD_ROLES.get(role, role)


def norm_roles(roles):
    if roles is None:
        return ["all"]
    if isinstance(roles, str):
        roles = roles.split(",")
    out = []
    for r in roles:
        r = bare_role(str(r))
        if r and r not in out:
            out.append(r)
    if not out or "all" in out:
        return ["all"]
    return out


def unknown_roles(roles):
    return [r for r in roles if r != "all" and r not in ROLES]


def _one_line(s: str) -> str:
    return " ".join((s or "").split())


def _body(rule: str, why) -> str:
    why = (why or "").strip()
    return rule + ("\n\nWhy: " + why if why else "")


def _split_body(body: str):
    lines = body.strip("\n").splitlines()
    rule, i = "", 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i < len(lines):
        rule = lines[i].strip()
        i += 1
    rest = "\n".join(lines[i:]).strip()
    if rest.startswith("Why:"):
        rest = rest[4:].strip()
    return rule, rest


def _load(path: Path) -> dict:
    meta, body = read_doc(path)
    if not meta:
        raise AFError(f"not a lesson file: {path}")
    rule, why = _split_body(body)
    d = {k: meta.get(k) for k in FIELD_ORDER}
    for k, v in meta.items():
        if k not in d:
            d[k] = v
    d["roles"] = norm_roles(d.get("roles"))
    d["evidence"] = list(d.get("evidence") or [])
    d["confirmations"] = int(d.get("confirmations") or 0)
    d["contradictions"] = int(d.get("contradictions") or 0)
    d["safety"] = bool(d.get("safety"))
    d["rule"] = rule
    d["why"] = why
    d["path"] = str(path)
    return d


def _save(lesson: dict) -> None:
    meta = {k: lesson.get(k) for k in FIELD_ORDER}
    write_doc(lesson["path"], meta, _body(lesson["rule"], lesson.get("why")))


def _dir_for(scope: str, project):
    return paths.user_lessons_dir() if scope == "user" else paths.project_lessons_dir(project)


def _all_files(project=None, all_projects=False, include_user=True):
    files = []
    if include_user:
        files += sorted(paths.user_lessons_dir().glob("*.md"))
    keys = []
    if all_projects:
        pd = paths.projects_dir()
        if pd.is_dir():
            keys = sorted(p.name for p in pd.iterdir() if p.is_dir())
    elif project:
        keys = [paths.check_key(project)]
    for k in keys:
        files += sorted(paths.project_lessons_dir(k).glob("*.md"))
    return files


def find(lesson_id: str) -> Path:
    if not ID_RE.match(lesson_id or ""):
        raise AFError(f"not a lesson id: {lesson_id!r}")
    p = paths.user_lessons_dir() / (lesson_id + ".md")
    if p.is_file():
        return p
    pd = paths.projects_dir()
    if pd.is_dir():
        for d in sorted(pd.iterdir()):
            p = d / "lessons" / (lesson_id + ".md")
            if p.is_file():
                return p
    raise AFError(f"no lesson {lesson_id}")


def get_lesson(lesson_id: str) -> dict:
    return _load(find(lesson_id))


def add_lesson(rule, why=None, scope="user", project=None, roles=("all",), source="stated",
               status=None, safety=False, evidence=(), created=None, loosens=None) -> str:
    """Add a lesson and return its id. status=None applies the trust defaults.

    loosens names the hard limit (HARD_LIMITS) the rule loosens; it makes the lesson a safety
    lesson. safety=True without loosens is the older, unnamed form and is treated the same."""
    if loosens is not None:
        loosens = str(loosens).strip().lower() or None
    if loosens is not None and loosens not in HARD_LIMITS:
        raise AFError(f"loosens must be one of {', '.join(HARD_LIMITS)}")
    if loosens:
        safety = True
    rule = _one_line(rule)
    if not rule:
        raise AFError("a lesson needs a rule")
    if scope not in SCOPES:
        raise AFError(f"scope must be one of {', '.join(SCOPES)}")
    if source not in SOURCES:
        raise AFError(f"source must be one of {', '.join(SOURCES)}")
    if scope == "project":
        if not project:
            raise AFError("a project lesson needs a project (run inside a registered project or pass --project)")
        paths.check_key(project)
        if not registered(project):
            raise AFError(f"project {project} is not registered; run: agent-factory project init")
    else:
        project = None
    safety = bool(safety)
    default = "proposed" if safety else {"stated": "active", "inferred": "trial", "imported": "active"}[source]
    if status is None:
        status = default
    if status not in STATUSES:
        raise AFError(f"status must be one of {', '.join(STATUSES)}")
    if safety and status == "active":
        raise AFError("a safety lesson starts as proposed; only the user can make it active (lesson accept)")
    if source == "inferred" and status == "active":
        raise AFError("an inferred lesson starts on trial; it becomes active after confirmations")
    created = created or now_iso()
    stamp = parse_iso(created)
    if stamp is None:
        raise AFError(f"not an ISO time: {created}")
    paths.ensure_layout()
    d = _dir_for(scope, project)
    with locked(paths.lock_file()):
        while True:
            lid = "l-" + stamp.strftime("%Y%m%d") + "-" + secrets.token_hex(3)
            path = d / (lid + ".md")
            if not path.exists():
                break
        lesson = {
            "id": lid, "scope": scope, "project": project, "roles": norm_roles(roles),
            "status": status, "source": source, "safety": safety, "loosens": loosens, "confirmations": 0,
            "contradictions": 0, "evidence": [str(e) for e in (evidence or []) if str(e).strip()],
            "created": created, "updated": now_iso(), "last_applied": None, "asked": None,
            "rule": rule, "why": why, "path": str(path),
        }
        _save(lesson)
    return lid


def list_lessons(scope=None, status=None, role=None, project=None, all_projects=False):
    """Lessons as dicts (frontmatter fields + rule, why, path): user ones plus the project's."""
    out = []
    for f in _all_files(project=project, all_projects=all_projects):
        try:
            l = _load(f)
        except (AFError, OSError):
            continue
        if scope and l.get("scope") != scope:
            continue
        if status and l.get("status") != status:
            continue
        if role:
            r = bare_role(role)
            wanted = (r,) + ROLE_INHERITS.get(r, ())
            if "all" not in l["roles"] and not any(w in l["roles"] for w in wanted):
                continue
        out.append(l)
    return out


def _update(lesson_id: str, fn):
    with locked(paths.lock_file()):
        l = _load(find(lesson_id))
        msg = fn(l)
        l["updated"] = now_iso()
        _save(l)
    return l, msg


def set_lesson(lesson_id, status=None, rule=None, why=None, roles=None, by_user=False):
    def fn(l):
        if status is not None:
            if status not in STATUSES:
                raise AFError(f"status must be one of {', '.join(STATUSES)}")
            if status != l["status"] and not by_user:
                if status == "active":
                    what = "a safety lesson" if l["safety"] else "a lesson"
                    raise AFError(f"only the user can make {what} active (use --by-user on the user's explicit word)")
                if status == "retired" and l["status"] == "active":
                    raise AFError("retiring an active lesson needs --by-user; use lesson contradict to send it to the user")
                if status != "retired":
                    raise AFError(f"only the user can move a lesson to {status}; without --by-user the only change is retiring it")
            l["status"] = status
        if (rule is not None or roles is not None) and not by_user and (l["status"] != "trial" or l["safety"]):
            raise AFError("only the user can change the wording or roles of a lesson that isn't a plain trial lesson (use --by-user on the user's explicit word)")
        if rule is not None:
            r = _one_line(rule)
            if not r:
                raise AFError("a lesson needs a rule")
            l["rule"] = r
        if why is not None:
            l["why"] = why
        if roles is not None:
            l["roles"] = norm_roles(roles)
        return f"{l['id']}: {l['status']}"
    return _update(lesson_id, fn)


def _add_evidence(l, evidence):
    if evidence:
        for e in ([evidence] if isinstance(evidence, str) else evidence):
            for part in str(e).split(","):
                part = part.strip()
                if part and part not in l["evidence"]:
                    l["evidence"].append(part)


def confirm(lesson_id, evidence=None):
    def fn(l):
        l["confirmations"] += 1
        _add_evidence(l, evidence)
        if (l["status"] == "trial" and not l["safety"]
                and l["confirmations"] >= PROMOTE_AT and l["contradictions"] == 0):
            l["status"] = "active"
            return f"{l['id']}: promoted to active ({l['confirmations']} confirmations)"
        return f"{l['id']}: {l['status']}, {l['confirmations']} confirmations, {l['contradictions']} contradictions"
    return _update(lesson_id, fn)


def contradict(lesson_id, evidence=None):
    def fn(l):
        l["contradictions"] += 1
        _add_evidence(l, evidence)
        if l["status"] == "trial":
            l["status"] = "retired"
            return f"{l['id']}: retired (contradicted on trial)"
        if l["status"] == "active":
            l["status"] = "proposed"
            l["asked"] = None  # a fresh question for the user in their next session
            return f"{l['id']}: proposed (contradicted while active; the user decides)"
        return f"{l['id']}: {l['status']}, {l['contradictions']} contradictions"
    return _update(lesson_id, fn)


def accept(lesson_id):
    return set_lesson(lesson_id, status="active", by_user=True)


def forget(lesson_id):
    return set_lesson(lesson_id, status="retired", by_user=True)


def promote(lesson_id):
    """Move a project lesson to user scope."""
    paths.ensure_layout()
    with locked(paths.lock_file()):
        old = find(lesson_id)
        l = _load(old)
        if l["scope"] == "user":
            raise AFError(f"{lesson_id} is already a user lesson")
        l["scope"] = "user"
        l["project"] = None
        l["updated"] = now_iso()
        l["path"] = str(paths.user_lessons_dir() / old.name)
        _save(l)
        old.unlink()
    return l


def context_text(role, project=None) -> str:
    """The injection text for a role, empty when nothing applies. Updates last_applied."""
    r = bare_role(role)
    proj = project if (project and paths.KEY_RE.match(project) and paths.project_lessons_dir(project).is_dir()) else None
    picked = []
    for l in list_lessons(role=r or None, project=proj):
        if l["status"] not in ("active", "trial"):
            continue
        if not r and "all" not in l["roles"]:
            continue
        picked.append(l)
    if not picked:
        return ""
    picked = _sorted_limited(picked)
    lines = [CONTEXT_HEADER] + [_bullet(l) for l in picked]
    _touch_applied([l["id"] for l in picked])
    return "\n".join(lines)


def _sorted_limited(picked):
    picked.sort(key=lambda l: (
        0 if l["status"] == "active" else 1,
        0 if l["scope"] == "project" else 1,
        str(l.get("created") or ""),
    ))
    return picked[:CONTEXT_LIMIT]


def _in_scope(project):
    return project if (project and paths.KEY_RE.match(project) and paths.project_lessons_dir(project).is_dir()) else None


def session_lessons(project=None):
    """The lessons that apply to the main session: every active and trial lesson in scope
    (yours and the project's), whatever its roles, except those written only for the brain."""
    picked = [l for l in list_lessons(project=_in_scope(project))
              if l["status"] in ("active", "trial") and set(l["roles"]) != {"brain"}]
    return _sorted_limited(picked)


def _bullet(l):
    return "- " + l["rule"] + (" (on trial)" if l["status"] == "trial" else "")


def _session_state_path(session_id):
    if not isinstance(session_id, str) or not SESSION_RE.match(session_id):
        return None
    return paths.state_dir() / "sessions" / (session_id + ".json")


def _snapshot(picked):
    return {l["id"]: {"status": l["status"], "rule": l["rule"]} for l in picked}


def _prune_session_state(directory):
    cutoff = time.time() - SESSION_STATE_DAYS * 86400
    try:
        for f in directory.glob("*.json"):
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
            except OSError:
                continue
    except OSError:
        pass


def _save_session_state(path, picked, line):
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, {"lessons": _snapshot(picked), "status_line": line or ""})


def session_context_text(project=None, session_id=None, status_line="", *, claude_workflow=True) -> str:
    """The injection text for the main session, empty when nothing applies. Updates
    last_applied. With a session id it also records what was injected, so that
    session_refresh_text can tell later what changed."""
    picked = session_lessons(project)
    if session_id:
        path = _session_state_path(session_id)
        if path:
            try:
                _prune_session_state(path.parent)
                _save_session_state(path, picked, status_line)
            except OSError:
                pass
    lines = []
    if picked:
        _touch_applied([l["id"] for l in picked])
        lines = [CONTEXT_HEADER] + [_bullet(l) for l in picked]
    ask = ask_text(project) if claude_workflow else ""
    if ask:
        lines.append(ask)
    return "\n".join(lines)


def session_refresh_text(project, session_id, status_line="", *, claude_workflow=True) -> str:
    """What changed for this session since it last loaded lessons, empty when nothing did.
    status_line is shown once, when it differs from the last one shown. A session with no
    saved state (it started before this was recorded) gets a baseline and no text."""
    path = _session_state_path(session_id)
    if not path:
        return ""
    picked = session_lessons(project)
    state = read_json(path, None)
    if not isinstance(state, dict):
        try:
            _save_session_state(path, picked, status_line)
        except OSError:
            pass
        return ""
    old = state.get("lessons") if isinstance(state.get("lessons"), dict) else {}
    new = _snapshot(picked)
    shown_line = state.get("status_line") or ""
    parts = []
    if new != old:
        changed = [l for l in picked if new[l["id"]] != old.get(l["id"])]
        gone = [(old[i], i) for i in old if i not in new]
        parts.append("Learned preferences changed since this session last loaded them.")
        if changed:
            parts.append("New or changed, follow them:")
            parts += [_bullet(l) for l in changed]
        if gone:
            parts.append("No longer apply, stop following them:")
            parts += ["- " + str((o or {}).get("rule") or i) for o, i in gone]
        if claude_workflow:
            parts.append("If you are the chief of staff in this session, pass what concerns a running lead to it with SendMessage.")
        _touch_applied([l["id"] for l in changed])
    if status_line and status_line != shown_line:
        parts.append(status_line)
        shown_line = status_line
    ask = ask_text(project) if claude_workflow else ""
    if ask:
        parts.append(ask)
    if not parts:
        return ""
    try:
        _save_session_state(path, picked, shown_line)
    except OSError:
        pass
    return "\n".join(parts)


def export_markdown(project=None) -> str:
    """The active lessons in scope as Markdown bullets, for an AGENTS.md Standing rules section."""
    picked = [l for l in list_lessons(project=_in_scope(project))
              if l["status"] == "active" and set(l["roles"]) != {"brain"}]
    return "\n".join("- " + l["rule"] for l in _sorted_limited(picked))


def write_export(path, bullets) -> str:
    """Put bullets between the managed markers in the file at path, under its
    `## Standing rules` heading. Text outside the markers is never touched. Returns the new text."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8") if path.exists() else ""
    except OSError as exc:
        raise AFError(f"cannot read {path}: {exc}")
    block = EXPORT_START + "\n" + (bullets + "\n" if bullets else "") + EXPORT_END
    a, b = text.find(EXPORT_START), text.find(EXPORT_END)
    if a >= 0 and b > a:
        new = text[:a] + block + text[b + len(EXPORT_END):]
    elif a >= 0 or b >= 0:
        raise AFError(f"{path} has an unmatched agent-factory lessons marker; fix or remove it first")
    else:
        m = re.search(r"^##[ \t]+Standing rules[ \t]*$", text, re.MULTILINE)
        if m:
            tail = text[m.end():].lstrip("\n")
            new = text[:m.end()] + "\n\n" + block + ("\n\n" + tail if tail else "\n")
        else:
            base = text.rstrip("\n")
            new = (base + "\n\n" if base else "") + "## Standing rules\n\n" + block + "\n"
    if new != text:
        atomic_write(path, new)
    return new


def _touch_applied(ids):
    """Best effort: a hook must not hang on the lock, so give up after two seconds."""
    try:
        with locked(paths.lock_file(), timeout=2) as ok:
            if not ok:
                return
            now = now_iso()
            for lid in ids:
                try:
                    l = _load(find(lid))
                except (AFError, OSError):
                    continue
                l["last_applied"] = now
                _save(l)
    except OSError:
        pass


# ---------- asking the user about proposed lessons, once, in the session ----------

def _waits_because(l):
    limit = l.get("loosens")
    if limit:
        return "it loosens a hard limit: " + HARD_LIMITS.get(limit, limit)
    if l.get("safety"):
        return "it loosens a limit"
    if l.get("contradictions"):
        return "a later signal of the user's went against it"
    return "it waits for the user's word"


def pending_asks(project=None):
    """Proposed lessons in scope that the user hasn't been asked about in a session yet."""
    return [l for l in list_lessons(project=_in_scope(project))
            if l["status"] == "proposed" and not l.get("asked")]


def ask_text(project=None, mark=True) -> str:
    """Text telling the main session to ask the user, once, about each proposed lesson it
    hasn't asked about yet; empty when there is none. mark=True records that it was asked,
    so no later session asks again (the status line still counts it until it is answered)."""
    waiting = pending_asks(project)
    if not waiting:
        return ""
    lines = [
        "Learned preferences that wait for the user's answer. Ask the user once about each, at a natural "
        "break in this turn (before you start, or when you finish), in one question per lesson with the "
        "options Accept, Edit and Skip. Use your question tool if you have one. Act only on their answer:",
    ]
    for l in waiting:
        lines.append(f"- {l['id']}: \"{l['rule']}\" (waits because {_waits_because(l)})")
    lines += [
        "On Accept: `agent-factory lesson accept <id>`. On Edit, with the user's wording: "
        "`agent-factory lesson set <id> --rule \"<their wording>\" --status active --by-user`. "
        "On Skip, or no answer: change nothing; it stays waiting for /agent-factory:brain.",
    ]
    if mark:
        mark_asked([l["id"] for l in waiting])
    return "\n".join(lines)


def mark_asked(ids):
    """Best effort, like _touch_applied: never hang a hook on the lock."""
    try:
        with locked(paths.lock_file(), timeout=2) as ok:
            if not ok:
                return
            now = now_iso()
            for lid in ids:
                try:
                    l = _load(find(lid))
                except (AFError, OSError):
                    continue
                l["asked"] = now
                _save(l)
    except OSError:
        pass
