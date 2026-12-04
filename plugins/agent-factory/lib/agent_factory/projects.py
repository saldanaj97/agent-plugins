"""Project keys and the project registry (D/projects/<key>/project.json)."""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path

from . import paths
from .util import AFError, locked, now_iso, read_json, write_json

TRACKERS = ("local", "linear", "github")
FIELDS = ("name", "about", "root", "remote", "tracker.kind", "tracker.linear_team", "tracker.linear_project",
          "vcs.level", "vcs.third_party", "auto_merge")
AUTO_MERGE = ("off", "low", "medium")

# How much of the project's version control history the factory may learn from. Off unless the
# user opts in. Each level includes the ones before it:
#   local        git history in the clone: the user's commits on factory work, reverts and fixes
#   factory-prs  GitHub reviews, comments and checks on pull requests the factory opened
#   all          every pull request and issue in the repository
# third_party is a separate switch: comments from other people and bots (evidence only).
VCS_LEVELS = ("off", "local", "factory-prs", "all")
VCS_TIERS = VCS_LEVELS[1:] + ("third_party",)


def _git(args, cwd):
    try:
        r = subprocess.run(
            ["git", *args], cwd=str(cwd), capture_output=True, text=True,
            stdin=subprocess.DEVNULL, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return r.stdout.strip()


def repo_root(cwd):
    """The main worktree root for cwd: the parent of the git common dir. None outside git."""
    if not cwd or not os.path.isdir(str(cwd)):
        return None
    common = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], cwd)
    if not common:
        return None
    return Path(common).parent


def remote_url(root):
    url = _git(["config", "--get", "remote.origin.url"], root)
    return url or None


def slugify(s: str) -> str:
    s = re.sub(r"[^a-z0-9-]+", "-", s.lower())
    return re.sub(r"-+", "-", s).strip("-")


def remote_slug(url: str) -> str:
    """owner-repo for a remote URL (https, ssh, scp-style or a path)."""
    u = url.strip().rstrip("/")
    if u.endswith(".git"):
        u = u[:-4]
    u = re.sub(r"^[a-z][a-z0-9+.-]*://", "", u)
    u = u.replace(":", "/")
    parts = [p for p in u.split("/") if p]
    return slugify("-".join(parts[-2:]))


def project_key_for_root(root):
    """The project key for a repo root (any path inside the repo works). None outside git."""
    r = repo_root(root)
    if r is None:
        return None
    url = remote_url(r)
    if url:
        slug = remote_slug(url)
        if slug:
            return slug
    base = slugify(r.name) or "repo"
    return base + "-" + hashlib.sha1(str(r).encode("utf-8")).hexdigest()[:6]


def project_key(cwd):
    return project_key_for_root(cwd)


def project_file(key: str) -> Path:
    return paths.project_dir(key) / "project.json"


def registered(key) -> bool:
    if not key:
        return False
    try:
        return project_file(key).is_file()
    except AFError:
        return False


def load_project(key: str):
    return read_json(project_file(key))


def list_projects():
    out = []
    d = paths.projects_dir()
    if not d.is_dir():
        return out
    for p in sorted(d.iterdir()):
        data = read_json(p / "project.json")
        if isinstance(data, dict):
            out.append(data)
    return out


def _tracker(value, current=None):
    t = dict(current or {"kind": "local", "linear_team": None, "linear_project": None})
    for k in ("kind", "linear_team", "linear_project"):
        t.setdefault(k, "local" if k == "kind" else None)
    if value is None:
        return t
    if isinstance(value, str):
        value = {"kind": value}
    if not isinstance(value, dict):
        raise AFError("tracker must be a kind or a dict")
    for k, v in value.items():
        if k not in ("kind", "linear_team", "linear_project"):
            raise AFError(f"unknown tracker field: {k}")
        if v is not None:
            t[k] = v
    if t["kind"] not in TRACKERS:
        raise AFError(f"tracker kind must be one of {', '.join(TRACKERS)}")
    return t


def _vcs(value, current=None):
    v = dict(current or {})
    v.setdefault("level", "off")
    v.setdefault("third_party", False)
    if value is None:
        return v
    if isinstance(value, str):
        value = {"level": value}
    if not isinstance(value, dict):
        raise AFError("vcs must be a level or a dict")
    for k, x in value.items():
        if k == "level":
            if x not in VCS_LEVELS:
                raise AFError(f"vcs level must be one of {', '.join(VCS_LEVELS)}")
            v["level"] = x
        elif k == "third_party":
            v["third_party"] = _bool(x)
        else:
            raise AFError(f"unknown vcs field: {k}")
    return v


def _bool(x) -> bool:
    if isinstance(x, bool):
        return x
    s = str(x).strip().lower()
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off", "none", "null", ""):
        return False
    raise AFError(f"not a yes/no value: {x!r}")


