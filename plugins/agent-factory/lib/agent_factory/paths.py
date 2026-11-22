"""Where the data lives. data_dir() is the single resolver.

The data folder is one the factory owns, never Claude Code's per-plugin data folder
(CLAUDE_PLUGIN_DATA): Claude Code deletes that folder on uninstall, and it differs between
a --plugin-dir load and a marketplace install, so learned lessons would be lost or split."""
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


def default_dir() -> Path:
    return Path(os.path.expanduser("~")) / ".agent-factory"


def option_dir():
    """The plugin's data_dir option. Claude Code exports it to hooks only, not to Bash."""
    value = os.environ.get("CLAUDE_PLUGIN_OPTION_DATA_DIR", "")
    return _clean(value) if value.strip() else None


def data_dir() -> Path:
    """AGENT_FACTORY_DATA, the data_dir option, the pointer file (the option, recorded for
    processes that can't see it), else ~/.agent-factory."""
    value = os.environ.get("AGENT_FACTORY_DATA", "")
    if value.strip():
        return _clean(value)
    opt = option_dir()
    if opt is not None:
        return opt
    try:
        with open(pointer_file(), encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    return _clean(line)
    except OSError:
        pass
    return default_dir()


def sync_pointer() -> Path:
    """Make the pointer file record the data_dir option, so the CLI outside hooks finds it.

    The SessionStart hook calls this. Without the option the pointer is removed. It never
    records AGENT_FACTORY_DATA, so a session run with a temporary folder doesn't redirect
    later sessions or the terminal."""
    p = pointer_file()
    opt = option_dir()
    try:
        current = p.read_text(encoding="utf-8").strip()
    except OSError:
        current = None
    if opt is None:
        if current is not None:
            p.unlink()
        return p
    if current != str(opt):
        atomic_write(p, str(opt) + "\n")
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
