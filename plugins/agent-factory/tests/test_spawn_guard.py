"""PreToolUse spawn guard (hooks/spawn_guard.py): factory agents start unnamed, as subagents."""
import unittest

from helpers import FactoryTestCase


class SpawnGuardTest(FactoryTestCase):
    def call(self, tool_input, tool="Agent", agent_type=None):
        payload = {"tool_name": tool, "tool_input": tool_input, "cwd": str(self.tmp)}
        if agent_type:
            payload["agent_type"] = agent_type
        return self.run_hook("spawn_guard.py", payload)

    def test_named_factory_agent_is_refused(self):
        r = self.call({"subagent_type": "agent-factory:lead-eng", "name": "lead-eng-icon", "prompt": "x"})
        self.assertEqual(r.returncode, 2)
        self.assertIn("without a name", r.stderr)

    def test_named_brain_is_refused(self):
        r = self.call({"subagent_type": "agent-factory:brain", "name": "brain", "prompt": "x"}, tool="Task")
        self.assertEqual(r.returncode, 2)

    def test_unnamed_factory_agent_passes(self):
        r = self.call({"subagent_type": "agent-factory:lead-eng", "prompt": "x", "run_in_background": True})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_other_agents_keep_their_names(self):
        r = self.call({"subagent_type": "Explore", "name": "scout", "prompt": "x"})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_blank_name_passes(self):
        r = self.call({"subagent_type": "agent-factory:worker-implementer", "name": "  ", "prompt": "x"},
                      agent_type="agent-factory:lead-eng")
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
