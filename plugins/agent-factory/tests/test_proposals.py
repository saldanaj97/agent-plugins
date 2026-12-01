"""Hard limits decide what waits for the user, and the session asks about each waiting lesson once."""
import json

from helpers import FactoryTestCase


def context(result):
    out = result.stdout.strip()
    return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""


class ProposalTestCase(FactoryTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.make_repo()
        self.key = self.register(self.root)

    def add(self, rule, *flags):
        return self.cli("lesson", "add", "--rule", rule, "--scope", "project", "--project", self.key,
                        "--evidence", "e-1", *flags, cwd=self.root).stdout.strip()

    def show(self, lid):
        return json.loads(self.cli("lesson", "show", lid, "--json", cwd=self.root).stdout)

    def start(self, session):
        r = self.run_hook("session_start.py", {"cwd": str(self.root), "session_id": session})
        self.assertEqual(r.returncode, 0, r.stderr)
        return context(r)

    def prompt(self, session, text="next"):
        payload = {"cwd": str(self.root), "session_id": session, "prompt": text}
        r = self.run_hook("refresh_context.py", payload)
        self.assertEqual(r.returncode, 0, r.stderr)
        return context(r)


class HardLimitTest(ProposalTestCase):
    def test_stated_rule_that_loosens_a_hard_limit_waits(self):
        lid = self.add("Push docs-only changes without asking.", "--loosens", "push")
        l = self.show(lid)
        self.assertEqual((l["status"], l["safety"], l["loosens"]), ("proposed", True, "push"))

    def test_stated_rule_with_no_hard_limit_is_active_at_once(self):
        # Regression for the trading lesson: the user's own rule waited 8 days only because the
        # brain flagged "deletes tests inside a reviewed change" as safety.
        lid = self.add("After writing tests, run /prune-tests and apply its recommendations.")
        self.assertEqual(self.show(lid)["status"], "active")

    def test_unknown_limit_is_refused(self):
        r = self.cli("lesson", "add", "--rule", "x", "--loosens", "everything", cwd=self.root, check=False)
        self.assertNotEqual(r.returncode, 0)

    def test_older_safety_flag_still_waits(self):
        lid = self.add("Skip review on typo fixes.", "--safety")
        self.assertEqual(self.show(lid)["status"], "proposed")

    def test_list_names_the_limit(self):
        self.add("Merge on green CI.", "--loosens", "merge")
        out = self.cli("lesson", "list", "--status", "proposed", cwd=self.root).stdout
        self.assertIn("loosens:merge", out)


class AskOnceTest(ProposalTestCase):
    def test_session_start_asks_once_across_sessions(self):
        lid = self.add("Push docs-only changes without asking.", "--loosens", "push")
        first = self.start("s1")
        self.assertIn(lid, first)
        self.assertIn("Accept, Edit and Skip", first)
        self.assertIn(f"agent-factory lesson accept <id>", first)
        self.assertIn("pushing or opening pull requests without asking", first)
        self.assertTrue(self.show(lid)["asked"])
        self.assertNotIn(lid, self.start("s2"))

    def test_lesson_proposed_mid_session_is_asked_on_the_next_prompt(self):
        self.start("s1")
        self.assertEqual(self.prompt("s1"), "")
        lid = self.add("Merge on green CI.", "--loosens", "merge")
        self.assertIn(lid, self.prompt("s1"))
        self.assertNotIn(lid, self.prompt("s1"))

    def test_contradicted_active_lesson_is_asked_about_again(self):
        lid = self.add("Use tabs.")
        self.start("s1")
        self.cli("lesson", "contradict", lid, "--evidence", "e-2", cwd=self.root)
        self.assertEqual(self.show(lid)["status"], "proposed")
        text = self.start("s2")
        self.assertIn(lid, text)
        self.assertIn("went against it", text)

    def test_answered_lesson_is_not_asked(self):
        lid = self.add("Merge on green CI.", "--loosens", "merge")
        self.cli("lesson", "accept", lid, cwd=self.root)
        self.assertNotIn("wait for the user's answer", self.start("s1"))


class BrainNowTest(ProposalTestCase):
    def capture(self, text):
        r = self.run_hook("capture_prompt.py", {"cwd": str(self.root), "session_id": "s1", "prompt": text})
        self.assertEqual(r.returncode, 0, r.stderr)
        return context(r)

    def test_stated_rule_starts_the_brain_in_session(self):
        self.assertIn("agent-factory:brain", self.capture("From now on, always run the linter before committing."))

    def test_task_instruction_does_not(self):
        self.assertEqual(self.capture("fix the header on the settings screen"), "")
