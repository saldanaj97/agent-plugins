"""rkb: quiz rounds (pass, fail, stop, retake), bypass, records, stats, status, git pre-push, session start."""

import json
import os
import subprocess
import unittest

from helpers import Scratch, git

BLOCK, ALLOW = 2, 0
IDK = "I don't know (counts as a miss)"


def q(text, correct="B", topic="logic", grade=None):
    item = {"question": text, "choices": ["A", "B", "C", IDK], "correct": correct, "topic": topic,
            "why": "because", "proof": [{"ref": "app.py:1", "quote": "y = 2"}]}
    if grade:
        item["grade"] = grade
    return item


class Rounds(Scratch):
    def setUp(self):
        super().setUp()
        self.enable({"quiz": {"questions": 3, "pass_mark": 2}}, on_base=True)
        self.wt, self.sha = self.branch("feat", ["app.py"])
        self.fake_pr(self.sha, ["app.py"], number=42, branch="feat", current=True)

    def round(self, questions, answers, **extra):
        code, out = self.rkb(self.wt, "prepare", "42")
        self.assertEqual(code, 0, out)
        self.answer({qq["question"]: a for qq, a in zip(questions, answers)})
        rf = self.write_json("round.json", {"sha": self.sha, "title": "Change app", "questions": questions, **extra})
        return self.rkb(self.wt, "record", "--round-file", str(rf))

    def test_prepare_lists_settings_and_risky_files(self):
        code, out = self.rkb(self.wt, "prepare", "42")
        self.assertEqual(code, 0, out)
        self.assertIn(self.sha, out)
        self.assertIn("3 questions", out)
        self.assertIn("app.py", out)

    def test_passing_round_opens_the_gate(self):
        self.assertEqual(self.hook(self.wt, "gh pr merge 42")[0], BLOCK)
        code, out = self.round([q("Q one?"), q("Q two?"), q("Q three?")], ["B", "B", "A"])
        self.assertEqual(code, 0, out)
        self.assertIn("2/3", out)
        self.assertIn("PASSED", out)
        self.assertEqual(self.hook(self.wt, "gh pr merge 42")[0], ALLOW)
        md = (self.data / "records" / "widget" / "pr-42.md").read_text()
        self.assertIn("## Round 1", md)
        self.assertIn("## Study next", md)
        self.assertIn("R1 Q3", md)

    def test_notion_option_adds_filing_line(self):
        self.rkb(self.wt, "prepare", "42")
        self.answer({"N1?": "B", "N2?": "B", "N3?": "B"})
        rf = self.write_json("round.json", {"sha": self.sha, "questions": [q("N1?"), q("N2?"), q("N3?")]})
        code, out = self.rkb(self.wt, "record", "--round-file", str(rf), env={"RKB_NOTION_DATA_SOURCE": "collection://abc"})
        self.assertIn("Notion: file this round in the Notion data source collection://abc", out)

    def test_notion_file_supplies_data_source_and_hub_lookup(self):
        code, out = self.rkb(self.wt, "notion", "enable", "--data-source", "collection://quiz",
                             "--projects-data-source", "collection://projects")
        self.assertEqual(code, 0, out)
        self.rkb(self.wt, "prepare", "42")
        self.answer({"H1?": "B", "H2?": "B", "H3?": "B"})
        rf = self.write_json("round.json", {"sha": self.sha, "questions": [q("H1?"), q("H2?"), q("H3?")]})
        code, out = self.rkb(self.wt, "record", "--round-file", str(rf))
        self.assertIn("Notion data source collection://quiz", out)
        self.assertIn("query collection://projects for the row whose Repo is https://github.com/acme/widget", out)
        code, out = self.rkb(self.wt, "notion", "set-project", "https://notion.example/hub")
        self.assertIn("acme/widget", out)
        cfg = json.loads((self.tmp / "config" / "notion.json").read_text())
        self.assertEqual(cfg["projects"]["acme/widget"], "https://notion.example/hub")
        code, out = self.rkb(self.wt, "notion")
        self.assertIn("project hub https://notion.example/hub", out)
        self.rkb(self.wt, "notion", "set-project", "https://notion.example/other", "--repo", "Acme/Widget")
        code, out = self.rkb(self.wt, "notion")
        self.assertIn("project hub https://notion.example/other", out)
        code, out = self.rkb(self.wt, "status")
        self.assertIn("Notion: on", out)
        self.rkb(self.wt, "notion", "disable")
        code, out = self.rkb(self.wt, "notion")
        self.assertIn("Notion filing: off", out)

    def test_agent_may_edit_notion_settings(self):
        path = self.tmp / "config" / "notion.json"
        self.assertEqual(self.tool_hook("Write", {"file_path": str(path), "content": "{}"})[0], ALLOW)
        self.assertEqual(self.hook(self.wt, "rkb notion set-project https://x")[0], ALLOW)

    def test_failing_round_keeps_the_gate_closed_and_retake_needs_fresh_questions(self):
        code, out = self.round([q("Q one?"), q("Q two?"), q("Q three?")], ["A", IDK, "B"])
        self.assertEqual(code, 0, out)
        self.assertIn("not passed", out)
        self.assertEqual(self.hook(self.wt, "gh pr merge 42")[0], BLOCK)
        code, out = self.round([q("Q one?"), q("New two?"), q("New three?")], ["B", "B", "B"])
        self.assertNotEqual(code, 0)
        self.assertIn("earlier round", out)
        code, out = self.round([q("New one?"), q("New two?"), q("New three?")], ["B", "B", "B"])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.hook(self.wt, "gh pr merge 42")[0], ALLOW)
        rec = json.loads((self.data / "records" / "widget" / "pr-42.json").read_text())
        self.assertEqual(len(rec["rounds"]), 2)

    def test_answers_must_come_from_askuserquestion(self):
        self.rkb(self.wt, "prepare", "42")
        rf = self.write_json("round.json", {"sha": self.sha, "questions": [q("Never asked?")] * 3})
        code, out = self.rkb(self.wt, "record", "--round-file", str(rf))
        self.assertNotEqual(code, 0)
        self.assertIn("no answer to this exact question", out)
        self.assertEqual(self.hook(self.wt, "gh pr merge 42")[0], BLOCK)

    def test_answers_from_before_prepare_do_not_count(self):
        self.answer({"Early?": "B", "Early 2?": "B", "Early 3?": "B"})
        import time
        time.sleep(6)
        self.rkb(self.wt, "prepare", "42")
        rf = self.write_json("round.json", {"sha": self.sha, "questions": [q("Early?"), q("Early 2?"), q("Early 3?")]})
        code, out = self.rkb(self.wt, "record", "--round-file", str(rf))
        self.assertNotEqual(code, 0, out)

    def test_record_needs_a_prepared_round(self):
        rf = self.write_json("round.json", {"sha": self.sha, "questions": [q("x?")]})
        code, out = self.rkb(self.wt, "record", "--round-file", str(rf))
        self.assertNotEqual(code, 0)
        self.assertIn("rkb prepare", out)

    def test_stopped_round_never_passes(self):
        code, out = self.round([q("S1?"), q("S2?"), q("S3?")], ["B", "B", "stop"], stopped=False)
        self.assertEqual(code, 0, out)
        self.assertIn("stopped", out)
        self.assertEqual(self.hook(self.wt, "gh pr merge 42")[0], BLOCK)

    def test_too_few_questions_never_passes(self):
        code, out = self.round([q("Only one?"), q("Only two?")], ["B", "B"])
        self.assertIn("not passed", out)
        self.assertEqual(self.hook(self.wt, "gh pr merge 42")[0], BLOCK)

    def test_free_text_mode_uses_agent_grade_but_not_for_idk(self):
        self.enable({"quiz": {"answer_mode": "free_text", "questions": 2, "pass_mark": 2}}, on_base=True)
        code, out = self.round([q("F1?", grade="correct"), q("F2?", grade="correct")],
                               ["it retries twice", IDK])
        self.assertIn("1/2", out)
        code, out = self.round([q("F3?", grade="correct"), q("F4?", grade="correct")], ["a", "b"])
        self.assertIn("PASSED", out)

    def test_branch_record_is_adopted_by_pr_record(self):
        wt, sha = self.branch("nopr", ["lib.py"])
        self.rkb(wt, "bypass", "HEAD")
        self.assertTrue((self.data / "records" / "widget" / "branch-nopr.json").exists())
        self.fake_pr(sha, ["lib.py"], number=50, branch="nopr", current=True)
        self.rkb(wt, "bypass", "50")
        rec = json.loads((self.data / "records" / "widget" / "pr-50.json").read_text())
        self.assertEqual([r["kind"] for r in rec["rounds"]], ["bypass", "bypass"])
        self.assertFalse((self.data / "records" / "widget" / "branch-nopr.json").exists())

    def test_free_text_stop_option_stops_the_round(self):
        self.enable({"quiz": {"answer_mode": "free_text", "questions": 2, "pass_mark": 1}}, on_base=True)
        code, out = self.round([q("T1?", grade="correct"), q("T2?", grade="correct")],
                               ["right", "Stop the quiz (no pass this round)"])
        self.assertIn("stopped", out)
        self.assertEqual(self.hook(self.wt, "gh pr merge 42")[0], BLOCK)

    def test_repeated_prepare_keeps_answers_already_given(self):
        self.rkb(self.wt, "prepare", "42")
        self.answer({"P1?": "B", "P2?": "B", "P3?": "B"})
        code, out = self.rkb(self.wt, "prepare", "42")
        rf = self.write_json("round.json", {"sha": self.sha, "questions": [q("P1?"), q("P2?"), q("P3?")]})
        code, out = self.rkb(self.wt, "record", "--round-file", str(rf))
        self.assertEqual(code, 0, out)
        self.assertIn("PASSED", out)

    def test_prepare_does_not_destroy_a_branch_record(self):
        wt, sha = self.branch("pre", ["lib.py"])
        self.rkb(wt, "bypass", "HEAD")
        self.fake_pr(sha, ["lib.py"], number=60, branch="pre", current=True)
        self.rkb(wt, "prepare", "60")
        self.assertTrue((self.data / "records" / "widget" / "branch-pre.json").exists())

    def test_sha_of_branch_head_is_named_by_branch(self):
        wt, sha = self.branch("named", ["lib.py"])
        self.rkb(wt, "bypass", sha)
        self.assertTrue((self.data / "records" / "widget" / "branch-named.md").exists())

    def test_sha_targets_get_their_own_record(self):
        self.rkb(self.main, "bypass", "origin/main", str(self.main))
        head = git(self.main, "rev-parse", "origin/main")
        self.assertTrue((self.data / "records" / "widget" / f"commit-{head[:12]}.md").exists())


