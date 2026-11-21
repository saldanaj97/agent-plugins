"""Where the data lives. data_dir() is the single resolver."""
from __future__ import annotations

import os
import re
from pathlib import Path

from .util import AFError, atomic_write

VERSION = "1"
KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
USER_BUCKET = "_user"


def _clean(p: str) -> Path:
    return Path(os.path.abspath(os.path.expanduser(p.strip())))


def pointer_file() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME", "").strip() or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "agent-factory" / "data_dir"


def data_dir() -> Path:
    """AGENT_FACTORY_DATA, CLAUDE_PLUGIN_OPTION_DATA_DIR, CLAUDE_PLUGIN_DATA, the pointer file, ~/.agent-factory."""
    for name in ("AGENT_FACTORY_DATA", "CLAUDE_PLUGIN_OPTION_DATA_DIR", "CLAUDE_PLUGIN_DATA"):
        value = os.environ.get(name, "")
        if value.strip():
            return _clean(value)
    try:
        with open(pointer_file(), encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    return _clean(line)
    except OSError:
        pass
    return Path(os.path.expanduser("~")) / ".agent-factory"


def write_pointer(d=None) -> Path:
    """Record the data dir in the pointer file (the SessionStart hook calls this)."""
    d = Path(d) if d is not None else data_dir()
    p = pointer_file()
    try:
        if p.read_text(encoding="utf-8").strip() == str(d):
            return p
    except OSError:
        pass
    atomic_write(p, str(d) + "\n")
    return p


def ensure_layout(d=None) -> Path:
    d = Path(d) if d is not None else data_dir()
    for sub in ("user/lessons", "projects", "events", "state"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    v = d / "VERSION"
    if not v.exists():
        atomic_write(v, VERSION + "\n")
    return d


def check_key(key: str) -> str:
    if not isinstance(key, str) or not KEY_RE.match(key):
        raise AFError(f"not a valid project key: {key!r}")
    return key


def user_lessons_dir() -> Path:
    return data_dir() / "user" / "lessons"


def projects_dir() -> Path:
    return data_dir() / "projects"


def project_dir(key: str) -> Path:
    return projects_dir() / check_key(key)


def project_lessons_dir(key: str) -> Path:
    return project_dir(key) / "lessons"


def queue_dir(key: str) -> Path:
    return project_dir(key) / "queue"


def events_dir() -> Path:
    return data_dir() / "events"


def state_dir() -> Path:
    return data_dir() / "state"


def lock_file() -> Path:
    """One lock for every read-modify-write outside the event logs."""
    return state_dir() / ".lock"
