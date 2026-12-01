"""Repo config, user options and data paths.

The gating config is `.claude/repo-knowledge-builder.json`. It is read from the repo's base
branch (origin's default branch) when the file exists there, so an edit in a working tree cannot
loosen the gate before it has been reviewed and merged. Without a base-branch copy, the working
tree file is used (that is how a repo turns the gate on). Without either, the user's
`default_enabled` option decides.
"""

import copy
import json
import os

from . import gitx

CONFIG_PATH = ".claude/repo-knowledge-builder.json"
PLUGIN_NAME = "repo-knowledge-builder"
STORE_DIRNAME = "rkb-quiz"  # inside the git common dir, shared by every worktree

TRIGGERS = ("gh-pr-merge", "gh-pr-create", "gh-stack-merge", "git-push-protected")
ANSWER_MODES = ("choices", "free_text")

SKIP_CLASSES = {
    "docs": [
        "*.md", "*.mdx", "*.rst", "*.adoc", "docs/**", "doc/**",
        "README", "README.*", "CHANGELOG", "CHANGELOG.*", "LICENSE", "LICENSE.*",
    ],
    "agents": [
        "AGENTS.md", "CLAUDE.md", "GEMINI.md", ".claude/**", ".agents/**", ".cursor/**",
        ".codex/**", ".cursorrules", ".github/copilot-instructions.md",
    ],
    "tests": [
        "*.test.*", "*.spec.*", "test_*.py", "*_test.py", "*_test.go", "*Tests.swift",
        "*Test.swift", "*Test.kt", "*Test.java", "*.xctestplan", "tests/**", "test/**",
        "**/tests/**", "**/__tests__/**", "**/__mocks__/**", "**/__snapshots__/**", "**/Tests/**",
    ],
    "ci": [
        ".github/workflows/**", ".github/actions/**", ".circleci/**", "ci_scripts/**",
        "**/ci_scripts/**", ".gitlab-ci.yml", ".buildkite/**", "codecov.yml", ".codecov.yml",
    ],
}

# Paths no skip class or glob may cover: the gate's own config, and Claude settings that can
# switch plugins off.
NEVER_SKIP = [CONFIG_PATH, ".claude/settings.json", ".claude/settings.local.json"]

DEFAULTS = {
    "enabled": True,
    "triggers": ["gh-pr-merge", "gh-stack-merge"],
    "protected_branches": ["main", "master"],
    "quiz": {"answer_mode": "choices", "questions": 5, "pass_mark": 4, "require_answer_log": True},
    "skip": {"classes": ["docs", "agents", "tests", "ci"], "globs": [], "never": [], "trivial_max_lines": 0},
    "records": {"notion_project": ""},
}


class ConfigError(Exception):
    pass


def _truthy(v):
    return str(v or "").strip().lower() in ("1", "true", "yes", "on")


def user_option(key):
    """A plugin userConfig value: CLAUDE_PLUGIN_OPTION_<KEY> in hooks, RKB_<KEY> elsewhere."""
    k = key.upper()
    return os.environ.get(f"CLAUDE_PLUGIN_OPTION_{k}") or os.environ.get(f"RKB_{k}") or ""


def data_dir():
    d = os.environ.get("RKB_DATA_DIR")
    if not d:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
        d = os.path.join(base, PLUGIN_NAME)
    return d


def records_dir():
    return os.path.expanduser(user_option("records_dir")) or os.path.join(data_dir(), "records")


def config_dir():
    d = os.environ.get("RKB_CONFIG_DIR")
    if not d:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
        d = os.path.join(base, PLUGIN_NAME)
    return d


def notion_path():
    return os.path.join(config_dir(), "notion.json")


NOTION_DEFAULTS = {"enabled": False, "data_source": "", "projects_data_source": "",
                   "projects_match_property": "Repo", "projects": {}}


def notion_file():
    """The personal Notion settings file (agents may read and edit it), merged with defaults."""
    try:
        with open(notion_path(), encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    out = _merge(NOTION_DEFAULTS, {k: v for k, v in raw.items() if k in NOTION_DEFAULTS})
    if not isinstance(out.get("projects"), dict):
        out["projects"] = {}
    return out


def save_notion_file(data):
    os.makedirs(config_dir(), exist_ok=True)
    tmp = notion_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, notion_path())


