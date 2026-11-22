"""Lessons: one Markdown file each, with the trust rules the CLI enforces."""
from __future__ import annotations

import re
import secrets
from pathlib import Path

from . import paths
from .projects import registered
from .util import AFError, locked, now_iso, parse_iso, read_doc, write_doc

ROLES = (
    "chief", "lead-eng", "lead-product", "lead-design", "lead-marketing", "lead-ops",
    "worker-implementer", "worker-tester", "worker-reviewer", "worker-writer", "worker-brand", "brain",
)
SCOPES = ("user", "project")
STATUSES = ("active", "trial", "proposed", "retired")
SOURCES = ("stated", "inferred", "imported")
FIELD_ORDER = (
    "id", "scope", "project", "roles", "status", "source", "safety", "confirmations",
    "contradictions", "evidence", "created", "updated", "last_applied",
)
PROMOTE_AT = 3
CONTEXT_LIMIT = 30
CONTEXT_HEADER = "Learned preferences from past work with this user. Follow them unless your task says otherwise:"
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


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
        keys = sorted(paths.load_registry())
    elif project:
        keys = [paths.check_key(project)]
    for k in keys:
        d = paths.project_dir_or_none(k)
        if d is not None:
            files += sorted((d / "lessons").glob("*.md"))
    return files


def find(lesson_id: str) -> Path:
    if not ID_RE.match(lesson_id or ""):
        raise AFError(f"not a lesson id: {lesson_id!r}")
    p = paths.user_lessons_dir() / (lesson_id + ".md")
    if p.is_file():
        return p
    for key in sorted(paths.load_registry()):
        d = paths.project_dir_or_none(key)
        p = d / "lessons" / (lesson_id + ".md") if d is not None else None
        if p is not None and p.is_file():
            return p
    raise AFError(f"no lesson {lesson_id}")


def get_lesson(lesson_id: str) -> dict:
    return _load(find(lesson_id))


def add_lesson(rule, why=None, scope="user", project=None, roles=("all",), source="stated",
               status=None, safety=False, evidence=(), created=None) -> str:
    """Add a lesson and return its id. status=None applies the trust defaults."""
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
            "status": status, "source": source, "safety": safety, "confirmations": 0,
            "contradictions": 0, "evidence": [str(e) for e in (evidence or []) if str(e).strip()],
            "created": created, "updated": now_iso(), "last_applied": None,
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
            if "all" not in l["roles"] and r not in l["roles"]:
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
    pd = paths.project_dir_or_none(project) if (project and paths.KEY_RE.match(project)) else None
    proj = project if (pd is not None and (pd / "lessons").is_dir()) else None
    picked = []
    for l in list_lessons(role=r or None, project=proj):
        if l["status"] not in ("active", "trial"):
            continue
        if not r and "all" not in l["roles"]:
            continue
        picked.append(l)
    if not picked:
        return ""
    picked.sort(key=lambda l: (
        0 if l["status"] == "active" else 1,
        0 if l["scope"] == "project" else 1,
        str(l.get("created") or ""),
    ))
    picked = picked[:CONTEXT_LIMIT]
    lines = [CONTEXT_HEADER]
    for l in picked:
        lines.append("- " + l["rule"] + (" (on trial)" if l["status"] == "trial" else ""))
    _touch_applied([l["id"] for l in picked])
    return "\n".join(lines)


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
