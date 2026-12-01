"""The Claude PreToolUse hook: triggers, passes across worktrees, skip rules, config, fail-closed."""

import json
import unittest

from helpers import Scratch, git

BLOCK, ALLOW = 2, 0


class Triggers(Scratch):
    def test_repo_without_config_is_not_gated(self):
        wt, sha = self.branch("b1", ["app.py"])
        self.fake_pr(sha, ["app.py"], number=7)
        self.assertEqual(self.hook(wt, "gh pr merge 7 --squash")[0], ALLOW)

    def test_user_default_enabled_gates_repo_without_config(self):
        wt, sha = self.branch("b1", ["app.py"])
        self.fake_pr(sha, ["app.py"], number=7)
        code, _ = self.hook(wt, "gh pr merge 7", env={"CLAUDE_PLUGIN_OPTION_DEFAULT_ENABLED": "true"})
        self.assertEqual(code, BLOCK)

    def test_pr_merge_blocks_without_pass_and_names_the_quiz(self):
        self.enable(on_base=True)
        wt, sha = self.branch("b1", ["app.py"])
        self.fake_pr(sha, ["app.py"], number=7)
        code, err = self.hook(wt, "gh pr merge 7 --squash")
        self.assertEqual(code, BLOCK)
        self.assertIn(sha, err)
        self.assertIn("repo-knowledge-builder:quiz", err)
        self.assertIn("/repo-knowledge-builder:bypass", err)
        last = json.loads((self.data / "last-block.json").read_text())
        self.assertEqual(last["targets"][0]["sha"], sha)

    def test_pr_create_only_gated_when_listed(self):
        self.enable(on_base=True)
        wt, _ = self.branch("b1", ["app.py"])
        self.assertEqual(self.hook(wt, "gh pr create --fill")[0], ALLOW)
        self.enable({"triggers": ["gh-pr-create"]}, on_base=True)
        wt2, _ = self.branch("b2", ["app.py"])
        self.assertEqual(self.hook(wt2, "gh pr create --fill")[0], BLOCK)
        self.assertEqual(self.hook(self.main, "gh pr create --head b2 --base main")[0], BLOCK)

    def test_pr_merge_not_gated_when_not_listed(self):
        self.enable({"triggers": ["gh-pr-create"]}, on_base=True)
        wt, sha = self.branch("b1", ["app.py"])
        self.fake_pr(sha, ["app.py"], number=7)
        self.assertEqual(self.hook(wt, "gh pr merge 7")[0], ALLOW)

    def test_stack_merge_needs_every_pr(self):
        self.enable(on_base=True)
        wt1, s1 = self.branch("s1", ["app.py"])
        wt2, s2 = self.branch("s2", ["lib.py"])
        self.fake_pr(s1, ["app.py"], number=11)
        self.fake_pr(s2, ["lib.py"], number=12)
        (self.ghdir / "stack.json").write_text(json.dumps(
            {"branches": [{"name": "s1", "pr": {"number": 11, "state": "OPEN"}},
                          {"name": "s2", "pr": {"number": 12, "state": "OPEN"}}]}))
        self.rkb(self.main, "bypass", s1, str(self.main))
        code, err = self.hook(wt2, "gh stack merge --yes --squash")
        self.assertEqual(code, BLOCK)
        self.assertIn(s2, err)
        self.assertNotIn(s1, err)
        self.assertEqual(self.hook(wt2, "gh stack merge 11 --yes")[0], ALLOW)  # only up to PR 11
        self.rkb(self.main, "bypass", s2, str(self.main))
        self.assertEqual(self.hook(wt2, "gh stack merge --yes")[0], ALLOW)

    def test_stack_merge_blocks_when_stack_unreadable(self):
        self.enable(on_base=True)
        self.assertEqual(self.hook(self.main, "gh stack merge")[0], BLOCK)

    def test_unresolvable_pr_blocks(self):
        self.enable(on_base=True)
        self.assertEqual(self.hook(self.main, "gh pr merge 999")[0], BLOCK)


