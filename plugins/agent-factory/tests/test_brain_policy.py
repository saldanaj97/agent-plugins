"""The brain_runs option (lib/agent_factory/brain_policy.py) and the hooks that record it."""
import json
import os
import unittest

from helpers import FactoryTestCase

ENV = "CLAUDE_PLUGIN_OPTION_BRAIN_RUNS"


class BrainPolicyTestCase(FactoryTestCase):
    def setUp(self):
        super().setUp()
        self._saved_opt = os.environ.pop(ENV, None)
        from agent_factory import brain_policy, events
        self.P = brain_policy
        self.E = events
        self.root = self.make_repo()
        self.key = self.register(self.root)

    def tearDown(self):
        os.environ.pop(ENV, None)
        if self._saved_opt is not None:
            os.environ[ENV] = self._saved_opt
        super().tearDown()

    def signals(self, n, kind="prompt"):
        for i in range(n):
            self.E.add_event(kind, f"signal {i}", project=self.key)

    def due(self, setting):
        os.environ[ENV] = setting
        return self.P.due(self.key)


class SettingTest(BrainPolicyTestCase):
    def test_default_is_when_pending(self):
        self.assertEqual(self.P.setting(), "when_pending")

    def test_unknown_value_falls_back_to_default(self):
        os.environ[ENV] = "hourly"
        self.assertEqual(self.P.setting(), "when_pending")

    def test_record_lets_the_cli_see_the_option(self):
        os.environ[ENV] = "manual"
        self.P.record()
        os.environ.pop(ENV)
        self.assertEqual(self.P.setting(), "manual")
        self.assertEqual(self.cli("brain", "setting", cwd=self.root).stdout.strip(), "manual")

    def test_record_without_the_option_clears_an_old_value(self):
        # The user reset brain_runs in /config: the hook sees no option, so the default applies.
        os.environ[ENV] = "manual"
        self.P.record()
        os.environ.pop(ENV)
        self.assertEqual(self.P.record(), "when_pending")
        self.assertEqual(self.P.setting(), "when_pending")


class DueTest(BrainPolicyTestCase):
    def test_nothing_waiting_is_never_due(self):
        for s in self.P.SETTINGS:
            self.assertFalse(self.due(s)["due"], s)

    def test_after_each_report_runs_on_one_signal(self):
        self.signals(1)
        self.assertTrue(self.due("after_each_report")["due"])

    def test_when_pending_waits_for_five_signals(self):
        self.signals(4)
        self.assertFalse(self.due("when_pending")["due"])
        self.signals(1)
        self.assertTrue(self.due("when_pending")["due"])

    def test_when_pending_runs_on_a_stated_rule(self):
        self.signals(1, kind="stated_rule_candidate")
        self.assertTrue(self.due("when_pending")["due"])

    def test_daily_runs_once_a_day(self):
        self.signals(2)
        self.assertTrue(self.due("daily")["due"])
        last = self.E.pending([self.E.bucket_name(self.key)])[0]["id"]
        self.E.mark_done(last, project=self.key)  # a brain run just now
        self.assertFalse(self.due("daily")["due"])

    def test_manual_never_runs(self):
        self.signals(20, kind="stated_rule_candidate")
        self.assertFalse(self.due("manual")["due"])

    def test_cli_prints_due_line(self):
        self.signals(5)
        out = self.cli("brain", "due", cwd=self.root).stdout
        self.assertTrue(out.startswith("due: 5 signals waiting"), out)
        data = json.loads(self.cli("brain", "due", "--json", cwd=self.root).stdout)
        self.assertEqual(data["setting"], "when_pending")


class HookTest(BrainPolicyTestCase):
    def test_session_start_records_and_manual_drops_the_nudge(self):
        self.signals(20)
        r = self.run_hook("session_start.py", {"cwd": str(self.root), "session_id": "s1"}, **{ENV: "manual"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("Consolidate pending signals", r.stdout)
        self.assertEqual(self.P.recorded(), "manual")

    def test_session_start_nudges_when_due(self):
        self.signals(20)
        r = self.run_hook("session_start.py", {"cwd": str(self.root), "session_id": "s1"}, **{ENV: "when_pending"})
        self.assertIn("Consolidate pending signals", r.stdout)

    def test_prompt_hook_records_a_change_made_mid_session(self):
        self.run_hook("refresh_context.py", {"cwd": str(self.root), "session_id": "s1", "prompt": "hi"},
                      **{ENV: "daily"})
        self.assertEqual(self.P.recorded(), "daily")


if __name__ == "__main__":
    unittest.main()