def vcs_settings(project) -> dict:
    """The project's version control learning settings: {"level", "third_party"}.

    project is a key or a loaded project dict. Unregistered or unknown: level off."""
    data = project if isinstance(project, dict) else (load_project(project) if registered(project) else None)
    if not isinstance(data, dict):
        return _vcs(None)
    try:
        return _vcs(None, data.get("vcs"))
    except AFError:
        return _vcs(None)


def vcs_allows(project, tier: str) -> bool:
    """Whether the user opted this project in to tier: local, factory-prs, all or third_party.

    third_party also needs at least factory-prs, since there is nothing to read without it."""
    if tier not in VCS_TIERS:
        raise AFError(f"vcs tier must be one of {', '.join(VCS_TIERS)}")
    v = vcs_settings(project)
    rank = VCS_LEVELS.index(v["level"]) if v["level"] in VCS_LEVELS else 0
    if tier == "third_party":
        return bool(v["third_party"]) and rank >= VCS_LEVELS.index("factory-prs")
    return rank >= VCS_LEVELS.index(tier)


def init_project(root, name=None, about=None, tracker=None, key=None, vcs=None) -> dict:
    """Register the project at root. Idempotent: an existing project.json is updated."""
    r = repo_root(root)
    if key is None:
        if r is None:
            raise AFError(f"not a git repository: {root}")
        key = project_key_for_root(r)
    paths.check_key(key)
    if r is None:
        r = Path(os.path.abspath(str(root)))
    paths.ensure_layout()
    with locked(paths.lock_file()):
        data = load_project(key)
        if isinstance(data, dict):
            if name is not None:
                data["name"] = name
            if about is not None:
                data["about"] = about
            data["tracker"] = _tracker(tracker, data.get("tracker"))
            data["vcs"] = _vcs(vcs, data.get("vcs"))
            data["root"] = str(r)
            url = remote_url(r)
            if url:
                data["remote"] = url
        else:
            url = remote_url(r)
            data = {
                "key": key,
                "name": name or (_repo_name(url) if url else r.name),
                "root": str(r),
                "remote": url,
                "about": about or "",
                "created": now_iso(),
                "tracker": _tracker(tracker),
                "vcs": _vcs(vcs),
            }
        pd = paths.project_dir(key)
        (pd / "lessons").mkdir(parents=True, exist_ok=True)
        (pd / "queue").mkdir(parents=True, exist_ok=True)
        write_json(pd / "project.json", data)
    return data


def remove_project(key: str, purge: bool = False) -> list:
    """Unregister a project: its hooks stop recording and roles stop getting its lessons.

    Without purge only project.json goes, so lessons, the queue and signals stay and a
    later init picks them up again. With purge the project's folder and its signals go too.
    Returns the paths removed."""
    import shutil

    paths.check_key(key)
    if key == paths.USER_BUCKET:
        raise AFError("the user bucket is not a project")
    pd = paths.project_dir(key)
    ev = paths.events_dir() / key
    if not registered(key) and not (purge and (pd.exists() or ev.exists())):
        raise AFError(f"project {key} is not registered")
    removed = []
    with locked(paths.lock_file()):
        if purge:
            for p in (pd, ev):
                if p.is_dir():
                    shutil.rmtree(p)
                    removed.append(str(p))
        else:
            f = project_file(key)
            if f.is_file():
                f.unlink()
                removed.append(str(f))
    return removed


def _repo_name(url: str) -> str:
    u = url.strip().rstrip("/")
    if u.endswith(".git"):
        u = u[:-4]
    return re.split(r"[/:]", u)[-1]


def set_field(key: str, field: str, value) -> dict:
    if field in ("linear_team", "linear_project", "kind"):
        field = "tracker." + field
    if field == "tracker":
        field = "tracker.kind"
    if field not in FIELDS:
        raise AFError(f"unknown field {field!r}; one of: {', '.join(FIELDS)}")
    if field == "level":
        field = "vcs.level"
    if field == "third_party":
        field = "vcs.third_party"
    if isinstance(value, str) and value.lower() in ("null", "none", "") and not field.startswith("vcs."):
        value = None if field != "about" else ""
    with locked(paths.lock_file()):
        data = load_project(key)
        if not isinstance(data, dict):
            raise AFError(f"project {key} is not registered; run: agent-factory project init")
        if field.startswith("tracker."):
            sub = field.split(".", 1)[1]
            t = _tracker(None, data.get("tracker"))
            if sub == "kind":
                if value not in TRACKERS:
                    raise AFError(f"tracker kind must be one of {', '.join(TRACKERS)}")
            t[sub] = value
            data["tracker"] = t
        elif field.startswith("vcs."):
            data["vcs"] = _vcs({field.split(".", 1)[1]: value}, data.get("vcs"))
        elif field == "auto_merge":
            # Which risk tiers lead-eng may merge without asking (review gate). Setting it again also
            # re-arms agent merges after a tripwire, so the time is recorded.
            if value not in AUTO_MERGE:
                raise AFError(f"auto_merge must be one of {', '.join(AUTO_MERGE)}")
            data["auto_merge"] = value
            data["auto_merge_set_at"] = now_iso()
        else:
            data[field] = value
        write_json(project_file(key), data)
    return data