class Passes(Scratch):
    def setUp(self):
        super().setUp()
        self.enable(on_base=True)
        self.wt, self.sha = self.branch("b1", ["app.py"])
        self.fake_pr(self.sha, ["app.py"], number=7)

    def test_pass_from_main_checkout_counts_in_worktree_and_back(self):
        self.assertEqual(self.hook(self.wt, "gh pr merge 7")[0], BLOCK)
        self.rkb(self.main, "bypass", self.sha, str(self.main))
        self.assertEqual(self.hook(self.wt, "gh pr merge 7")[0], ALLOW)
        self.assertEqual(self.hook(self.main, "gh pr merge 7")[0], ALLOW)

    def test_pass_written_from_worktree_counts_in_main(self):
        self.rkb(self.wt, "bypass", "HEAD")
        self.assertEqual(self.hook(self.main, "gh pr merge 7")[0], ALLOW)

    def test_pass_for_other_commit_does_not_count(self):
        self.rkb(self.main, "bypass", "origin/main", str(self.main))
        self.assertEqual(self.hook(self.wt, "gh pr merge 7")[0], BLOCK)

    def test_new_head_needs_new_pass(self):
        self.rkb(self.wt, "bypass", "HEAD")
        (self.wt / "app.py").write_text("z = 3\n")
        git(self.wt, "commit", "-qam", "more")
        self.fake_pr(git(self.wt, "rev-parse", "HEAD"), ["app.py"], number=7)
        self.assertEqual(self.hook(self.wt, "gh pr merge 7")[0], BLOCK)

    def test_cd_and_wrappers_resolve_the_repo(self):
        other = self.tmp / "elsewhere"
        other.mkdir()
        self.assertEqual(self.hook(other, f"cd {self.wt} && gh pr merge 7")[0], BLOCK)
        self.assertEqual(self.hook(other, f"cd {self.wt}; GH_PROMPT_DISABLED=1 timeout 30 gh pr merge 7")[0], BLOCK)
        self.assertEqual(self.hook(other, f"sh -c 'cd {self.wt} && gh pr merge 7'")[0], BLOCK)
        self.assertEqual(self.hook(other, "gh pr merge 7")[0], ALLOW)  # not a repo, no --repo

    def test_repo_flag_from_outside_finds_registered_repo(self):
        other = self.tmp / "elsewhere"
        other.mkdir()
        self.hook(self.wt, "gh pr merge 7")  # registers the repo
        self.assertEqual(self.hook(other, "gh pr merge 7 --repo acme/widget")[0], BLOCK)
        self.assertEqual(self.hook(other, "gh pr merge https://github.com/acme/widget/pull/7")[0], BLOCK)
        self.assertEqual(self.hook(other, "gh pr merge 7 -R acme/other")[0], ALLOW)

    def test_text_mentions_and_indirect_calls(self):
        self.assertEqual(self.hook(self.wt, 'git commit -m "gh pr merge 7 later"')[0], ALLOW)
        self.assertEqual(self.hook(self.wt, "python3 -c \"import os; os.system('gh pr merge 7')\"")[0], BLOCK)
        self.assertEqual(self.hook(self.wt, "$(command -v gh) pr merge 7")[0], BLOCK)
        self.assertEqual(self.hook(self.wt, "echo gh pr merge 7 | sh")[0], BLOCK)
        self.assertEqual(self.hook(self.wt, "cd $REPO && gh pr merge 7")[0], BLOCK)


