import json
import os
import subprocess
import sys

from helpers import FactoryTestCase, HOOKS, PLUGIN_ROOT


class CodexHooksTest(FactoryTestCase):
    def setUp(self):
        super().setUp()
        manifest = json.loads((PLUGIN_ROOT / ".codex-plugin/plugin.json").read_text())
        self.config = json.loads((PLUGIN_ROOT / manifest["hooks"]).read_text())

    def test_manifest_matches_shared_registrations(self):
        result = subprocess.run(
            [sys.executable, str(HOOKS / "build_codex_manifest.py"), "--check"],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_shared_data_and_context_through_codex_commands(self):
        root = self.make_repo()
        key = self.register(root)
        self.cli("lesson", "add", "--rule", "Keep commits small", cwd=root)
        pointer = self.tmp / "config/agent-factory/data_dir"
        pointer.parent.mkdir(parents=True, exist_ok=True)
        pointer.write_text(str(self.data) + "\n")

        def dispatch(event, **payload):
            env = self.env(PLUGIN_ROOT=PLUGIN_ROOT)
            env.pop("AGENT_FACTORY_DATA")
            env.pop("CLAUDE_PLUGIN_ROOT")
            output = []
            for group in self.config["hooks"][event]:
                for hook in group["hooks"]:
                    result = subprocess.run(
                        hook["command"], shell=True, env=env, cwd=root,
                        input=json.dumps({"cwd": str(root), "session_id": "codex-test",
                                          "hook_event_name": event, **payload}),
                        capture_output=True, text=True, timeout=hook["timeout"],
                    )
                    self.assertEqual((result.returncode, result.stderr), (0, ""))
                    if result.stdout:
                        response = json.loads(result.stdout)["hookSpecificOutput"]
                        self.assertEqual(response["hookEventName"], event)
                        output.append(response["additionalContext"])
            return "\n".join(output)

        self.assertIn("Keep commits small", dispatch("SessionStart", source="startup"))
        self.assertEqual(pointer.read_text().strip(), str(self.data))
        self.cli("lesson", "add", "--rule", "Use plain headings", cwd=root)
        prompt = "From now on, use short filenames."
        output = dispatch("UserPromptSubmit", prompt=prompt)
        self.assertIn("Use plain headings", output)
        self.assertNotIn("SendMessage", output)
        self.assertNotIn("agent-factory:brain", output)
        self.assertTrue(any(e["kind"] == "stated_rule_candidate" for e in self.events(key)))
