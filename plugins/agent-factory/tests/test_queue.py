import datetime

from helpers import FactoryTestCase

from agent_factory import queue_items


class QueueAgeTest(FactoryTestCase):
    def test_age_label(self):
        now = datetime.datetime(2026, 11, 30, 12, 0, 0, tzinfo=datetime.timezone.utc)
        self.assertEqual(queue_items.age_label("2026-11-30T11:15:00Z", now), "45m")
        self.assertEqual(queue_items.age_label("2026-11-30T07:00:00Z", now), "5h")
        self.assertEqual(queue_items.age_label("2026-11-22T12:00:00Z", now), "8d")
        self.assertEqual(queue_items.age_label("garbage", now), "?")

    def test_queue_list_shows_age_column(self):
        root = self.make_repo()
        key = self.register(root)
        qid = queue_items.add_item(key, "Debt: old note", kind="note")
        out = self.cli("queue", "list", cwd=root).stdout.strip().splitlines()
        self.assertEqual(len(out), 1)
        cols = out[0].split()
        self.assertEqual(cols[:4], [qid, "open", "note", "0m"])
        self.assertEqual(" ".join(cols[4:]), "Debt: old note")

    def test_old_item_shows_days(self):
        root = self.make_repo()
        key = self.register(root)
        qid = queue_items.add_item(key, "Old", kind="note")
        p = self.data / "projects" / key / "queue" / (qid + ".md")
        p.write_text(p.read_text().replace(
            [l for l in p.read_text().splitlines() if l.startswith("created")][0],
            "created: 2020-01-01T00:00:00Z"))
        out = self.cli("queue", "list", cwd=root).stdout.split()
        self.assertTrue(out[3].endswith("d"), out)
