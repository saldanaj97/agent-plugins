"""Project keys and the registry.

A project's data lives in its main checkout, at <root>/.agent-factory/ (project.json,
lessons/, queue/, signals/), hidden from git through .git/info/exclude. The data folder's
projects.json maps each key to its root so commands run anywhere can find it."""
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


def _write_registry(reg: dict) -> None:
    write_json(paths.registry_file(), dict(sorted(reg.items())))


def registered(key, cwd=None) -> bool:
    """True when the project's project.json exists: in cwd's clone when cwd is a clone of
    this project (another clone being registered doesn't count), else where the registry
    points. A clone found registered but missing from the registry (a reset data folder)
    is added back, unless the registry points at another clone that is still registered."""
    if not key:
        return False
    r = repo_root(cwd) if cwd else None
    if r is not None and project_key_for_root(r) == key:
        data = read_json(paths.folder_in(r) / "project.json")
        if not (isinstance(data, dict) and data.get("key") == key):
            return False
        reg = paths.load_registry()
        cur = reg.get(key)
        if cur != str(r) and not (cur and (paths.folder_in(cur) / "project.json").is_file()):
            paths.ensure_layout()
            with locked(paths.lock_file()):
                reg = paths.load_registry()
                reg[key] = str(r)
                _write_registry(reg)
        return True
    try:
        return project_file(key).is_file()
    except AFError:
        return False


def load_project(key: str):
    try:
        return read_json(project_file(key))
    except AFError:
        return None


def list_projects():
    out = []
    for key in sorted(paths.load_registry()):
        data = load_project(key)
        if isinstance(data, dict):
            out.append(data)
    return out


def _exclude(root: Path) -> None:
    """Hide the project folder from git in this clone only: nothing in the repository changes."""
    common = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], root)
    if not common:
        return
    line = "/" + "/".join(paths.PROJECT_FOLDER) + "/"
    f = Path(common) / "info" / "exclude"
    try:
        text = f.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    if line in text.splitlines():
        return
    f.parent.mkdir(parents=True, exist_ok=True)
    sep = "" if not text or text.endswith("\n") else "\n"
    with open(f, "a", encoding="utf-8") as fh:
        fh.write(sep + "# agent-factory: this project's lessons, queue and signals\n" + line + "\n")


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
    pd = paths.folder_in(r)
    with locked(paths.lock_file()):
        reg = paths.load_registry()
        other = reg.get(key)
        if other and other != str(r) and (paths.folder_in(other) / "project.json").is_file():
            raise AFError(
                f"{key} is already registered in another clone, {other}. The factory keeps one "
                f"registered clone per repository: run `agent-factory project remove` there first "
                f"(its lessons stay in its folder)."
            )
        data = read_json(pd / "project.json")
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
        for sub in ("lessons", "queue", "signals"):
            (pd / sub).mkdir(parents=True, exist_ok=True)
        # Ignored from inside too, so the folder stays out of git even if .git/info/exclude
        # can't be written.
        if not (pd / ".gitignore").is_file():
            (pd / ".gitignore").write_text("*\n", encoding="utf-8")
        write_json(pd / "project.json", data)
        reg[key] = str(r)
        _write_registry(reg)
    _exclude(r)
    return data


def remove_project(key: str, purge: bool = False, cwd=None) -> list:
    """Unregister a project: its hooks stop recording and roles stop getting its lessons.

    Without purge only project.json and the registry entry go, so lessons, the queue and
    signals stay in the project's folder and a later init picks them up again. With purge
    the whole folder goes. Returns the paths removed."""
    import shutil

    paths.check_key(key)
    if key == paths.USER_BUCKET:
        raise AFError("the user bucket is not a project")
    reg = paths.load_registry()
    if cwd and project_key(cwd) == key:
        root = str(repo_root(cwd))
    else:
        root = reg.get(key)
    pd = paths.folder_in(root) if root else None
    if not registered(key, cwd=cwd) and not (purge and pd is not None and pd.exists()):
        raise AFError(f"project {key} is not registered")
    removed = []
    with locked(paths.lock_file()):
        if purge and pd is not None and pd.is_dir():
            shutil.rmtree(pd)
            removed.append(str(pd))
        elif pd is not None and (pd / "project.json").is_file():
            (pd / "project.json").unlink()
            removed.append(str(pd / "project.json"))
        if reg.get(key) == root:
            del reg[key]
            _write_registry(reg)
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
