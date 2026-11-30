import json
import os
import time

from helpers import FactoryTestCase


class SessionContextTest(FactoryTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.make_repo()
        self.key = self.register(self.root)

    def add(self, rule, roles="all", **flags):
        args = ["lesson", "add", "--rule", rule, "--roles", roles]
        for k, v in flags.items():
            args += ["--" + k, v]
        return self.cli(*args, cwd=self.root).stdout.strip()

    def start(self, session="s1"):
        r = self.run_hook("session_start.py", {"cwd": str(self.root), "session_id": session})
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"] if r.stdout.strip() else ""

    def prompt(self, session="s1", **extra):
        payload = {"cwd": str(self.root), "session_id": session, "prompt": "go"}
        payload.update(extra)
        r = self.run_hook("refresh_context.py", payload)
        self.assertEqual(r.returncode, 0, r.stderr)
        if not r.stdout.strip():
            return ""
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "UserPromptSubmit")
        return out["additionalContext"]

    def test_session_start_includes_lessons_for_any_role_but_not_brain_only(self):
        self.add("Use tabs in this repo", roles="worker-implementer", scope="project")
        self.add("Keep PRs small", roles="lead-eng")
        self.add("Weigh signals twice", roles="brain")
        self.add("Maybe prefer short names", source="inferred")
        text = self.start()
        self.assertIn("Use tabs in this repo", text)
        self.assertIn("Keep PRs small", text)
        self.assertIn("Maybe prefer short names (on trial)", text)
        self.assertNotIn("Weigh signals twice", text)

    def test_session_start_marks_last_applied(self):
        lid = self.add("Use tabs in this repo", scope="project")
        self.start()
        shown = self.cli("lesson", "show", lid, cwd=self.root).stdout
        self.assertNotIn("last_applied: null", shown)

    def test_refresh_is_silent_until_lessons_change(self):
        lid = self.add("Use tabs in this repo", scope="project")
        self.start()
        self.assertEqual(self.prompt(), "")
        self.add("Never amend pushed commits")
        text = self.prompt()
        self.assertIn("Never amend pushed commits", text)
        self.assertNotIn("Use tabs", text)
        self.assertIn("SendMessage", text)
        self.assertEqual(self.prompt(), "")
        self.cli("lesson", "forget", lid, cwd=self.root)
        text = self.prompt()
        self.assertIn("No longer apply", text)
        self.assertIn("Use tabs in this repo", text)
        self.assertEqual(self.prompt(), "")

    def test_refresh_reports_a_reworded_lesson(self):
        lid = self.add("Use tabs", source="inferred")
        self.start()
        self.cli("lesson", "set", lid, "--rule", "Use two spaces", cwd=self.root)
        self.assertIn("Use two spaces", self.prompt())

    def test_refresh_skips_factory_roles_unregistered_projects_and_bad_sessions(self):
        self.add("Use tabs in this repo", scope="project")
        self.start()
        self.add("Keep PRs small")
        self.assertEqual(self.prompt(agent_type="agent-factory:lead-eng"), "")
        self.assertEqual(self.prompt(cwd=str(self.make_repo("other"))), "")
        self.assertEqual(self.prompt(session="../evil"), "")
        self.assertFalse((self.data / "state" / "sessions" / "evil.json").exists())
        self.assertIn("Keep PRs small", self.prompt())

    def test_refresh_without_saved_state_sets_a_baseline(self):
        self.add("Keep PRs small")
        self.assertEqual(self.prompt(session="fresh"), "")
        self.add("Never amend pushed commits")
        self.assertIn("Never amend", self.prompt(session="fresh"))

    def test_old_session_state_is_pruned_at_start(self):
        self.start("old")
        old = self.data / "state" / "sessions" / "old.json"
        self.assertTrue(old.is_file())
        stale = time.time() - 20 * 86400
        os.utime(old, (stale, stale))
        self.start("new")
        self.assertFalse(old.exists())
        self.assertTrue((self.data / "state" / "sessions" / "new.json").is_file())

    def test_export_write_keeps_outside_text_and_is_idempotent(self):
        self.add("Use tabs in this repo", scope="project")
        self.add("Keep PRs small")
        self.add("Weigh signals twice", roles="brain")
        self.add("Maybe short names", source="inferred")
        printed = self.cli("lesson", "export", cwd=self.root).stdout
        self.assertEqual(sorted(printed.splitlines()), ["- Keep PRs small", "- Use tabs in this repo"])
        f = self.root / "AGENTS.md"
        f.write_text("# Agents\n\nIntro.\n\n## Standing rules\n\n- Hand written rule\n\n## Other\n\nTail.\n")
        self.cli("lesson", "export", "--write", str(f), cwd=self.root)
        first = f.read_text()
        self.assertIn("<!-- agent-factory:lessons start -->", first)
        self.assertIn("- Keep PRs small", first)
        self.assertNotIn("Weigh signals", first)
        self.assertIn("Intro.\n\n## Standing rules\n\n<!-- agent-factory", first)
        self.assertIn("- Hand written rule\n\n## Other\n\nTail.\n", first)
        self.cli("lesson", "export", "--write", str(f), cwd=self.root)
        self.assertEqual(f.read_text(), first)
        # A changed set replaces only the managed block.
        self.add("Run the linter")
        self.cli("lesson", "export", "--write", str(f), cwd=self.root)
        third = f.read_text()
        self.assertIn("- Run the linter", third)
        self.assertEqual(third.count("<!-- agent-factory:lessons start -->"), 1)
        self.assertTrue(third.startswith("# Agents\n\nIntro.\n\n## Standing rules\n\n"))
        self.assertTrue(third.endswith("- Hand written rule\n\n## Other\n\nTail.\n"))

    def test_export_write_creates_heading_and_file(self):
        self.add("Keep PRs small")
        f = self.root / "AGENTS.md"
        f.write_text("# Agents\n\nIntro.")
        self.cli("lesson", "export", "--write", str(f), cwd=self.root)
        text = f.read_text()
        self.assertTrue(text.startswith(
            "# Agents\n\nIntro.\n\n## Standing rules\n\n<!-- agent-factory:lessons start -->\n- Keep PRs small\n"))
        g = self.root / "NEW.md"
        self.cli("lesson", "export", "--write", str(g), cwd=self.root)
        self.assertTrue(g.read_text().startswith("## Standing rules\n\n"))
