"""The functions the plugin's hooks use. Hooks catch every exception themselves."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from . import brain_policy as _brain_policy
from . import events as _events
from . import lessons as _lessons
from . import projects as _projects
from . import status as _status
from .paths import data_dir, ensure_layout, sync_pointer  # noqa: F401  (re-exported)

__all__ = [
    "data_dir", "project_key", "project_registered", "add_event", "context_text",
    "session_context_text", "session_refresh_text", "status_line", "pending_count", "last_brain_run",
    "record_brain_runs", "brain_due", "ensure_layout", "sync_pointer",
]


def project_key(cwd: str) -> Optional[str]:
    return _projects.project_key(cwd)


def migrate_repo_folders():
    return _projects.migrate_repo_folders()


def project_registered(key) -> bool:
    return _projects.registered(key)


def add_event(kind, text, project=None, session_id=None, agent_type=None, meta=None) -> str:
    return _events.add_event(kind, text, project=project, session_id=session_id,
                             agent_type=agent_type, meta=meta)


def context_text(role: str, project: Optional[str]) -> str:
    return _lessons.context_text(role, project)


def session_context_text(project: Optional[str], session_id: Optional[str] = None, status_line: str = "",
                         *, claude_workflow: bool = True) -> str:
    """The lessons for the main session; with a session id, records what was injected."""
    return _lessons.session_context_text(project, session_id, status_line, claude_workflow=claude_workflow)


def session_refresh_text(project: Optional[str], session_id: Optional[str], status_line: str = "",
                         *, claude_workflow: bool = True) -> str:
    """What changed for this session since it last loaded lessons; empty when nothing did."""
    return _lessons.session_refresh_text(project, session_id, status_line, claude_workflow=claude_workflow)


def status_line(project: Optional[str], mark_seen: bool = False) -> str:
    """One line of what is new since the user last saw the status; empty when nothing is."""
    return _status.status_line(project, mark=mark_seen)


def pending_count(project: Optional[str]) -> int:
    """Signals the brain hasn't processed: the project's when given, else every bucket's."""
    if project:
        return _events.count_pending([_events.bucket_name(project)])
    return _events.count_pending(_events.buckets())


def last_brain_run() -> Optional[str]:
    return _events.last_brain_run()


def record_brain_runs() -> str:
    """Record the brain_runs option (hooks only see it) for the CLI. Returns the setting."""
    return _brain_policy.record()


def brain_due(project: Optional[str]) -> dict:
    """Whether the brain should run now under the brain_runs setting, and why."""
    return _brain_policy.due(project)
