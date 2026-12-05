"""PreToolUse guard: exit 2 blocks, exit 0 allows. Only factory roles are ever guarded."""
import subprocess
import sys
import unittest

from helpers import HOOKS, FactoryTestCase

MARKER = "<!-- agent-factory -->"
ROLES = ("lead-eng", "worker-implementer", "worker-tester", "worker-reviewer", "brain", "lead-ops")


class GuardTestCase(FactoryTestCase):
    def call(self, role, tool, tool_input, cwd=None):
        payload = {"tool_name": tool, "tool_input": tool_input, "cwd": str(cwd or self.tmp)}
        if role:
            payload["agent_type"] = "agent-factory:" + role
        return self.run_hook("guard.py", payload)

    def bash(self, role, command, cwd=None):
        return self.call(role, "Bash", {"command": command}, cwd)

    def assertBlocked(self, r, msg=""):
        self.assertEqual(r.returncode, 2, f"expected block {msg}: stdout={r.stdout!r} stderr={r.stderr!r}")
        self.assertIn("Blocked by agent-factory", r.stderr)

    def assertAllowed(self, r, msg=""):
        self.assertEqual(r.returncode, 0, f"expected allow {msg}: stderr={r.stderr!r}")

    def lessons_dir(self):
        d = self.data / "user" / "lessons"
        d.mkdir(parents=True, exist_ok=True)
        return d


class MainSessionTest(GuardTestCase):
    def test_main_session_never_blocked(self):
        for cmd in ("gh pr merge 12", "git push --force", "agent-factory lesson accept l-1 --by-user",
                    "rm -rf " + str(self.data / "user" / "lessons")):
            self.assertAllowed(self.bash(None, cmd), cmd)

    def test_main_session_may_edit_lessons(self):
        self.assertAllowed(self.call(None, "Write", {"file_path": str(self.lessons_dir() / "l-1.md")}))

    def test_non_factory_agent_not_guarded(self):
        r = self.run_hook("guard.py", {"agent_type": "general-purpose", "tool_name": "Bash",
                                       "tool_input": {"command": "gh pr merge 1"}, "cwd": str(self.tmp)})
        self.assertAllowed(r)

    def test_bad_input_fails_open(self):
        r = subprocess.run([sys.executable, str(HOOKS / "guard.py")], input="not json",
                           env=self.env(), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)