def notion_settings(root=None, rc=None):
    """Effective Notion filing settings, or None when Notion is off.

    The data source comes from the plugin option `notion_data_source` when set, else from the
    settings file when it is enabled. The project hub comes from the repo config
    (records.notion_project), else the file's `projects` map, keyed by the repo's remote slug
    (owner/name) or its name.
    """
    f = notion_file()
    ds = user_option("notion_data_source") or (f["data_source"] if f["enabled"] else "")
    if not ds:
        return None
    out = {"data_source": ds, "projects_data_source": f["projects_data_source"],
           "projects_match_property": f["projects_match_property"], "project": "", "keys": []}
    if root:
        from . import gitx
        origin = gitx.git(root, "remote", "get-url", "origin")
        slug = gitx.slug(origin) if origin else None
        keys = [k for k in (slug, gitx.repo_name(root)) if k]
        out["keys"] = keys
        out["repo_url"] = f"https://github.com/{slug}" if slug else ""
        project = ""
        if rc is not None and rc.cfg:
            project = (rc.cfg.get("records") or {}).get("notion_project") or ""
        for k in keys:
            project = project or f["projects"].get(k, "")
        out["project"] = project
    return out


def default_enabled():
    return _truthy(user_option("default_enabled"))


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def validate(cfg):
    def need(cond, msg):
        if not cond:
            raise ConfigError(msg)

    need(isinstance(cfg.get("enabled"), bool), "enabled must be true or false")
    need(isinstance(cfg["triggers"], list) and all(t in TRIGGERS for t in cfg["triggers"]),
         f"triggers must be a list drawn from {', '.join(TRIGGERS)}")
    need(isinstance(cfg["protected_branches"], list) and all(isinstance(b, str) for b in cfg["protected_branches"]),
         "protected_branches must be a list of branch names")
    q = cfg["quiz"]
    need(q.get("answer_mode") in ANSWER_MODES, f"quiz.answer_mode must be one of {', '.join(ANSWER_MODES)}")
    need(isinstance(q.get("questions"), int) and 1 <= q["questions"] <= 20, "quiz.questions must be 1-20")
    need(isinstance(q.get("pass_mark"), int) and 1 <= q["pass_mark"] <= q["questions"],
         "quiz.pass_mark must be between 1 and quiz.questions")
    need(isinstance(q.get("require_answer_log"), bool), "quiz.require_answer_log must be true or false")
    s = cfg["skip"]
    need(isinstance(s.get("classes"), list) and all(c in SKIP_CLASSES for c in s["classes"]),
         f"skip.classes must be drawn from {', '.join(SKIP_CLASSES)}")
    for k in ("globs", "never"):
        need(isinstance(s.get(k), list) and all(isinstance(g, str) for g in s[k]), f"skip.{k} must be a list of globs")
    need(isinstance(s.get("trivial_max_lines"), int) and s["trivial_max_lines"] >= 0,
         "skip.trivial_max_lines must be a whole number (0 turns it off)")
    return cfg


def parse(text, where):
    try:
        raw = json.loads(text)
    except ValueError as e:
        raise ConfigError(f"{where}: invalid JSON ({e})")
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: must be a JSON object")
    for k in ("quiz", "skip", "records"):
        if k in raw and not isinstance(raw[k], dict):
            raise ConfigError(f"{where}: {k} must be an object")
    try:
        return validate(_merge(DEFAULTS, raw))
    except ConfigError as e:
        raise ConfigError(f"{where}: {e}")


class RepoConfig:
    def __init__(self, cfg, source, base_ref, worktree_differs=False):
        self.cfg = cfg
        self.source = source
        self.base_ref = base_ref
        self.worktree_differs = worktree_differs

    @property
    def enabled(self):
        return bool(self.cfg and self.cfg["enabled"])

    def __getitem__(self, k):
        return self.cfg[k]


def load(root):
    """The effective RepoConfig for a checkout. Raises ConfigError on an invalid file."""
    base_ref = gitx.default_base_ref(root)
    wt_path = os.path.join(root, CONFIG_PATH)
    wt_text = None
    if os.path.isfile(wt_path):
        with open(wt_path, encoding="utf-8") as f:
            wt_text = f.read()
    base_text = gitx.show(root, base_ref, CONFIG_PATH) if base_ref else None
    if base_text is not None:
        cfg = parse(base_text, f"{CONFIG_PATH} on {base_ref}")
        differs = wt_text is not None and wt_text.strip() != base_text.strip()
        return RepoConfig(cfg, f"{base_ref}:{CONFIG_PATH}", base_ref, differs)
    if wt_text is not None:
        return RepoConfig(parse(wt_text, CONFIG_PATH), f"working tree {CONFIG_PATH}", base_ref)
    if default_enabled():
        return RepoConfig(copy.deepcopy(DEFAULTS), "user default (default_enabled)", base_ref)
    return RepoConfig(None, "not enabled (no config file, default_enabled off)", base_ref)