def project_for_repo_slug(slug: str):
    """The registered project whose remote is owner-repo slug, if any."""
    for p in list_projects():
        if p.get("key") == slug or (p.get("remote") and remote_slug(p["remote"]) == slug):
            return p.get("key")
    return None


REPO_FOLDER = ".agent-factory"


def _merge_signals(src_file: Path, dst_file: Path) -> None:
    """Append src_file's events that dst_file lacks, in src_file's order, under the same
    lock add_event takes, so an event recorded meanwhile is never lost. Lines that aren't
    events with an id are copied as they are."""
    import fcntl
    import json

    def eid(line):
        try:
            ev = json.loads(line)
        except ValueError:
            return None
        return ev.get("id") if isinstance(ev, dict) else None

    new = [l for l in src_file.read_text(encoding="utf-8", errors="surrogateescape").splitlines() if l.strip()]
    dst_file.parent.mkdir(parents=True, exist_ok=True)
    with open(dst_file, "a+", encoding="utf-8", errors="surrogateescape") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            f.seek(0)
            have = {eid(l) for l in f.read().splitlines()} - {None}
            add = [l for l in new if eid(l) is None or eid(l) not in have]
            if add:
                f.seek(0, os.SEEK_END)
                f.write("".join(l + "\n" for l in add))
                f.flush()
                os.fsync(f.fileno())
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    src_file.unlink()


def _migrate_one(key: str, root: str) -> tuple:
    """Move one project's 0.3.0 folder back. Returns (done, what happened)."""
    import shutil

    if not Path(root).is_dir():
        return False, "repository not found; kept in projects.json until it is back"
    src = Path(root) / REPO_FOLDER
    if not src.is_dir():
        return True, "nothing to move"
    dst = paths.projects_dir() / key
    for sub in ("lessons", "queue"):
        (dst / sub).mkdir(parents=True, exist_ok=True)
        if (src / sub).is_dir():
            for f in sorted((src / sub).iterdir()):
                if f.is_file() and not (dst / sub / f.name).exists():
                    shutil.move(str(f), str(dst / sub / f.name))
    if (src / "project.json").is_file() and not (dst / "project.json").exists():
        shutil.move(str(src / "project.json"), str(dst / "project.json"))
    if (src / "signals").is_dir():
        for f in sorted((src / "signals").glob("*.jsonl")):
            _merge_signals(f, paths.events_dir() / key / f.name)
    left = sorted(str(p.relative_to(src)) for p in src.rglob("*") if p.is_file() and p.name != ".gitignore")
    if left:
        return False, "kept in the repository, not moved: " + ", ".join(left)
    shutil.rmtree(src)
    return True, "moved; repository folder removed"


def migrate_repo_folders() -> list:
    """Move project data that version 0.3.0 kept inside repositories back to the data folder.

    0.3.0 stored each project at <repo>/.agent-factory/ (project.json, lessons/, queue/,
    signals/) and listed the repositories in <data dir>/projects.json. This moves each one to
    <data dir>/projects/<key>/ and its signals to <data dir>/events/<key>/, never overwriting a
    file that is already there. A repository folder is removed once nothing of the user's is
    left in it; projects.json goes once every listed project is done, and stays while a
    repository is missing or a file couldn't move, so a later session start tries again.
    Returns (key, repo root, what happened) for each project. Safe to run again."""
    import json

    reg_file = paths.data_dir() / "projects.json"
    if not reg_file.is_file():
        return []
    out, pending = [], False
    paths.ensure_layout()
    with locked(paths.lock_file(), timeout=10) as got:
        if not got:
            return []
        # Read under the lock: another session may have finished the move meanwhile.
        try:
            reg = json.loads(reg_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(reg, dict):
            return []
        for key, root in sorted(reg.items()):
            if not isinstance(root, str) or not os.path.isabs(root) or not paths.KEY_RE.match(key or ""):
                continue
            try:
                done, what = _migrate_one(key, root)
            except Exception as e:  # one project's failure must not stop the others
                done, what = False, f"failed: {e}"
            pending = pending or not done
            out.append((key, root, what))
        if not pending:
            reg_file.unlink(missing_ok=True)
    return out
