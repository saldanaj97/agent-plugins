"""Shared test setup: every test runs against a throwaway data dir, never ~/.agent-factory.

Run the suite from the repo root with:
    python3 -m unittest discover -s plugins/agent-factory/tests -t plugins/agent-factory/tests
Standard library only; no third-party test framework.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
LIB = PLUGIN_ROOT / "lib"
HOOKS = PLUGIN_ROOT / "hooks"
BIN = PLUGIN_ROOT / "bin" / "agent-factory"
for p in (str(LIB), str(HOOKS)):
    if p not in sys.path:
        sys.path.insert(0, p)
sys.dont_write_bytecode = True


class FactoryTestCase(unittest.TestCase):
    """Gives each test its own data dir (AGENT_FACTORY_DATA) and config dir (XDG_CONFIG_HOME)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="af-test-"))
        self.data = self.tmp / "data"
        self._saved_env = {k: os.environ.get(k) for k in
                           ("AGENT_FACTORY_DATA", "XDG_CONFIG_HOME", "CLAUDE_PLUGIN_OPTION_DATA_DIR", "CLAUDE_ENV_FILE")}
        os.environ["AGENT_FACTORY_DATA"] = str(self.data)
        os.environ["XDG_CONFIG_HOME"] = str(self.tmp / "config")
        os.environ.pop("CLAUDE_PLUGIN_OPTION_DATA_DIR", None)
        os.environ.pop("CLAUDE_ENV_FILE", None)

    def tearDown(self):
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def env(self, **extra):
        e = dict(os.environ)
        e["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
        e.update({k: str(v) for k, v in extra.items()})
        return e

    def make_repo(self, name="demo", remote=None):
        """A git repo in the temp dir; returns its path."""
        root = self.tmp / name
        root.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        if remote:
            subprocess.run(["git", "-C", str(root), "remote", "add", "origin", remote], check=True)
        return root

    def register(self, root, **flags):
        """Register root as a project through the CLI; returns the project key."""
        args = ["project", "init"]
        for k, v in flags.items():
            args += ["--" + k.replace("_", "-"), str(v)]
        self.cli(*args, cwd=root)
        from agent_factory import projects
        return projects.project_key(str(root))

    def cli(self, *args, cwd=None, check=True):
        """Run the agent-factory CLI; returns CompletedProcess with text output."""
        r = subprocess.run([sys.executable, str(BIN), *args], cwd=cwd, env=self.env(),
                           capture_output=True, text=True)
        if check and r.returncode != 0:
            raise AssertionError(f"agent-factory {' '.join(args)} failed ({r.returncode}): {r.stderr or r.stdout}")
        return r

    def run_hook(self, name, payload, **extra_env):
        """Run hooks/<name>.py with payload as JSON on stdin; returns CompletedProcess."""
        return subprocess.run([sys.executable, str(HOOKS / name)], input=json.dumps(payload),
                              env=self.env(**extra_env), capture_output=True, text=True)

    def events(self, key):
        """Every recorded signal of a project, as dicts."""
        out = []
        d = self.data / "events" / key
        for f in sorted(d.glob("*.jsonl")) if d.is_dir() else []:
            out += [json.loads(l) for l in f.read_text().splitlines() if l.strip()]
        return out
