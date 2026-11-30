from helpers import FactoryTestCase


class SmokeTest(FactoryTestCase):
    def test_register_and_capture_prompt(self):
        root = self.make_repo()
        key = self.register(root)
        self.assertTrue((self.data / "projects" / key / "project.json").is_file())
        r = self.run_hook("capture_prompt.py", {"prompt": "fix the login page", "cwd": str(root), "session_id": "s1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        kinds = [e["kind"] for e in self.events(key)]
        self.assertIn("prompt", kinds)