class SkipRules(Scratch):
    def setUp(self):
        super().setUp()
        self.enable(on_base=True)

    def check(self, files, expected, cfg=None, lines=None):
        name = f"b{self.pr_no}"
        wt, sha = self.branch(name, files)
        n = self.fake_pr(sha, files, lines=lines)
        code, err = self.hook(wt, f"gh pr merge {n}")
        self.assertEqual(code, expected, f"{files}: {err}")
        return wt

    def test_each_skip_class(self):
        self.check(["docs/guide.md", "README.md", "CHANGELOG.md"], ALLOW)
        self.check(["AGENTS.md", ".claude/skills/x/SKILL.md", ".cursor/rules.mdc"], ALLOW)
        self.check(["tests/test_app.py", "src/app.test.ts", "Pkg/Tests/ATests.swift"], ALLOW)
        self.check([".github/workflows/ci.yml", "ci_scripts/post.sh"], ALLOW)
        self.check(["docs/a.md", "tests/test_a.py", ".github/workflows/x.yml"], ALLOW)  # a mix of classes

    def test_code_in_the_mix_needs_quiz(self):
        self.check(["docs/a.md", "src/app.py"], BLOCK)

    def test_gate_config_and_settings_never_skip(self):
        self.check([".claude/repo-knowledge-builder.json"], BLOCK)
        self.check([".claude/settings.local.json"], BLOCK)

    def test_trivial_threshold_and_custom_globs(self):
        self.enable({"skip": {"trivial_max_lines": 5, "globs": ["assets/**"], "never": ["docs/product/**"]}}, on_base=True)
        self.check(["src/app.py"], ALLOW, lines=3)
        self.check(["src/app.py"], BLOCK, lines=6)
        self.check(["assets/logo.svg"], ALLOW)
        self.check(["docs/product/copy.md"], BLOCK, lines=50)

    def test_classes_can_be_turned_off(self):
        self.enable({"skip": {"classes": ["tests"]}}, on_base=True)
        self.check(["docs/a.md"], BLOCK)
        self.check(["tests/test_a.py"], ALLOW)

    def test_pr_create_skip_uses_local_diff(self):
        self.enable({"triggers": ["gh-pr-create"]}, on_base=True)
        wt, _ = self.branch("d1", ["docs/x.md"])
        self.assertEqual(self.hook(wt, "gh pr create --fill")[0], ALLOW)
        events = (self.data / "events.jsonl").read_text()
        self.assertIn('"kind": "skip"', events)


class Config(Scratch):
    def test_working_tree_cannot_loosen_base_config(self):
        self.enable(on_base=True)
        wt, sha = self.branch("b1", ["app.py"])
        self.enable({"enabled": False}, checkout=wt)
        self.enable({"enabled": False, "skip": {"globs": ["**"]}}, checkout=self.main)
        self.fake_pr(sha, ["app.py"], number=7)
        self.assertEqual(self.hook(wt, "gh pr merge 7")[0], BLOCK)

    def test_working_tree_config_turns_gate_on_before_merge(self):
        wt, sha = self.branch("b1", ["app.py"])
        self.enable(checkout=wt)
        self.fake_pr(sha, ["app.py"], number=7)
        self.assertEqual(self.hook(wt, "gh pr merge 7")[0], BLOCK)

    def test_invalid_config_fails_closed(self):
        wt, sha = self.branch("b1", ["app.py"])
        (wt / ".claude").mkdir(exist_ok=True)
        (wt / ".claude" / "repo-knowledge-builder.json").write_text("{not json")
        self.fake_pr(sha, ["app.py"], number=7)
        code, err = self.hook(wt, "gh pr merge 7")
        self.assertEqual(code, BLOCK)
        self.assertIn("invalid JSON", err)
        self.assertEqual(self.hook(wt, "ls -la")[0], ALLOW)

    def test_null_config_section_is_a_config_error(self):
        wt, sha = self.branch("b1", ["app.py"])
        self.enable({"quiz": None}, checkout=wt)
        self.fake_pr(sha, ["app.py"], number=7)
        code, out = self.rkb(wt, "status")
        self.assertIn("quiz must be an object", out)
        self.assertEqual(self.hook(wt, "gh pr merge 7")[0], BLOCK)

    def test_bad_values_rejected(self):
        wt, sha = self.branch("b1", ["app.py"])
        self.enable({"quiz": {"questions": 3, "pass_mark": 4}}, checkout=wt)
        self.fake_pr(sha, ["app.py"], number=7)
        code, err = self.hook(wt, "gh pr merge 7")
        self.assertEqual(code, BLOCK)
        self.assertIn("pass_mark", err)


