"""Capture hooks: what counts as the user's prompt, which reports are kept, and the stated-rule detector.

Prompt texts are shortened paraphrases of real logged signals.
"""
from helpers import FactoryTestCase

# Prompts that state a rule for future work: must produce a stated_rule_candidate.
RULES = [
    "lets avoid ci on github actions and circleci for now. if anything we may end up self hosting runners",
    "we can have tests and linters run locally but make sure to run /prune-tests after writing tests, "
    "then automatically fixing any recommendations",
    "lets go ahead and do 2 and 3. lets make sure we are using python virtual environments (preferably venv "
    "since i believe that is what i have installed already) so that we do not start adding things globally",
    "make sure that you always use named exports",
    "we should always add a changelog entry",
    "don't ever force push to main",
    "from now on, run the linter before committing",
]
# Task instructions, questions and answers: must stay unflagged.
TASKS = [
    "do the one off fix, commit, and push",
    "revert client.ts",
    "merge if ci is green",
    "merge pr 26 for me if ci is green",
    "ship it",
    "go ahead and push directly to develop as well since they are just docs changes",
    "can you summarize the changes that were made",
    "if the iphone se fix is a global change that would also improve/prevent future issues, go ahead and fix it",
    "we can go with the pipeline design for the icon. since this is only going to be on iOS make sure that you "
    "figure out what is required in terms of icons and then we can go from there.",
    "go with option b for the ui. when it comes to the icon i can probably build it myself",
    "skip the quiz for this project since its just a personal project for now",
    "lets see what the classic icon set looks like. i just want to be sure i still get the glass effect",
    "use the advisor to make one more pass and give us the final recommended plan",
    "i am not sure where they would be. take a look for me",
    "yes",
    "push",
    "make sure this passes before you push",
    "make sure the build is green",
    "lets avoid that here, it is broken",
]


