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
FIELDS = ("name", "about", "root", "remote", "tracker.kind", "tracker.linear_team", "tracker.linear_project")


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


def init_project(root, name=None, about=None, tracker=None, key=None) -> dict:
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
    if isinstance(value, str) and value.lower() in ("null", "none", ""):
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


def migrate_repo_folders() -> list:
    """Move project data that version 0.3.0 kept inside repositories back to the data folder.

    0.3.0 stored each project at <repo>/.agent-factory/ (project.json, lessons/, queue/,
    signals/) and listed the repositories in <data dir>/projects.json. This moves each one to
    <data dir>/projects/<key>/ and its signals to <data dir>/events/<key>/, never overwriting a
    file that is already there. A repository folder is removed once nothing of the user's is
    left in it; projects.json goes once every listed project is moved. Returns
    (key, repo folder, what happened) for each project it found. Safe to run again."""
    import json
    import shutil

    from .util import atomic_write

    reg_file = paths.data_dir() / "projects.json"
    if not reg_file.is_file():
        return []
    out, pending = [], False
    paths.ensure_layout()
    with locked(paths.lock_file()):
        # Read under the lock: another session may have finished the move meanwhile.
        try:
            reg = json.loads(reg_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(reg, dict):
            return []
        for key, root in sorted(reg.items()):
            if not isinstance(root, str) or not paths.KEY_RE.match(key or ""):
                continue
            src = Path(root) / REPO_FOLDER
            if not src.is_dir():
                out.append((key, str(src), "nothing to move"))
                continue
            dst = paths.projects_dir() / key
            kept = []
            for sub in ("lessons", "queue"):
                (dst / sub).mkdir(parents=True, exist_ok=True)
                if (src / sub).is_dir():
                    for f in sorted((src / sub).iterdir()):
                        if f.is_file() and not (dst / sub / f.name).exists():
                            shutil.move(str(f), str(dst / sub / f.name))
                        elif f.is_file():
                            kept.append(f"{sub}/{f.name}")
            if (src / "project.json").is_file():
                if not (dst / "project.json").exists():
                    shutil.move(str(src / "project.json"), str(dst / "project.json"))
                else:
                    kept.append("project.json")
            if (src / "signals").is_dir():
                ev = paths.events_dir() / key
                ev.mkdir(parents=True, exist_ok=True)
                for f in sorted((src / "signals").glob("*.jsonl")):
                    t = ev / f.name
                    # Merge by event id, ordered by time. A line that isn't an event with an
                    # id is kept as it is, never dropped.
                    seen, lines = set(), []
                    for part in ((t.read_text(encoding="utf-8") if t.exists() else ""), f.read_text(encoding="utf-8")):
                        for line in part.splitlines():
                            if not line.strip():
                                continue
                            try:
                                ev_ = json.loads(line)
                            except ValueError:
                                ev_ = None
                            eid = ev_.get("id") if isinstance(ev_, dict) else None
                            if eid in seen:
                                continue
                            if eid:
                                seen.add(eid)
                            ts = ev_.get("ts") if isinstance(ev_, dict) else None
                            lines.append((ts if isinstance(ts, str) else "", line))
                    lines.sort(key=lambda x: x[0])
                    atomic_write(t, "".join(l + "\n" for _, l in lines))
                    f.unlink()
            leftovers = [p for p in src.rglob("*") if p.is_file() and p.name != ".gitignore"]
            if not leftovers:
                shutil.rmtree(src)
                out.append((key, str(src), "moved; repository folder removed"))
            else:
                pending = True
                out.append((key, str(src), "moved; kept because these already exist in the data folder: " + ", ".join(kept or [str(p.relative_to(src)) for p in leftovers])))
        if not pending:
            reg_file.unlink(missing_ok=True)
    return out