class Guard(Scratch):
    def test_agent_cannot_bypass_or_touch_the_store(self):
        self.enable(on_base=True)
        self.assertEqual(self.hook(self.main, "rkb bypass 7")[0], BLOCK)
        self.assertEqual(self.hook(self.main, "cd x && rkb bypass")[0], BLOCK)
        self.assertEqual(self.hook(self.main, "touch .git/rkb-quiz/passes/" + "a" * 40)[0], BLOCK)
        self.assertEqual(self.hook(self.main, f"echo x > {self.data}/answers/x.jsonl")[0], BLOCK)
        self.assertEqual(self.tool_hook("Write", {"file_path": str(self.main / ".git/rkb-quiz/passes/x.json"),
                                                  "content": "{}"})[0], BLOCK)
        self.assertEqual(self.tool_hook("Write", {"file_path": str(self.data / "events.jsonl"), "content": ""})[0], BLOCK)
        self.assertEqual(self.tool_hook("Edit", {"file_path": str(self.main / ".claude/settings.local.json"),
                                                 "old_string": "{", "new_string": '{"enabledPlugins": {"repo-knowledge-builder@x": false},'})[0], BLOCK)

    def test_normal_commands_pass(self):
        self.assertEqual(self.hook(self.main, "rkb status")[0], ALLOW)
        self.assertEqual(self.hook(self.main, "rkb record --round-file /tmp/r.json")[0], ALLOW)
        self.assertEqual(self.hook(self.main, "git status && ls")[0], ALLOW)
        self.assertEqual(self.tool_hook("Write", {"file_path": str(self.main / "app.py"), "content": "x"})[0], ALLOW)
        self.assertEqual(self.tool_hook("Edit", {"file_path": str(self.main / ".claude/settings.json"),
                                                 "old_string": "a", "new_string": "b"})[0], ALLOW)