class Bypass(Scratch):
    def test_bare_bypass_uses_the_last_block(self):
        self.enable(on_base=True)
        wt, sha = self.branch("b1", ["app.py"])
        self.fake_pr(sha, ["app.py"], number=7)
        self.assertEqual(self.hook(wt, "gh pr merge 7")[0], BLOCK)
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        code, out = self.rkb(elsewhere, "bypass")
        self.assertEqual(code, 0, out)
        self.assertIn("PR #7", out)
        self.assertEqual(self.hook(wt, "gh pr merge 7")[0], ALLOW)
        p = json.loads(next((self.main / ".git" / "rkb-quiz" / "passes").glob("*.json")).read_text())
        self.assertEqual(p["kind"], "bypass")
        md = (self.data / "records" / "widget" / "pr-7.md").read_text()
        self.assertIn("bypassed", md)

    def test_bypass_skill_command_line(self):
        """What /repo-knowledge-builder:bypass runs: rkb bypass $ARGUMENTS."""
        self.enable(on_base=True)
        wt, sha = self.branch("b1", ["app.py"])
        self.fake_pr(sha, ["app.py"], number=8)
        code, out = self.rkb(self.tmp, "bypass", "8", str(wt))
        self.assertEqual(code, 0, out)
        self.assertEqual(self.hook(wt, "gh pr merge 8")[0], ALLOW)


