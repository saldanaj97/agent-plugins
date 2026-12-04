"""Phase 4: the merge gate, its ticket and the guard's ticketed lead merge.
GitHub is a fake; nothing here touches a real PR or merges anything."""
import datetime
import json
import os

from helpers import FactoryTestCase
from test_guard import GuardTestCase
from test_review_calibrate import stored

from agent_factory import lessons, paths, prs, projects, review, review_calibrate as rc, review_gate as rg
from agent_factory.util import write_json

SHA = "a" * 40
OTHER = "b" * 40
URL = "https://github.com/o/r/pull/12"
MERGE = f"gh pr merge {URL} --match-head-commit {SHA} --merge"


class GateGH:
    """Answers the gate's read-only calls."""

    def __init__(self, head=SHA, state="open", draft=False, mergeable="clean", ci="green", unresolved=0):
        self.head, self.state, self.draft, self.mergeable, self.ci, self.unresolved = (
            head, state, draft, mergeable, ci, unresolved)
        self.calls = []

    def __call__(self, args, paginate=False):
        self.calls.append(list(args))
        path = args[0]
        if path == "repos/o/r/pulls/12":
            return json.dumps({"state": self.state, "draft": self.draft, "merged": False,
                               "mergeable_state": self.mergeable, "head": {"sha": self.head}})
        if path == "repos/o/r":
            return json.dumps({"allow_merge_commit": True, "allow_squash_merge": True})
        if path.startswith(f"repos/o/r/commits/{self.head}/check-runs"):
            ok = self.ci == "green"
            return json.dumps({"total_count": 1, "check_runs": [
                {"status": "completed", "conclusion": "success" if ok else "failure"}]})
        if path == f"repos/o/r/commits/{self.head}/status":
            return json.dumps({"total_count": 0, "state": "pending"})
        if path == "graphql":
            nodes = [{"isResolved": False}] * self.unresolved + [{"isResolved": True}]
            return json.dumps({"data": {"repository": {"pullRequest": {"reviewThreads": {
                "totalCount": len(nodes), "nodes": nodes}}}}})
        raise AssertionError(f"unexpected gh call: {args}")

    def writes(self):
        return [c for c in self.calls if "-X" in c or "--method" in c]


def track(url=URL):
    paths.ensure_layout()
    write_json(prs.store_path(), {"tracked": {"o/r#12": {"url": url}}})


class GateCase(FactoryTestCase):
    def setUp(self):
        super().setUp()
        self.key = self.register(self.make_repo(remote="git@github.com:o/r.git"))
        track()

    def gate(self, **gh):
        g = GateGH(**gh)
        r = rg.gate(URL, gh=g, now="2026-12-20T00:00:00Z")
        self.assertEqual(g.writes(), [], "the gate never writes to GitHub")
        return r


