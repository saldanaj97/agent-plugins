"""Test scaffolding: a scratch origin, a main checkout plus a linked worktree, and a fake gh.

No network and no real gh: the fake reads PR and stack JSON from files the test writes.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
HOOKS = PLUGIN / "hooks"
RKB = PLUGIN / "bin" / "rkb"

FAKE_GH = textwrap.dedent("""\
    #!/usr/bin/env python3
    import json, os, sys
    d = os.environ["FAKE_GH_DIR"]
    a = sys.argv[1:]
    with open(os.path.join(d, "calls.log"), "a") as f:
        f.write(json.dumps(a) + "\\n")
    def emit(name):
        p = os.path.join(d, name)
        if not os.path.exists(p):
            sys.exit(1)
        print(open(p).read())
        sys.exit(0)
    if a[:2] == ["pr", "view"]:
        rest = [x for x in a[2:]]
        sel = "current"
        i = 0
        while i < len(rest):
            if rest[i] in ("--repo", "-R", "--json", "-q", "--jq"):
                i += 2
                continue
            if not rest[i].startswith("-"):
                sel = rest[i].rstrip("/").split("/")[-1]
            i += 1
        emit(f"pr-{sel}.json")
    if a[:3] == ["stack", "view", "--json"]:
        emit("stack.json")
    sys.exit(1)
    """)


def git(cwd, *args):
    return subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *args],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


class Scratch(unittest.TestCase):
    """A repo with origin (bare), main checkout and helpers to branch, commit and run hooks."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.data = self.tmp / "data"
        self.ghdir = self.tmp / "gh"
        self.ghdir.mkdir()
        fakebin = self.tmp / "bin"
        fakebin.mkdir()
        (fakebin / "gh").write_text(FAKE_GH)
        (fakebin / "gh").chmod(0o755)
        (fakebin / "rkb").symlink_to(RKB)
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("CLAUDE_PLUGIN_OPTION_", "RKB_", "GH_", "XDG_DATA_HOME"))}
        self.env.update({"PATH": f"{fakebin}{os.pathsep}{os.environ['PATH']}", "RKB_DATA_DIR": str(self.data),
                         "RKB_CONFIG_DIR": str(self.tmp / "config"),
                         "FAKE_GH_DIR": str(self.ghdir), "GIT_CONFIG_NOSYSTEM": "1",
                         "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                         "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
        self.origin = self.tmp / "acme" / "widget.git"  # slug acme/widget
        self.origin.parent.mkdir()
        git(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.main = self.tmp / "main"
        git(self.tmp, "clone", "-q", str(self.origin), str(self.main))
        git(self.main, "checkout", "-q", "-b", "main")
        (self.main / "README.md").write_text("init\n")
        (self.main / "app.py").write_text("x = 1\n")
        git(self.main, "add", "-A")
        git(self.main, "commit", "-qm", "init")
        git(self.main, "push", "-q", "-u", "origin", "main")
        git(self.main, "remote", "set-head", "origin", "main")
        self.pr_no = 100

    # ---- repo helpers -------------------------------------------------------------------

    def enable(self, cfg=None, on_base=False, checkout=None):
        cfg = {"enabled": True} if cfg is None else cfg
        where = checkout or self.main
        p = Path(where) / ".claude" / "repo-knowledge-builder.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(cfg))
        if on_base:
            git(where, "add", "-A")
            git(where, "commit", "-qm", "config")
            git(where, "push", "-q", "origin", "HEAD:main")
            git(where, "fetch", "-q", "origin")

    def branch(self, name, files, contents="y = 2\n"):
        wt = self.tmp / f"wt-{name}"
        git(self.main, "worktree", "add", "-q", "-b", name, str(wt), "origin/main")
        for f in files:
            (wt / f).parent.mkdir(parents=True, exist_ok=True)
            (wt / f).write_text(contents)
        git(wt, "add", "-f", "--", *files)
        git(wt, "commit", "-qm", f"change {name}")
        return wt, git(wt, "rev-parse", "HEAD")

    def fake_pr(self, sha, files, number=None, branch="feat", lines=None, current=False):
        number = number or self.pr_no
        self.pr_no += 1
        data = {"number": number, "headRefOid": sha, "headRefName": branch, "baseRefName": "main",
                "url": f"https://github.com/acme/widget/pull/{number}", "title": f"PR {number}",
                "additions": lines if lines is not None else 10 * len(files), "deletions": 0,
                "files": [{"path": f} for f in files]}
        (self.ghdir / f"pr-{number}.json").write_text(json.dumps(data))
        if current:
            (self.ghdir / "pr-current.json").write_text(json.dumps(data))
        return number

    # ---- running things ----------------------------------------------------------------

    def run_py(self, script, payload, env=None):
        e = dict(self.env, **(env or {}))
        r = subprocess.run([sys.executable, str(HOOKS / script)], input=json.dumps(payload),
                           capture_output=True, text=True, env=e)
        return r

    def hook(self, cwd, command, env=None):
        r = self.run_py("pre_tool_use.py", {"cwd": str(cwd), "tool_name": "Bash",
                                            "tool_input": {"command": command}}, env)
        return r.returncode, r.stderr

    def tool_hook(self, tool, tool_input, cwd=None):
        r = self.run_py("pre_tool_use.py", {"cwd": str(cwd or self.main), "tool_name": tool, "tool_input": tool_input})
        return r.returncode, r.stderr

    def answer(self, qa, session="s1"):
        """Simulate the PostToolUse capture of an AskUserQuestion call: {question: answer}."""
        payload = {"session_id": session, "cwd": str(self.main), "tool_name": "AskUserQuestion",
                   "tool_input": {"questions": [{"question": q, "header": f"Quiz {i}", "options": []}
                                                for i, q in enumerate(qa, 1)], "answers": dict(qa)},
                   "tool_response": {}}
        r = self.run_py("post_ask.py", payload)
        self.assertEqual(r.returncode, 0, r.stderr)

    def rkb(self, cwd, *args, stdin=None, env=None):
        r = subprocess.run([sys.executable, str(RKB), *args], cwd=str(cwd), capture_output=True, text=True,
                           input=stdin, env=dict(self.env, **(env or {})))
        return r.returncode, r.stdout + r.stderr

    def write_json(self, name, obj):
        p = self.tmp / name
        p.write_text(json.dumps(obj))
        return p