class StatsAndStatus(Scratch):
    def test_stats_and_status(self):
        self.enable(on_base=True)
        wt, sha = self.branch("b1", ["app.py"])
        self.fake_pr(sha, ["app.py"], number=7)
        self.hook(wt, "gh pr merge 7")
        self.rkb(wt, "bypass", "7")
        code, out = self.rkb(self.main, "stats", "--json")
        s = json.loads(out)["repos"]["widget"]
        self.assertEqual((s["commits_bypassed"], s["bypass_rate"], s["blocks"]), (1, 1.0, 1))
        code, out = self.rkb(self.main, "status")
        self.assertIn("Gate: ON", out)
        self.assertIn("origin/main:.claude/repo-knowledge-builder.json", out)
        code, out = self.rkb(self.main, "status", "--all")
        self.assertIn("widget", out)
        self.assertIn("on", out)

    def test_init_writes_valid_config(self):
        code, out = self.rkb(self.main, "init", "--answer-mode", "free_text", "--questions", "4", "--pass-mark", "3")
        self.assertEqual(code, 0, out)
        cfg = json.loads((self.main / ".claude" / "repo-knowledge-builder.json").read_text())
        self.assertEqual(cfg["quiz"], {"answer_mode": "free_text", "questions": 4, "pass_mark": 3})
        code, out = self.rkb(self.main, "init", "--force")
        cfg = json.loads((self.main / ".claude" / "repo-knowledge-builder.json").read_text())
        self.assertEqual(cfg["quiz"]["pass_mark"], 4)