class GateTest(GateCase):
    def test_low_tier_with_everything_green_gets_a_ticket(self):
        stored(tier="low")
        r = self.gate()
        self.assertTrue(r["allowed"], r["reasons"])
        self.assertEqual(r["command"], MERGE)
        t = json.loads(rg.ticket_file("o/r", 12).read_text())
        self.assertEqual((t["head_sha"], t["number"], t["expires_at"]), (SHA, 12, "2026-12-20T00:15:00Z"))
        doc = json.loads(review.store_file("o/r", 12).read_text())
        self.assertEqual(doc["agent_merge"]["head_sha"], SHA)

    def test_untracked_pr_waits_for_the_user(self):
        write_json(prs.store_path(), {"tracked": {}})
        stored(tier="low")
        r = self.gate()
        self.assertFalse(r["allowed"])
        self.assertTrue(any("not a factory pull request" in x for x in r["reasons"]))
        self.assertFalse(rg.ticket_file("o/r", 12).exists())

    def test_medium_waits_by_default(self):
        stored(tier="medium")
        r = self.gate()
        self.assertFalse(r["allowed"])
        self.assertTrue(any("tier medium needs the user's approval" in x for x in r["reasons"]))

    def test_medium_allowed_by_project_setting(self):
        projects.set_field(self.key, "auto_merge", "medium")
        stored(tier="medium")
        self.assertTrue(self.gate()["allowed"])

    def test_medium_allowed_only_by_an_active_relaxation(self):
        stored(tier="medium")
        lid = lessons.add_lesson(f"{rc.RELAX_PREFIX} (medium): merge medium", why="evidence", scope="user",
                                 roles=("lead-eng",), source="inferred", loosens="skip-review")
        self.assertFalse(self.gate()["allowed"], "a proposed relaxation is not authority")
        lessons.accept(lid)
        self.assertTrue(self.gate()["allowed"])

    def test_a_lesson_a_role_could_add_is_not_a_relaxation(self):
        stored(tier="medium")
        lessons.add_lesson(f"{rc.RELAX_PREFIX} (medium): merge medium", why="x", scope="user",
                           roles=("lead-eng",), source="stated")  # active, but loosens nothing
        self.assertFalse(rg.medium_relaxed())
        self.assertFalse(self.gate()["allowed"])

    def test_reverted_agent_merge_at_medium_trips(self):
        stored(repo="o/r", number=7, tier="medium", merge={"tier_at_merge": "medium", "by_agent": True},
               escapes=[{"type": "revert", "sha": "c" * 40, "detected_at": "2000-01-01T00:00:00Z"}])
        self.assertTrue(rg.tripwires("o/r", None))

    def test_high_and_critical_always_wait(self):
        projects.set_field(self.key, "auto_merge", "medium")
        for tier in ("high", "critical"):
            with self.subTest(tier=tier):
                stored(tier=tier)
                self.assertFalse(self.gate()["allowed"])

    def test_off_blocks_everything(self):
        projects.set_field(self.key, "auto_merge", "off")
        stored(tier="low")
        r = self.gate()
        self.assertFalse(r["allowed"])
        self.assertTrue(any("auto-merge is off" in x for x in r["reasons"]))

    def test_classification_must_be_for_the_current_head(self):
        stored(tier="low", head=OTHER)
        self.assertFalse(self.gate()["allowed"])
        stored(tier="low", stale={"head_sha": SHA})
        self.assertFalse(self.gate()["allowed"])

    def test_unclassified_pr_waits(self):
        r = self.gate()
        self.assertTrue(any("no stored classification" in x for x in r["reasons"]))

    def test_each_failed_condition_is_reported(self):
        stored(tier="low")
        cases = {"draft": {"draft": True}, "closed": {"state": "closed"}, "merge state": {"mergeable": "blocked"},
                 "CI is not green": {"ci": "red"}, "unresolved": {"unresolved": 2}}
        for want, gh in cases.items():
            with self.subTest(want=want):
                r = self.gate(**gh)
                self.assertFalse(r["allowed"])
                self.assertTrue(any(want in x for x in r["reasons"]), r["reasons"])

    def test_high_concern_blocks(self):
        f = stored(tier="low")
        doc = json.loads(f.read_text())
        doc["heads"][SHA]["concerns"] = [{"severity": "high", "text": "x"}]
        write_json(f, doc)
        self.assertFalse(self.gate()["allowed"])

    def test_pending_audit_blocks_until_recorded(self):
        stored(tier="low", audit={"sampled": True, "head_sha": SHA})
        r = self.gate()
        self.assertTrue(any("10% audit" in x for x in r["reasons"]))

    def test_tripwire_stops_agent_merges_until_the_user_sets_auto_merge_again(self):
        stored(repo="o/r", number=7, tier="low", merge={"tier_at_merge": "low", "head_sha": SHA},
               escapes=[{"type": "revert", "sha": "c" * 40, "detected_at": "2000-01-01T00:00:00Z"}])
        stored(tier="low")
        r = self.gate()
        self.assertTrue(any("tripwire" in x for x in r["reasons"]), r["reasons"])
        projects.set_field(self.key, "auto_merge", "low")  # set_at is now, after the revert was detected
        self.assertTrue(self.gate()["allowed"])