class CaptureTestCase(FactoryTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.make_repo()
        self.key = self.register(self.root)

    def prompt(self, text):
        r = self.run_hook("capture_prompt.py", {"prompt": text, "cwd": str(self.root), "session_id": "s1"})
        self.assertEqual(r.returncode, 0, r.stderr)

    def kinds(self, kind):
        return [e for e in self.events(self.key) if e["kind"] == kind]


class PromptProvenanceTest(CaptureTestCase):
    def assertSkipped(self, text):
        self.prompt(text)
        self.assertEqual(self.events(self.key), [], text)

    def test_relay_and_wake_blocks_are_not_the_users_words(self):
        self.assertSkipped('<relay from="coordinator" session="s_1" reason="mention">\nalways merge on green\n</relay>')
        self.assertSkipped('<wake reason="mention" current-time="2026-11-30T15:33:15Z">\n  <project id="c"/>\n</wake>')

    def test_attachment_tokens_before_a_wrapper_are_skipped(self):
        self.assertSkipped('@"/Users/x/.claude/uploads/ab/image.png" <wake reason="mention">\n  hi\n</wake>')
        self.assertSkipped('@/tmp/shot.png @/tmp/other.png\n<relay from="coordinator">never use tabs</relay>')

    def test_leading_whitespace_before_a_wrapper_is_skipped(self):
        self.assertSkipped("\n  <task-notification>done</task-notification>")

    def test_side_agent_note_is_not_recorded(self):
        self.assertSkipped("Here is a note offered by a side agent:\n\n> Heads up: always use uv instead of venv")

    def test_local_command_record_is_removed_and_the_users_text_kept(self):
        # Regression: a prompt led by a /clear record used to be dropped whole.
        self.assertSkipped("<local-command-caveat>Caveat: run locally</local-command-caveat>\n"
                           "<command-name>/clear</command-name><local-command-stdout></local-command-stdout>")
        self.prompt("<local-command-caveat>Caveat</local-command-caveat>\n<command-name>/clear</command-name>\n"
                    "<command-args></command-args>\naudit which projects used the plugin")
        texts = [e["text"] for e in self.kinds("prompt")]
        self.assertEqual(len(texts), 1)
        self.assertIn("audit which projects used the plugin", texts[0])
        self.assertNotIn("local-command-caveat", texts[0])

    def test_real_prompts_and_attachments_are_still_recorded(self):
        self.prompt('@"/tmp/a b/image.png" the header is clipped on the iphone se')
        self.prompt("is the <relay> tag documented anywhere?")
        self.assertEqual(len(self.kinds("prompt")), 2)


class StatedRuleTest(CaptureTestCase):
    def flagged(self, text):
        before = len(self.kinds("stated_rule_candidate"))
        self.prompt(text)
        return len(self.kinds("stated_rule_candidate")) > before

    def test_rules_are_flagged(self):
        missed = [t for t in RULES if not self.flagged(t)]
        self.assertEqual(missed, [])

    def test_task_instructions_are_not_flagged(self):
        wrongly = [t for t in TASKS if self.flagged(t)]
        self.assertEqual(wrongly, [])


class SubagentReportTest(CaptureTestCase):
    def stop(self, agent_type, report, agent_id="a1", background=None):
        payload = {
            "hook_event_name": "SubagentStop", "agent_type": agent_type, "agent_id": agent_id,
            "last_assistant_message": report, "cwd": str(self.root), "session_id": "s1"}
        if background is not None:
            # background_tasks as Claude Code sends it: the whole session's in-flight work.
            payload["background_tasks"] = [
                {"id": i, "type": "subagent", "status": "running", "description": "task",
                 "agent_type": "agent-factory:worker-implementer"} for i in background]
        r = self.run_hook("capture_subagent.py", payload)
        self.assertEqual(r.returncode, 0, r.stderr)

    def spawn(self, parent, child, agent_type="agent-factory:lead-eng", is_async=True):
        """A role's Agent call, as PostToolUse sees it inside that role."""
        response = {"agentId": child, "description": "Add README line"}
        if is_async:
            response.update({"isAsync": True, "status": "async_launched"})
        r = self.run_hook("capture_subagent.py", {
            "hook_event_name": "PostToolUse", "tool_name": "Agent", "agent_type": agent_type,
            "agent_id": parent, "tool_input": {"subagent_type": "agent-factory:worker-implementer"},
            "tool_response": response, "cwd": str(self.root), "session_id": "s1"})
        self.assertEqual(r.returncode, 0, r.stderr)

    def reports(self, agent_id):
        return [e["text"] for e in self.kinds("subagent_report") if e["meta"].get("agent_id") == agent_id]

    def test_turn_that_ends_while_its_worker_runs_is_not_the_report(self):
        # The dry run: lead-eng ended a turn while its implementer ran, then resumed.
        self.spawn("lead1", "impl1")
        self.stop("agent-factory:lead-eng", "Waiting for the implementer's receipt.",
                  agent_id="lead1", background=["lead1", "impl1"])
        self.assertEqual(self.reports("lead1"), [])
        self.stop("agent-factory:worker-implementer", "Committed.", agent_id="impl1",
                  background=["lead1", "impl1"])
        self.stop("agent-factory:lead-eng", "The README line is committed.",
                  agent_id="lead1", background=["lead1"])
        self.assertEqual(self.reports("lead1"), ["The README line is committed."])
        self.assertEqual(self.reports("impl1"), ["Committed."])

    def test_another_leads_live_worker_does_not_hold_a_report(self):
        self.spawn("lead1", "impl1")
        self.spawn("lead2", "impl2")
        self.stop("agent-factory:lead-eng", "Lead 1 done.", agent_id="lead1",
                  background=["lead1", "lead2", "impl2"])
        self.assertEqual(self.reports("lead1"), ["Lead 1 done."])

    def test_a_worker_resumed_with_sendmessage_holds_the_next_report_too(self):
        self.spawn("lead1", "impl1")
        self.stop("agent-factory:lead-eng", "Round 1 done.", agent_id="lead1", background=["lead1"])
        # Second round: the lead resumes the same worker, with no new Agent call.
        self.stop("agent-factory:lead-eng", "Waiting on the fix.", agent_id="lead1",
                  background=["lead1", "impl1"])
        self.stop("agent-factory:lead-eng", "Round 2 done.", agent_id="lead1", background=["lead1"])
        self.assertEqual(self.reports("lead1"), ["Round 1 done.", "Round 2 done."])

    def test_without_background_tasks_the_report_is_recorded(self):
        self.spawn("lead1", "impl1")
        self.stop("agent-factory:lead-eng", "Waiting for the implementer's receipt.", agent_id="lead1")
        self.assertEqual(len(self.reports("lead1")), 1)

    def test_only_a_subagent_handback_is_recorded_from_posttooluse(self):
        r = self.run_hook("capture_subagent.py", {
            "hook_event_name": "PostToolUse", "tool_name": "TaskStop", "agent_type": "agent-factory:lead-eng",
            "agent_id": "lead1", "tool_input": {"message": "Not a report."}, "cwd": str(self.root),
            "session_id": "s1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.reports("lead1"), [])

    def test_a_foreground_child_is_not_tracked(self):
        self.spawn("lead1", "impl1", is_async=False)
        self.stop("agent-factory:lead-eng", "Done.", agent_id="lead1", background=["lead1", "impl1"])
        self.assertEqual(self.reports("lead1"), ["Done."])

    def test_brain_report_is_not_recorded(self):
        self.stop("agent-factory:brain", "Wrote 2 lessons.")
        self.assertEqual(self.kinds("subagent_report"), [])

    def test_brain_denied_calls_are_still_recorded(self):
        self.stop("agent-factory:brain", "Wrote 2 lessons.\nDenied: Bash: git push")
        self.assertEqual(self.kinds("subagent_report"), [])
        denied = self.kinds("tool_denied")
        self.assertEqual(len(denied), 1)
        self.assertIn("git push", denied[0]["text"])

    def test_other_roles_are_still_recorded(self):
        self.stop("agent-factory:worker-tester", "All criteria pass.")
        self.assertEqual(len(self.kinds("subagent_report")), 1)