class GitHook(Scratch):
    def push(self, cwd, ref):
        return subprocess.run(["git", "-C", str(cwd), "push", "origin", ref], capture_output=True, text=True, env=self.env)

    def test_pre_push_gates_protected_branches(self):
        self.enable({"triggers": ["git-push-protected"]}, on_base=True)
        code, out = self.rkb(self.main, "install-git-hook")
        self.assertEqual(code, 0, out)
        (self.main / "app.py").write_text("x = 99\n")
        git(self.main, "commit", "-qam", "direct")
        sha = git(self.main, "rev-parse", "HEAD")
        r = self.push(self.main, "HEAD:main")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(sha, r.stderr)
        self.assertEqual(self.push(self.main, "HEAD:feature").returncode, 0)
        self.rkb(self.main, "bypass", sha, str(self.main))
        self.assertEqual(self.push(self.main, "HEAD:main").returncode, 0)

    def test_pre_push_skips_docs_and_works_from_worktree(self):
        self.enable({"triggers": ["git-push-protected"]}, on_base=True)
        self.rkb(self.main, "install-git-hook")
        wt, _ = self.branch("d1", ["docs/x.md"])
        self.assertEqual(self.push(wt, "HEAD:main").returncode, 0)

    def test_push_to_a_fork_is_not_gated(self):
        self.enable({"triggers": ["git-push-protected"]}, on_base=True)
        self.rkb(self.main, "install-git-hook")
        fork = self.tmp / "fork" / "widget.git"
        fork.parent.mkdir()
        git(self.tmp, "init", "-q", "--bare", "-b", "main", str(fork))
        git(self.main, "remote", "add", "fork", str(fork))
        (self.main / "app.py").write_text("x = 7\n")
        git(self.main, "commit", "-qam", "c")
        r = subprocess.run(["git", "-C", str(self.main), "push", "fork", "HEAD:main"], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_hooks_path_repo_gets_instructions(self):
        git(self.main, "config", "core.hooksPath", ".husky")
        code, out = self.rkb(self.main, "install-git-hook")
        self.assertIn("rkb-pre-push", out)
        self.assertTrue((self.main / ".git" / "hooks" / "rkb-pre-push").exists())


class SessionStart(Scratch):
    def test_exports_options_and_announces_gate(self):
        self.enable(on_base=True)
        env_file = self.tmp / "env.sh"
        r = self.run_py("session_start.py", {"cwd": str(self.main)},
                        env={"CLAUDE_ENV_FILE": str(env_file), "CLAUDE_PLUGIN_OPTION_RECORDS_DIR": "/x y"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("export RKB_RECORDS_DIR='/x y'", env_file.read_text())
        self.assertIn("repo-knowledge-builder:quiz", json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"])
        self.assertTrue((self.data / "cli-path").read_text().strip().endswith("bin/rkb"))

    def test_answer_capture_ignores_non_quiz_questions(self):
        payload = {"tool_name": "AskUserQuestion", "tool_input": {
            "questions": [{"question": "Pick a name?", "header": "Name", "options": []}],
            "answers": {"Pick a name?": "x"}}}
        self.assertEqual(self.run_py("post_ask.py", payload).returncode, 0)
        self.assertFalse((self.data / "answers").exists())


if __name__ == "__main__":
    unittest.main()
