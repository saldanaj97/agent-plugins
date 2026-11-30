"""Where results live.

Per repo, in the git common dir (shared by the main checkout and every linked worktree):
  <common>/rkb-quiz/passes/<full sha>.json     a pass or a bypass for that commit
Per user, in the data dir:
  events.jsonl            every block, skip, round and bypass (stats read this)
  last-block.json         the most recent block, so a bare bypass knows its target
  repos.json              enabled repos seen, for `status --all` and --repo lookups
  answers/<date>.jsonl    quiz answers captured from AskUserQuestion by the PostToolUse hook
"""

import json
import os
import time
from datetime import datetime, timezone

from . import config, gitx


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def _read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _append_jsonl(path, rec):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, sort_keys=True) + "\n")


def _read_jsonl(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
    except OSError:
        pass
    return out


class RepoStore:
    def __init__(self, root):
        self.root = root
        common = gitx.common_dir(root)
        if not common:
            raise RuntimeError(f"cannot find the git common dir for {root}")
        self.dir = os.path.join(common, config.STORE_DIRNAME)

    def pass_path(self, sha):
        return os.path.join(self.dir, "passes", f"{sha}.json")

    def get_pass(self, sha):
        if not gitx.SHA_RE.match(sha or ""):
            return None
        return _read_json(self.pass_path(sha))

    def has_pass(self, sha):
        return self.get_pass(sha) is not None

    def write_pass(self, sha, kind, **info):
        assert gitx.SHA_RE.match(sha), sha
        _write_json(self.pass_path(sha), {"kind": kind, "sha": sha, "at": now_iso(), **info})


# ---- per-user data ------------------------------------------------------------------------

def log_event(kind, **fields):
    _append_jsonl(os.path.join(config.data_dir(), "events.jsonl"), {"kind": kind, "at": now_iso(), **fields})


def events():
    return _read_jsonl(os.path.join(config.data_dir(), "events.jsonl"))


def save_last_block(block):
    _write_json(os.path.join(config.data_dir(), "last-block.json"), {**block, "at_epoch": time.time()})


def last_block(max_age_s=24 * 3600):
    b = _read_json(os.path.join(config.data_dir(), "last-block.json"))
    if not b or time.time() - b.get("at_epoch", 0) > max_age_s:
        return None
    return b


def register_repo(root, enabled):
    path = os.path.join(config.data_dir(), "repos.json")
    repos = _read_json(path, {}) or {}
    main = gitx.main_worktree(root)
    entry = {"path": main, "name": gitx.repo_name(root), "slugs": sorted(gitx.remote_slugs(root)),
             "enabled": bool(enabled), "seen": now_iso()}
    old = repos.get(main) or {}
    if {k: v for k, v in old.items() if k != "seen"} != {k: v for k, v in entry.items() if k != "seen"} \
            or old.get("seen", "")[:10] != entry["seen"][:10]:
        repos[main] = entry
        _write_json(path, repos)


def registered_repos():
    return _read_json(os.path.join(config.data_dir(), "repos.json"), {}) or {}


def repo_for_slug(slug):
    """Main checkout path of a registered, enabled repo with this remote slug."""
    for path, e in registered_repos().items():
        if slug in e.get("slugs", []) and e.get("enabled") and os.path.isdir(path):
            return path
    return None


def answers_dir():
    return os.path.join(config.data_dir(), "answers")


def log_answers(rec):
    day = datetime.now().strftime("%Y-%m-%d")
    _append_jsonl(os.path.join(answers_dir(), f"{day}.jsonl"), {**rec, "at": now_iso(), "at_epoch": time.time()})


def recent_answers(max_age_s=48 * 3600):
    """Captured quiz answers, newest last."""
    d = answers_dir()
    try:
        names = sorted(n for n in os.listdir(d) if n.endswith(".jsonl"))[-3:]
    except OSError:
        return []
    cutoff = time.time() - max_age_s
    out = []
    for n in names:
        out += [r for r in _read_jsonl(os.path.join(d, n)) if r.get("at_epoch", 0) >= cutoff]
    return out
