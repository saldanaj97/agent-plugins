import json
from datetime import datetime, timedelta, timezone

from helpers import FactoryTestCase

from agent_factory import lessons, status


def _ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


class StatusTest(FactoryTestCase):
    def setUp(self):
        super().setUp()
        self.a = self.register(self.make_repo("alpha"))
        self.b = self.register(self.make_repo("beta"))

    def propose(self, project, rule="Always run the linter", created=None):
        return lessons.add_lesson(rule, scope="project", project=project, source="inferred",
                                  status="proposed", created=created)

    def seen_file(self):
        return json.loads((self.data / "state" / "seen.json").read_text())

    def test_empty_when_nothing_waits(self):
        self.assertEqual(status.status_info(self.a)["line"], "")
        self.assertEqual(status.status_line(self.a, mark=True), "")

    def test_proposed_lesson_still_shows_after_mark_seen(self):
        # Regression: a proposed lesson used to vanish once the status had been marked seen.
        self.propose(self.a, created=_ago(8))
        first = status.status_line(self.a, mark=True)
        self.assertIn("1 lesson waits for your answer (8 days, /agent-factory:brain)", first)
        self.assertIn("1 lesson waits", status.status_line(self.a))

    def test_age_is_of_the_oldest(self):
        self.propose(self.a, rule="one", created=_ago(3))
        self.propose(self.a, rule="two", created=_ago(10))
        self.assertIn("2 lessons wait for your answer (10 days,", status.status_line(self.a))

    def test_marking_one_project_keeps_the_other_new(self):
        self.propose(self.a, created=_ago(1))
        self.propose(self.b, rule="beta rule", created=_ago(1))
        status.mark_seen(self.a)
        self.assertEqual(status.status_info(self.a)["proposed_new"], 0)
        self.assertEqual(status.status_info(self.b)["proposed_new"], 1)
        s = self.seen_file()
        self.assertIn(self.a, s["projects"])
        self.assertNotIn(self.b, s["projects"])
        self.assertNotIn("last_status_shown", s)

    def test_queue_new_is_per_project(self):
        self.cli("queue", "add", "--title", "look at this", cwd=self.tmp / "alpha")
        self.assertEqual(status.status_info(self.a)["queue_new"], 1)
        status.mark_seen(self.a)
        self.assertEqual(status.status_info(self.a)["queue_new"], 0)
        self.assertEqual(status.status_info(self.a)["queue_open"], 1)

    def test_legacy_global_seen_is_honored(self):
        self.propose(self.a, created=_ago(5))
        (self.data / "state").mkdir(parents=True, exist_ok=True)
        (self.data / "state" / "seen.json").write_text(json.dumps({"last_status_shown": _ago(0)}))
        info = status.status_info(self.a)
        self.assertEqual(info["proposed_new"], 0)
        self.assertEqual(info["proposed_total"], 1)
        # a project entry takes over from the legacy value
        status.mark_seen(self.a)
        s = self.seen_file()
        self.assertIn("last_status_shown", s)
        self.assertIn(self.a, s["projects"])

    def test_mark_without_project_moves_only_the_global_value(self):
        status.mark_seen()
        s = self.seen_file()
        self.assertIn("last_status_shown", s)
        self.assertNotIn("projects", s)

    def test_cli_mark_seen_marks_cwd_project_only(self):
        self.propose(self.a, created=_ago(1))
        self.cli("status", "--mark-seen", cwd=self.tmp / "alpha")
        s = self.seen_file()
        self.assertEqual(list(s["projects"]), [self.a])
        r = self.cli("status", cwd=self.tmp / "alpha")
        self.assertIn("lesson waits for your answer", r.stdout)