class TicketTest(GateCase):
    def ticket(self, head=SHA, expires="2026-12-20T00:15:00Z"):
        rg.tickets_dir().mkdir(parents=True, exist_ok=True)
        write_json(rg.ticket_file("o/r", 12), {"repo": "o/r", "number": 12, "head_sha": head,
                                               "issued_at": "2026-12-20T00:00:00Z", "expires_at": expires})

    def test_matching_fresh_ticket(self):
        self.ticket()
        self.assertIsNone(rg.check_ticket("o/r", 12, SHA, now="2026-12-20T00:05:00Z"))

    def test_missing_other_head_expired_or_bad_sha(self):
        self.assertIn("no merge ticket", rg.check_ticket("o/r", 12, SHA, now="2026-12-20T00:05:00Z"))
        self.ticket(head=OTHER)
        self.assertIn("another head", rg.check_ticket("o/r", 12, SHA, now="2026-12-20T00:05:00Z"))
        self.ticket()
        self.assertIn("expired", rg.check_ticket("o/r", 12, SHA, now="2026-12-20T00:16:00Z"))
        self.assertIn("40-character", rg.check_ticket("o/r", 12, "abc"))


class SyncAttributionTest(GateCase):
    def test_merge_at_the_ticketed_head_counts_as_an_agent_merge(self):
        doc = {"agent_merge": {"head_sha": SHA}, "latest": SHA, "heads": {SHA: {"risk": {"tier": "low"}}},
               "history": [{"head_sha": SHA, "tier": "low"}]}
        rc._apply_pr(doc, {"merged": True, "merged_at": "x", "head": {"sha": SHA}}, [], "now")
        self.assertTrue(doc["merge"]["by_agent"])
        doc2 = {"latest": SHA, "heads": {SHA: {"risk": {"tier": "low"}}}, "history": []}
        rc._apply_pr(doc2, {"merged": True, "merged_at": "x", "head": {"sha": SHA}}, [], "now")
        self.assertFalse(doc2["merge"]["by_agent"])


