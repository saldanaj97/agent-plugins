import json
import os
import subprocess
import time

from helpers import BIN, FactoryTestCase

from agent_factory import team


def member(id, name, status, parent=None, **extra):
    rank = "lead" if name.startswith("lead-") else "brain" if name == "brain" else "worker"
    m = {"id": id, "parentId": parent, "name": name, "rank": rank, "status": status,
         "label": name + " task", "startTime": 0}
    m.update(extra)
    return m


class TeamViewTest(FactoryTestCase):
    def write(self, session, project, members, age=0, **extra):
        folder = self.data / "teams"
        folder.mkdir(parents=True, exist_ok=True)
        now = time.time() - age
        body = {"sessionId": session, "project": project, "branch": None, "chiefActive": True,
                "members": members, "updatedAt": now * 1000}
        body.update(extra)
        path = folder / (session + ".json")
        path.write_text(json.dumps(body), encoding="utf-8")
        os.utime(path, (now, now))
        return path

    def test_live_chiefs_only(self):
        self.write("aaaa1111", "trading", [member("l1", "lead-eng", "running")])
        self.write("bbbb2222", "atlaris", [], age=team.STALE_S + 5)
        self.write("cccc3333", "career-ops-client", [], ended=True)
        (self.data / "teams" / "half.json").write_text('{"sessionId":', encoding="utf-8")
        chiefs = team.load(self.data / "teams", time.time())
        self.assertEqual([c["project"] for c in chiefs], ["trading"])

    def test_one_heading_per_chief_with_its_tree(self):
        self.write("6ea38e49", "career-ops-client", [
            member("l1", "lead-eng", "waiting"),
            member("w1", "worker-implementer", "running", "l1"),
            member("w2", "worker-tester", "completed", "l1", hidden=True),
        ])
        self.write("e2fc5038", "career-ops-client", [member("l2", "lead-design", "running")])
        self.write("aaaa1111", "trading", [member("l3", "lead-product", "completed")])
        chiefs = team.load(self.data / "teams", time.time())
        text = team.plain(team.render(chiefs, set(), 0))
        self.assertEqual(text.splitlines(), [
            "1 ▾ chief · career-ops-client #6ea3  2 working · 1 done",
            "  └─ lead-eng ● waiting on worker-implementer lead-eng task",
            "     └─ worker-implementer ● working worker-implementer task",
            "2 ▾ chief · career-ops-client #e2fc  1 working",
            "  └─ lead-design ● working lead-design task",
            "3 ▾ chief · trading  1 done",
            "  └─ lead-product done lead-product task",
        ])

    def test_folding_hides_a_chiefs_roles_and_is_kept(self):
        self.write("aaaa1111", "trading", [member("l1", "lead-eng", "running")])
        chiefs = team.load(self.data / "teams", time.time())
        folded = team.toggle(chiefs, set(), "1")
        self.assertEqual(team.plain(team.render(chiefs, folded, 0)), "1 ▸ chief · trading  1 working")
        team.save_folded(folded)
        self.assertEqual(team.load_folded(), {"aaaa1111"})
        self.assertEqual(team.toggle(chiefs, folded, "1"), set())
        self.assertEqual(team.toggle(chiefs, folded, "7"), folded)
        self.assertEqual(team.toggle(chiefs, set(), "a"), {"aaaa1111"})

    def test_cli_prints_the_view_off_a_terminal(self):
        self.write("aaaa1111", "trading", [member("l1", "lead-eng", "running")])
        r = subprocess.run([str(BIN), "team"], capture_output=True, text=True, env=self.env())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1 ▾ chief · trading  1 working", r.stdout)

    def test_cli_with_nothing_running(self):
        r = subprocess.run([str(BIN), "team", "--once"], capture_output=True, text=True, env=self.env())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("No chief or factory roles running", r.stdout)

    def test_link_bin_points_at_this_plugin(self):
        link = team.link_bin(str(BIN.parents[1]))
        self.assertEqual(os.path.realpath(link), os.path.realpath(BIN))
        team.link_bin(str(BIN.parents[1]))  # again: replaced, not an error
        self.assertTrue(link.is_symlink())

    def test_a_file_caught_mid_write_keeps_its_last_good_copy(self):
        path = self.write("aaaa1111", "trading", [member("l1", "lead-eng", "running")])
        last_good = {}
        self.assertEqual(len(team.load(self.data / "teams", time.time(), last_good)), 1)
        path.write_text('{"sessionId": "aaaa', encoding="utf-8")
        chiefs = team.load(self.data / "teams", time.time(), last_good)
        self.assertEqual([c["project"] for c in chiefs], ["trading"])
        # Without the cache it drops out, as before.
        self.assertEqual(team.load(self.data / "teams", time.time()), [])

    def test_watch_without_curses_prints_the_view(self):
        import builtins
        import io
        from unittest import mock

        self.write("aaaa1111", "trading", [member("l1", "lead-eng", "running")])
        real_import = builtins.__import__

        def no_curses(name, *args, **kwargs):
            if name == "curses":
                raise ImportError("no curses here")
            return real_import(name, *args, **kwargs)

        out = io.StringIO()
        real_plain = team.watch_plain
        with mock.patch("builtins.__import__", no_curses), mock.patch("sys.stdout", out), \
                mock.patch.object(team, "watch_plain", lambda: real_plain(clear=False, rounds=1)):
            self.assertEqual(team.watch(), 0)
        self.assertIn("1 ▾ chief · trading  1 working", out.getvalue())
        self.assertIn("Ctrl+C to close", out.getvalue())

    def test_watch_without_a_usable_terminal_prints_the_view(self):
        import curses
        import io
        from unittest import mock

        self.write("aaaa1111", "trading", [member("l1", "lead-eng", "running")])

        def no_terminal(_run):
            raise curses.error("setupterm: could not find terminal")

        out = io.StringIO()
        real_plain = team.watch_plain
        with mock.patch.object(curses, "wrapper", no_terminal), mock.patch("sys.stdout", out), \
                mock.patch.object(team, "watch_plain", lambda: real_plain(clear=False, rounds=1)):
            self.assertEqual(team.watch(), 0)
        self.assertIn("1 ▾ chief · trading  1 working", out.getvalue())