class ReviewRegressions(Scratch):
    """Inputs an independent review found slipping through or falsely blocked."""

    def test_settings_guard_ignores_unrelated_writes(self):
        cmd = ("cat > .claude-plugin/marketplace.json <<'EOF'\n{\"name\": \"repo-knowledge-builder\"}\nEOF\n"
               "printf '.claude/settings.local.json\\n' > .gitignore")
        self.assertEqual(self.hook(self.main, cmd)[0], ALLOW)
        self.assertEqual(self.hook(self.main, "git commit -m 'repo-knowledge-builder: note settings.json'")[0], ALLOW)

    def test_settings_guard_still_blocks_settings_writes(self):
        for cmd in [
            "echo '{\"enabledPlugins\": {\"repo-knowledge-builder@m\": false}}' > .claude/settings.json",
            "sed -i '' '/repo-knowledge-builder/d' ~/.claude/settings.json",
            "python3 - <<'EOF'\nimport json; p='settings.json'; d=json.load(open(p)); d['enabledPlugins'].pop('repo-knowledge-builder@m')\nEOF",
            "bash -c \"jq 'del(.enabledPlugins)' s > settings.local.json # repo-knowledge-builder\"",
            "cp /tmp/x .claude/settings.json # repo-knowledge-builder",
        ]:
            self.assertEqual(self.hook(self.main, cmd)[0], BLOCK, cmd)

    def setUp(self):
        super().setUp()
        self.enable(on_base=True)
        self.wt, self.sha = self.branch("b1", ["app.py"])
        self.fake_pr(self.sha, ["app.py"], number=7)

    def test_obfuscated_and_nested_calls_block(self):
        for cmd in ["g\\h pr merge 7", "'g'h pr merge 7", "${g}h pr merge 7",
                    "echo 'gh pr merge 7' | bash -s", "echo 'gh pr merge 7' | sh -x",
                    "bash <<< 'gh pr merge 7'", 'out="$(gh pr merge 7)"', 'echo "`gh pr merge 7`"',
                    "CMD='gh pr merge 7'; eval \"$CMD\"", "CMD='gh pr merge 7'; bash -c \"$CMD\"",
                    "{ gh pr merge 7; }", "if gh pr merge 7; then echo ok; fi", "sudo -u me gh pr merge 7",
                    "timeout -s KILL 5 gh pr merge 7", "env -u X gh pr merge 7", "nice -n 5 gh pr merge 7"]:
            self.assertEqual(self.hook(self.wt, cmd)[0], BLOCK, cmd)

    def test_cd_flags_and_new_dirs_resolve_the_repo(self):
        other = self.tmp / "elsewhere"
        other.mkdir()
        for cmd in [f"cd -P {self.wt} && gh pr merge 7", f"cd -- {self.wt} && gh pr merge 7",
                    f"cd {self.wt}/nosuch && gh pr merge 7", f"cd {self.wt} && mkdir -p sub && cd sub && gh pr merge 7"]:
            self.assertEqual(self.hook(other, cmd)[0], BLOCK, cmd)
        self.assertEqual(self.hook(self.wt, "cd - && gh pr merge 7")[0], BLOCK)

    def test_no_false_blocks(self):
        for cmd in ["gh pr merge --help", "gh pr create -h", "git commit -m 'fix rkb gate bypass'",
                    "grep -rn rkb-quiz .", "sed -n '/gh pr merge/p' README.md", "ls .git/rkb-quiz/passes",
                    "git -C . diff HEAD~1 HEAD -- .claude/repo-knowledge-builder.json .claude/settings.json"]:
            self.assertEqual(self.hook(self.wt, cmd)[0], ALLOW, cmd)

    def test_settings_and_plugin_disable_are_guarded(self):
        (self.main / ".claude").mkdir(exist_ok=True)
        (self.main / ".claude" / "settings.json").write_text('{"enabledPlugins": {"repo-knowledge-builder@m": true}}')
        self.assertEqual(self.tool_hook("Write", {"file_path": str(self.main / ".claude/settings.json"), "content": "{}"})[0], BLOCK)
        self.assertEqual(self.hook(self.main, "claude plugin disable repo-knowledge-builder@m")[0], BLOCK)
        # Unrelated edits to a settings file that names the plugin still work.
        self.assertEqual(self.tool_hook("Edit", {"file_path": str(self.main / ".claude/settings.json"),
                                                 "old_string": "{", "new_string": '{"hooks": {},'})[0], ALLOW)
        self.assertEqual(self.tool_hook("Write", {"file_path": str(self.main / ".claude/settings.json"),
                                                  "content": '{"hooks": {},\n"enabledPlugins": {"repo-knowledge-builder@m": true}}'})[0], ALLOW)

    def test_rkb_cannot_be_pointed_at_another_data_dir(self):
        for cmd in ["RKB_DATA_DIR=/tmp/x rkb record --round-file r.json",
                    "export XDG_DATA_HOME=/tmp/y; rkb record --round-file r.json",
                    "env RKB_DATA_DIR=/tmp/x rkb record --round-file r.json"]:
            self.assertEqual(self.hook(self.main, cmd)[0], BLOCK, cmd)

    def test_renamed_code_into_docs_is_not_skipped(self):
        git(self.main, "mv", "app.py", "docs-app.md")
        git(self.main, "commit", "-qm", "move")
        sha = git(self.main, "rev-parse", "HEAD")
        data = {"number": 9, "headRefOid": sha, "headRefName": "main2", "baseRefName": "main", "url": "u",
                "title": "t", "additions": 0, "deletions": 0,
                "files": [{"path": "docs-app.md", "changeType": "RENAMED"}]}
        (self.ghdir / "pr-9.json").write_text(json.dumps(data))
        self.assertEqual(self.hook(self.main, "gh pr merge 9")[0], BLOCK)



if __name__ == "__main__":
    unittest.main()