class MergeTest(GuardTestCase):
    COMMANDS = (
        "gh pr merge 12",
        "gh pr merge 12 --squash --delete-branch",
        "gh api -X PUT repos/o/r/pulls/1/merge",
        "gh api repos/o/r/pulls/1/merge --method PUT",
        "gh api repos/o/r/pulls/1/merge -f merge_method=squash",
        "gh api graphql -f query='mutation { mergePullRequest(input:{pullRequestId:\"x\"}) { clientMutationId } }'",
        "gh api graphql -f query='mutation { enablePullRequestAutoMerge(input:{pullRequestId:\"x\"}) { clientMutationId } }'",
        "git status && gh pr merge 3 --squash",
        "git status ; gh pr merge 3",
        "git status || gh pr merge 3",
        "echo hi | gh pr merge 3",
        "echo $(gh pr merge 3)",
        "echo `gh pr merge 3`",
        "(gh pr merge 3)",
        "echo ok\ngh pr merge 3",
        "gh --repo o/r pr merge 3",
    )

    def test_blocked_for_every_role(self):
        for role in ROLES:
            for cmd in self.COMMANDS:
                with self.subTest(role=role, cmd=cmd):
                    self.assertBlocked(self.bash(role, cmd))

    def test_read_only_pr_commands_allowed(self):
        for cmd in ("gh pr view 12", "gh pr list", "gh pr checks 3", "gh api repos/o/r/pulls/1/merge",
                    "gh api repos/o/r/pulls/1"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(self.bash("lead-eng", cmd))

    def test_monitor_tool_is_guarded_too(self):
        self.assertBlocked(self.call("lead-eng", "Monitor", {"command": "gh pr merge 3"}))


class PushTest(GuardTestCase):
    FORCE = (
        "git push -f",
        "git push -f origin main",
        "git push --force",
        "git push --force-with-lease",
        "git push --force-with-lease=main:abc",
        "git push --force-if-includes",
        "git push origin +main",
        "git push origin +HEAD:main",
        "git push --delete origin feature",
        "git push -d origin feature",
        "git push origin :feature",
        "git push --mirror",
        "git push --prune origin",
        "git -C /tmp/x push -f",
        "git status && git push --force",
        "git push -uf origin x",
    )

    def test_force_push_blocked_for_every_role_including_lead_eng(self):
        for role in ROLES:
            for cmd in self.FORCE:
                with self.subTest(role=role, cmd=cmd):
                    self.assertBlocked(self.bash(role, cmd))

    def test_plain_push_lead_eng_and_implementer(self):
        # The implementer may push its own named work branch only (WorkerPushTest); other roles never push.
        for cmd in ("git push", "git push origin feature", "git push -u origin feature", "git -C /tmp/x push"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(self.bash("lead-eng", cmd))
                for role in ROLES:
                    if role == "worker-implementer" and cmd.endswith("origin feature"):
                        self.assertAllowed(self.bash(role, cmd), role)
                    elif role != "lead-eng":
                        self.assertBlocked(self.bash(role, cmd), role)

    def test_pr_create_lead_eng_only(self):
        for cmd in ("gh pr create --title t --body b",
                    "gh api -X POST repos/o/r/pulls -f title=t -f head=h -f base=main"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(self.bash("lead-eng", cmd))
                self.assertBlocked(self.bash("worker-implementer", cmd))

    def test_pr_create_graphql_blocked_for_workers(self):
        cmd = "gh api graphql -f query='mutation { createPullRequest(input:{}) { pullRequest { id } } }'"
        self.assertBlocked(self.bash("worker-implementer", cmd))

    def test_local_git_allowed_for_workers(self):
        for cmd in ("git status", "git commit -m 'feat: x'", "git log --grep=merge", "git log --oneline -n 5",
                    "git diff main...HEAD", "git merge main", "git pull --ff-only"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(self.bash("worker-implementer", cmd))


class CliRestrictionsTest(GuardTestCase):
    BLOCKED = (
        "agent-factory lesson add --by-user 'rule'",
        "agent-factory lesson set l-1 --status active --by-user",
        "agent-factory lesson accept l-1",
        "agent-factory lesson forget l-1",
        "agent-factory project remove",
        "agent-factory project set vcs.level=local",
        "agent-factory project set vcs.level local",
        "agent-factory project set 'vcs.level=full'",
        "agent-factory project set vcs.third_party=true",
        "agent-factory project set level=local",
        "agent-factory project init --vcs-level local",
        "${CLAUDE_PLUGIN_ROOT}/bin/agent-factory lesson accept l-1",
        "python3 bin/agent_factory lesson forget l-1",
        "cd x && agent-factory lesson accept l-1",
    )

    def test_blocked_for_roles(self):
        for role in ROLES:
            for cmd in self.BLOCKED:
                with self.subTest(role=role, cmd=cmd):
                    self.assertBlocked(self.bash(role, cmd))

    def test_ordinary_cli_calls_allowed(self):
        for cmd in ("agent-factory lesson list", "agent-factory lesson confirm l-1",
                    "agent-factory lesson contradict l-1", "agent-factory project show", "agent-factory status"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(self.bash("brain", cmd))

    def test_cli_words_without_the_cli_allowed(self):
        self.assertAllowed(self.bash("worker-implementer", "echo lesson accept --by-user"))

    def test_edit_project_json_in_data_dir_blocked(self):
        p = self.data / "projects" / "demo" / "project.json"
        for tool in ("Edit", "Write", "MultiEdit"):
            self.assertBlocked(self.call("worker-implementer", tool, {"file_path": str(p)}), tool)

    def test_project_json_elsewhere_allowed(self):
        self.assertAllowed(self.call("worker-implementer", "Edit", {"file_path": str(self.tmp / "app" / "project.json")}))


class LessonFilesTest(GuardTestCase):
    def test_edit_write_lesson_blocked(self):
        f = self.lessons_dir() / "l-20260101-abc123.md"
        for role in ROLES:
            for tool in ("Edit", "Write", "MultiEdit"):
                with self.subTest(role=role, tool=tool):
                    self.assertBlocked(self.call(role, tool, {"file_path": str(f)}))

    def test_project_lesson_and_dirs_blocked(self):
        for rel in ("projects/demo/lessons/l-1.md", "projects/demo/lessons", "projects/demo", "projects",
                    "user", "user/lessons"):
            with self.subTest(rel=rel):
                self.assertBlocked(self.call("brain", "Write", {"file_path": str(self.data / rel)}))

    def test_notebook_edit_blocked(self):
        self.assertBlocked(self.call("brain", "NotebookEdit", {"notebook_path": str(self.lessons_dir() / "n.md")}))

    def test_relative_path_resolved_against_cwd(self):
        d = self.lessons_dir()
        self.assertBlocked(self.call("brain", "Write", {"file_path": "l-1.md"}, cwd=d))

    def test_dotdot_traversal_blocked(self):
        p = self.data / "events" / ".." / "user" / "lessons" / "l.md"
        self.assertBlocked(self.call("brain", "Write", {"file_path": str(p)}))

    def test_symlink_into_lessons_blocked(self):
        d = self.lessons_dir()
        link = self.tmp / "innocent"
        link.symlink_to(d)
        self.assertBlocked(self.call("brain", "Write", {"file_path": str(link / "l-1.md")}))

    def test_bash_rm_mv_touching_lessons_blocked(self):
        d = str(self.lessons_dir())
        cmds = (
            f"rm {d}/l-1.md", f"rm -rf {d}", f"mv {d}/l-1.md /tmp/x", f"mv /tmp/x {d}/l-1.md",
            f"touch {d}/l-1.md", f"truncate -s 0 {d}/l-1.md", f"echo x > {d}/l-1.md", f"echo x >> {d}/l-1.md",
            f"echo x >{d}/l-1.md", f"cp /tmp/x {d}/l-1.md", f"sed -i s/a/b/ {d}/l-1.md",
            f"find {d} -delete", f"echo x | tee {d}/l-1.md", f"cd {d} && rm l-1.md",
            f"rm -rf {self.data}", f"rm -rf {self.data}/user", f"rm {self.data}/projects/demo/lessons/l-1.md",
            "rm $AGENT_FACTORY_DATA/user/lessons/l-1.md", "rm ${AGENT_FACTORY_DATA}/user/lessons/l-1.md",
        )
        for cmd in cmds:
            with self.subTest(cmd=cmd):
                self.assertBlocked(self.bash("worker-implementer", cmd))

    def test_bash_reading_lessons_allowed(self):
        d = str(self.lessons_dir())
        for cmd in (f"cat {d}/l-1.md", f"ls {d}", f"grep -r foo {d}", f"cp {d}/l-1.md /tmp/copy.md"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(self.bash("worker-implementer", cmd))

    def test_other_data_paths_allowed(self):
        for rel in ("events/demo/x.jsonl", "state/foo", "projects/demo/queue/q.md"):
            with self.subTest(rel=rel):
                self.assertAllowed(self.call("brain", "Write", {"file_path": str(self.data / rel)}))
        self.assertAllowed(self.bash("worker-implementer", f"rm {self.data}/events/demo/x.jsonl"))

    def test_ordinary_repo_file_edit_allowed(self):
        repo = self.make_repo()
        for tool in ("Edit", "Write", "MultiEdit"):
            self.assertAllowed(
                self.call("worker-implementer", tool, {"file_path": str(repo / "src" / "app.py")}, cwd=repo), tool)
        self.assertAllowed(self.bash("worker-implementer", "rm build/out.txt && mv a.txt b.txt && echo x > notes.md",
                                     cwd=repo))

    def test_tool_with_no_path_allowed(self):
        self.assertAllowed(self.call("worker-implementer", "Edit", {}))
        self.assertAllowed(self.call("worker-implementer", "Read", {"file_path": str(self.lessons_dir() / "l-1.md")}))


class ReviewPolicyFilesTest(GuardTestCase):
    def setUp(self):
        super().setUp()
        self.repo = self.make_repo()
        (self.repo / ".agents").mkdir()
        (self.repo / ".agents" / "review-policy.json").write_text("{}")
        (self.repo / ".agents" / "notes.md").write_text("x")
        self.plugin_policy = self.tmp / "plugins" / "agent-factory" / "policy"
        self.plugin_policy.mkdir(parents=True)
        (self.plugin_policy / "review-policy.default.json").write_text("{}")

    def test_edit_write_policy_files_blocked_for_every_role(self):
        files = (self.repo / ".agents" / "review-policy.json", self.plugin_policy / "review-policy.default.json",
                 self.plugin_policy / "review-policy.strict.json", self.tmp / "other" / ".agents" / "review-policy.json")
        for role in ROLES:
            for f in files:
                for tool in ("Edit", "Write", "MultiEdit"):
                    with self.subTest(role=role, f=str(f), tool=tool):
                        self.assertBlocked(self.call(role, tool, {"file_path": str(f)}, cwd=self.repo))

    def test_relative_and_symlinked_paths_blocked(self):
        self.assertBlocked(self.call("worker-implementer", "Edit", {"file_path": ".agents/review-policy.json"},
                                     cwd=self.repo))
        link = self.tmp / "innocent.json"
        link.symlink_to(self.repo / ".agents" / "review-policy.json")
        self.assertBlocked(self.call("worker-implementer", "Write", {"file_path": str(link)}))

    def test_bash_writes_to_policy_blocked(self):
        cmds = (
            "echo '{}' > .agents/review-policy.json", "rm .agents/review-policy.json", "rm -rf .agents",
            "mv .agents/review-policy.json /tmp/x", "cp /tmp/x .agents/review-policy.json",
            "sed -i '' s/high/low/ .agents/review-policy.json", "cd .agents && rm review-policy.json",
            "git rm .agents/review-policy.json", "git checkout main -- .agents/review-policy.json",
            "git restore .agents/review-policy.json", f"git -C {self.repo} rm .agents/review-policy.json",
            f"tee {self.plugin_policy}/review-policy.default.json < /tmp/x", f"rm -rf {self.plugin_policy}",
        )
        for cmd in cmds:
            with self.subTest(cmd=cmd):
                self.assertBlocked(self.bash("lead-eng", cmd, cwd=self.repo))

    def test_reading_policy_and_other_agents_files_allowed(self):
        for cmd in ("cat .agents/review-policy.json", "git diff -- .agents/review-policy.json",
                    "agent-factory review floor --base main", "git checkout main", "rm .agents/notes.md",
                    "echo x > .agents/notes.md", f"cat {self.plugin_policy}/review-policy.default.json"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(self.bash("worker-implementer", cmd, cwd=self.repo))
        self.assertAllowed(self.call("worker-implementer", "Edit", {"file_path": str(self.repo / ".agents" / "notes.md")}))
        self.assertAllowed(self.call("worker-implementer", "Edit", {"file_path": str(self.repo / "policy" / "README.md")}))

    def test_unreadable_policy_folder_does_not_switch_off_other_checks(self):
        d = self.tmp / "work"
        (d / "policy").mkdir(parents=True)
        (d / "policy").chmod(0)
        try:
            self.assertBlocked(self.bash("worker-implementer", "touch policy; gh pr merge 3", cwd=d))
            self.assertBlocked(self.bash("worker-implementer", "rm -rf policy; git push origin main", cwd=d))
            self.assertAllowed(self.bash("worker-implementer", "touch policy/x", cwd=d))
        finally:
            (d / "policy").chmod(0o755)

    def test_main_session_may_edit_policy(self):
        self.assertAllowed(self.call(None, "Edit", {"file_path": str(self.repo / ".agents" / "review-policy.json")}))
        self.assertAllowed(self.bash(None, "rm .agents/review-policy.json", cwd=self.repo))


class MarkerTest(GuardTestCase):
    def test_comments_without_marker_blocked(self):
        cmds = (
            "gh pr comment 3 --body 'looks good'",
            "gh issue comment 3 --body 'hi'",
            "gh pr review 3 --approve --body 'ok'",
            "gh pr review 3 --comment -b 'ok'",
            "gh api repos/o/r/issues/3/comments -f body='hi'",
            "gh api repos/o/r/pulls/3/reviews -X POST -f body=x",
            "gh api repos/o/r/pulls/3/comments/9/replies -f body=x",
            "gh api graphql -f query='mutation { addPullRequestReviewThreadReply(input:{}) { clientMutationId } }'",
            "gh api graphql -f query='mutation { addComment(input:{}) { clientMutationId } }'",
        )
        for cmd in cmds:
            for role in ("lead-eng", "worker-reviewer"):
                with self.subTest(role=role, cmd=cmd):
                    self.assertBlocked(self.bash(role, cmd))

    def test_comments_with_marker_allowed(self):
        for cmd in (f"gh pr comment 3 --body 'looks good\n\n{MARKER}'",
                    f"gh issue comment 3 --body '{MARKER}'",
                    f"gh api repos/o/r/issues/3/comments -f body='hi {MARKER}'",
                    f"gh pr review 3 --comment --body \"x {MARKER}\""):
            with self.subTest(cmd=cmd):
                self.assertAllowed(self.bash("worker-reviewer", cmd))

    def test_body_file_checked_for_marker(self):
        good = self.tmp / "good.md"
        good.write_text("hello\n\n" + MARKER + "\n")
        bad = self.tmp / "bad.md"
        bad.write_text("hello\n")
        self.assertAllowed(self.bash("worker-reviewer", f"gh pr comment 3 --body-file {good}"))
        self.assertBlocked(self.bash("worker-reviewer", f"gh pr comment 3 --body-file {bad}"))
        self.assertBlocked(self.bash("worker-reviewer", f"gh pr comment 3 --body-file {self.tmp}/missing.md"))
        self.assertAllowed(self.bash("worker-reviewer", "gh pr comment 3 --body-file good.md", cwd=self.tmp))
        self.assertAllowed(self.bash("worker-reviewer", f"gh api repos/o/r/issues/3/comments -F body=@{good}"))

    def test_reads_and_non_comment_commands_allowed(self):
        for cmd in ("gh pr view 3 --comments", "gh api repos/o/r/issues/3/comments", "gh pr list",
                    "gh issue view 3", "gh api repos/o/r/pulls/3/reviews"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(self.bash("worker-reviewer", cmd))

    def test_main_session_comment_without_marker_allowed(self):
        self.assertAllowed(self.bash(None, "gh pr comment 3 --body hi"))


class FalsePositiveTest(GuardTestCase):
    def test_text_that_only_mentions_forbidden_things(self):
        # The guard targets real commands, so searches and plain text must pass.
        for cmd in ("git log --grep=merge",
                    "grep -rn 'pr merge' docs",
                    "git commit -m 'fix: handle merge conflicts'",
                    "git branch -d old-branch",
                    "git stash push -m wip",
                    "rm -rf node_modules",
                    "ls ~/.agent-factory"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(self.bash("worker-implementer", cmd))

    def test_echo_of_merge_command_in_quotes(self):
        self.assertAllowed(self.bash("worker-implementer", 'echo "gh pr merge"'))

    def test_grep_pattern_naming_merge_command(self):
        self.assertAllowed(self.bash("worker-implementer", "git log --grep='gh pr merge'"))

    def test_commit_message_quoting_a_push_command(self):
        for role in ("worker-implementer", "lead-eng"):
            with self.subTest(role=role):
                self.assertAllowed(self.bash(role, "git commit -m 'docs: explain git push -f and gh pr merge'"))

    def test_quoted_text_with_separators_in_inert_commands(self):
        for cmd in ("git commit -m 'fix: stop; gh pr merge 3 no longer runs'",
                    'echo "git push --force && gh pr create"',
                    "cd repo && git commit -m 'docs: never git push -f'",
                    "git log --grep='gh pr merge' --oneline && git status"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(self.bash("worker-implementer", cmd))


class QuotedTextBypassTest(GuardTestCase):
    """Quoted text is ignored only where the shell can't run it; everything else stays blocked."""

    def test_quoted_commands_that_run_stay_blocked(self):
        d = str(self.lessons_dir())
        cmds = (
            'bash -c "gh pr merge 3"',
            "sh -c 'git push -f'",
            'eval "gh pr merge 3"',
            'echo "gh pr merge 3" | sh',
            "echo 'git push -f' > x.sh; sh x.sh",
            'echo "$(gh pr merge 3)"',
            'echo "`gh pr merge 3`"',
            "echo $(echo 'gh pr merge 3')",
            "git -c alias.x='!gh pr merge 3' x",
            "git -C . commit -m 'gh pr merge 3'",
            "echo \\' ; gh pr merge 3 ; echo \\'",
            "echo $'\\'' ; gh pr merge 3 #'",
            "echo #'\ngh pr merge 3 #'",
            "cat <<EOF\necho '\nEOF\ngh pr merge 3; echo '",
            "echo 'unterminated ; gh pr merge 3",
            "xargs -I{} gh pr merge {} <<< '3'",
            "FOO=1 echo 'x' ; gh pr merge 3",
            "echo 'x' && git push --force",
            f'echo x > "{d}/l.md"',
            f"echo 'x' > '{d}/l.md'",
            # Other segments of the same command capture the text or change what echo and git do.
            "{ :; echo 'gh pr merge 3'; } | sh",
            "{\necho 'git push -f'\n} > x.sh; sh x.sh",
            "if true; then :; echo 'gh pr merge 3'; fi | sh",
            "exec > x.sh; echo 'gh pr merge 3'; sh x.sh",
            'function echo { sh -c "$1"; }; echo \'gh pr merge 3\'',
            "alias echo='sh -c'\necho 'gh pr merge 3'",
            "export GIT_EDITOR=sh; git commit --allow-empty -e -m 'gh pr merge 3'",
            "git config core.editor sh; git commit --allow-empty -e -m 'gh pr merge 3'",
            "GIT_EDITOR=sh git commit --allow-empty -e -m 'gh pr merge 3'",
            "git commit --allow-empty --edit -m 'gh pr merge 3'",
            "cd x && echo 'gh pr merge 3' | sh",
            "echo 'gh pr merge 3' |& sh",
        )
        for cmd in cmds:
            with self.subTest(cmd=cmd):
                self.assertBlocked(self.bash("worker-implementer", cmd))

    def test_quoted_push_by_lead_eng_still_force_checked(self):
        for cmd in ('git push "-f"', "git push origin '+main'", 'sh -c "git push --force"'):
            with self.subTest(cmd=cmd):
                self.assertBlocked(self.bash("lead-eng", cmd))


if __name__ == "__main__":
    unittest.main()


class WorkerPushTest(GuardTestCase):
    def test_implementer_pushes_its_own_branch(self):
        for cmd in ("git push -u origin feat/x", "git push origin feat/x", "git push --set-upstream origin fix-1"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(self.bash("worker-implementer", cmd))

    def test_implementer_never_pushes_shared_branches_or_other_forms(self):
        for cmd in ("git push origin main", "git push -u origin develop", "git push origin HEAD:main",
                    "git push", "git push origin", "git push --all origin", "git push origin feat/x --tags",
                    "git push -f origin feat/x", "git push origin $B", "git push origin a b"):
            with self.subTest(cmd=cmd):
                self.assertBlocked(self.bash("worker-implementer", cmd))

    def test_implementer_never_opens_or_merges(self):
        self.assertBlocked(self.bash("worker-implementer", "gh pr create --fill"))
        self.assertBlocked(self.bash("worker-implementer", "gh pr merge 1 --merge"))

    def test_other_workers_still_never_push(self):
        for role in ("worker-tester", "worker-reviewer", "worker-verifier", "brain", "lead-ops"):
            with self.subTest(role=role):
                self.assertBlocked(self.bash(role, "git push -u origin feat/x"))