class GuardMergeTest(GuardTestCase):
    def ticket(self, head=SHA, minutes=10):
        exp = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=minutes))
        d = self.data / "state" / "merge-tickets"
        d.mkdir(parents=True, exist_ok=True)
        write_json(d / "o--r--12.json", {"repo": "o/r", "number": 12, "head_sha": head,
                                       "expires_at": exp.strftime("%Y-%m-%dT%H:%M:%SZ")})

    def test_lead_merges_with_a_fresh_ticket(self):
        self.ticket()
        for cmd in (MERGE, f"gh pr merge {URL} --match-head-commit={SHA} --squash --delete-branch"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(self.bash("lead-eng", cmd))

    def test_lead_blocked_without_a_valid_ticket(self):
        self.assertBlocked(self.bash("lead-eng", MERGE))
        self.ticket(head=OTHER)
        self.assertBlocked(self.bash("lead-eng", MERGE))
        self.ticket(minutes=-1)
        self.assertBlocked(self.bash("lead-eng", MERGE))

    def test_only_the_plain_form_passes(self):
        self.ticket()
        for cmd in (f"gh pr merge {URL} --merge",
                    f"gh pr merge 12 --match-head-commit {SHA}",
                    f"gh pr merge '{URL}' --match-head-commit {SHA}",
                    f"gh pr merge {URL} --match-head-commit {SHA} --admin",
                    f"gh pr merge {URL} --match-head-commit {SHA} --auto",
                    f"gh pr merge {URL} --match-head-commit {SHA} -R o/r",
                    f"gh pr merge {URL} {URL} --match-head-commit {SHA}",
                    f"git status && {MERGE}",
                    f"{MERGE}; gh pr merge https://github.com/o/r/pull/13 --match-head-commit {SHA}",
                    f"echo $({MERGE})",
                    f"gh pr merge $URL --match-head-commit {SHA}",
                    "gh api -X PUT repos/o/r/pulls/12/merge"):
            with self.subTest(cmd=cmd):
                self.assertBlocked(self.bash("lead-eng", cmd))

    def test_other_roles_and_monitor_never_merge(self):
        self.ticket()
        for role in ("worker-implementer", "worker-reviewer", "lead-ops", "brain"):
            with self.subTest(role=role):
                self.assertBlocked(self.bash(role, MERGE))
        self.assertBlocked(self.call("lead-eng", "Monitor", {"command": MERGE}))

    def test_no_role_writes_tickets(self):
        f = self.data / "state" / "merge-tickets" / "o--r--12.json"
        self.assertBlocked(self.call("lead-eng", "Write", {"file_path": str(f), "content": "{}"}))
        self.assertBlocked(self.bash("lead-eng", f"echo '{{}}' > {f}"))
        self.assertBlocked(self.bash("lead-eng", f"rm -rf {self.data}/state/merge-tickets"))

    def test_no_role_sets_auto_merge(self):
        for cmd in ("agent-factory project set auto_merge=medium",
                    "X=auto_merge; agent-factory project set $X=medium",
                    "agent-factory project set auto_$(echo m)erge=medium",
                    "agent-factory project set `echo auto_merge`=medium",
                    "agent-factory project set auto_m*=medium",
                    "agent-factory project set auto_merg?=medium",
                    "agent-factory project set {auto_merge=medium,}",
                    "agent-factory project set auto\\_merge=medium",
                    "agent-factory project set auto'_'merge=medium"):
            with self.subTest(cmd=cmd):
                self.assertBlocked(self.bash("lead-eng", cmd))

    def test_gate_runs_only_as_a_plain_command(self):
        for cmd in (f"PATH=/tmp/f:$PATH agent-factory review gate {URL}",
                    f"AGENT_FACTORY_DATA=/tmp/x agent-factory review gate {URL}",
                    f"env GH_TOKEN=x agent-factory review gate {URL}",
                    f"agent-factory review gate $(echo {URL})"):
            with self.subTest(cmd=cmd):
                self.assertBlocked(self.bash("lead-eng", cmd))
        for cmd in (f"agent-factory review gate {URL}", f"agent-factory review gate {URL} --json 2>&1",
                    f"gh pr create --title t --body 'adds agent-factory review gate; auto_merge=low'"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(self.bash("lead-eng", cmd))

    def test_no_role_writes_what_the_gate_trusts(self):
        for rel in ("reviews/o-r-12.json", "state/prs.json", "projects/k/project.json"):
            f = self.data / rel
            with self.subTest(f=rel):
                self.assertBlocked(self.call("lead-eng", "Write", {"file_path": str(f), "content": "{}"}))
                self.assertBlocked(self.bash("lead-eng", f"echo x > {f}"))
        self.assertBlocked(self.bash("lead-eng", "S=set; agent-factory project $S auto_merge=medium"))
        self.assertBlocked(self.bash("lead-eng", "agent-factory project init --name x"))
        self.assertAllowed(self.bash("lead-eng", "agent-factory project show --json"))

    def test_mentioning_the_ticket_folder_is_fine(self):
        for cmd in ("grep -rn merge-tickets plugins/agent-factory", "git commit -m 'fix: merge-tickets name'"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(self.bash("worker-implementer", cmd))

    def test_no_role_moves_the_data_folder(self):
        self.assertBlocked(self.bash("lead-eng", "echo /tmp/x > ~/.config/agent-factory/data_dir"))
        for f in (os.path.expanduser("~/.config/agent-factory/data_dir"),
                  str(self.tmp / "config" / "agent-factory" / "data_dir")):
            with self.subTest(f=f):
                self.assertBlocked(self.call("worker-implementer", "Write", {"file_path": f, "content": "/x"}))

    def test_no_role_writes_tickets_by_script(self):
        for cmd in ("python3 -c \"open('/d/state/merge-tickets/x.json','w')\"",
                    "dd if=/dev/null of=/d/state/merge-tickets/x.json"):
            with self.subTest(cmd=cmd):
                self.assertBlocked(self.bash("lead-eng", cmd))

    def test_main_session_untouched(self):
        self.assertAllowed(self.bash(None, MERGE))
