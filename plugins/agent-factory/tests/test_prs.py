import json
from unittest import mock

from helpers import FactoryTestCase

from agent_factory import factory_work, prs, queue_items


def pr_json(state="closed", merged=True, title="Add thing", body="", sha="a" * 40):
    return {"state": state, "merged": merged, "title": title, "body": body, "merge_commit_sha": "m" * 40,
            "merged_at": "2026-11-20T10:00:00Z", "head": {"sha": sha, "ref": "feat/x"}, "base": {"ref": "main"},
            "user": {"login": "me"}}


class PrSyncTest(FactoryTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.make_repo()

    def track_raw(self, key, number, repo="o/r"):
        from agent_factory import paths
        paths.ensure_layout()
        s = prs._load()
        s["tracked"][f"{repo}#{number}"] = {"url": f"https://github.com/{repo}/pull/{number}", "project": key,
                                            "since": "2026-11-01T00:00:00Z", "tracked": "2026-11-01T00:00:00Z"}
        prs.write_json(prs.store_path(), s)

    def sync(self, responses, project=None):
        """responses: {pulls number: pr json}; every other gh call returns empty data."""
        def fake_json(args):
            path = args[0]
            if path.endswith("/commits") or "check-runs" in path:
                return {"check_runs": []} if "check-runs" in path else []
            n = path.rsplit("/", 1)[1]
            return responses[n]

        with mock.patch.object(prs, "_json", side_effect=fake_json), \
                mock.patch.object(prs, "_gh", return_value=""), \
                mock.patch.object(prs, "_json_lines", return_value=[]):
            return prs.sync(project=project)

    def outcomes(self, key):
        return [e for e in self.events(key) if e["kind"] == "pr_outcome"]

    def test_off_level_merged_pr_records_minimal_outcome_and_untracks(self):
        key = self.register(self.root)
        self.track_raw(key, 26)
        lines, failed = self.sync({"26": pr_json(title="Fix login", body="secret body")})
        self.assertFalse(failed)
        out = self.outcomes(key)
        self.assertEqual(len(out), 1)
        e = out[0]
        self.assertEqual(e["text"], "PR #26 Fix login (o/r): merged")
        self.assertEqual(e["meta"]["decision"], "merged")
        self.assertTrue(e["meta"]["minimal"])
        self.assertEqual(e["meta"]["trust"], "user")
        self.assertEqual(e["meta"]["title"], "Fix login")
        self.assertNotIn("comments", e["meta"])
        self.assertNotIn("secret body", json.dumps(e))
        self.assertEqual(prs.tracked(), {})
        self.assertEqual(factory_work.merges(key), [])
        self.assertEqual(self.sync({})[0], ["No pull requests tracked."])

    def test_off_level_closed_pr_is_abandoned(self):
        key = self.register(self.root)
        self.track_raw(key, 27)
        self.sync({"27": pr_json(merged=False)})
        self.assertEqual(self.outcomes(key)[0]["meta"]["decision"], "abandoned")
        self.assertEqual(prs.tracked(), {})

    def test_local_level_behaves_like_off(self):
        key = self.register(self.root, vcs_level="local")
        self.track_raw(key, 28)
        self.sync({"28": pr_json()})
        self.assertTrue(self.outcomes(key)[0]["meta"]["minimal"])

    def test_off_level_open_pr_stays_tracked_without_event(self):
        key = self.register(self.root)
        self.track_raw(key, 29)
        self.track_raw(key, 30)
        lines, failed = self.sync({"29": pr_json(state="open", merged=False),
                                   "30": pr_json(state="open", merged=False)})
        self.assertFalse(failed)
        self.assertEqual(self.outcomes(key), [])
        self.assertEqual(len(prs.tracked()), 2)
        self.assertEqual(len(lines), 1)

    def test_factory_prs_level_merged_pr_keeps_full_behavior(self):
        key = self.register(self.root, vcs_level="factory-prs")
        self.track_raw(key, 31)
        self.sync({"31": pr_json(title="Full")})
        out = self.outcomes(key)
        self.assertEqual(len(out), 1)
        self.assertNotIn("minimal", out[0]["meta"])
        self.assertIn("comments", out[0]["meta"])
        self.assertEqual(len(factory_work.merges(key)), 1)
        self.assertEqual(prs.tracked(), {})

    def test_resolves_queue_marks_items_done_at_off_level(self):
        key = self.register(self.root)
        a = queue_items.add_item(key, "Debt: a", kind="note")
        b = queue_items.add_item(key, "Debt: b", kind="note")
        c = queue_items.add_item(key, "Keep me", kind="note")
        self.track_raw(key, 32)
        body = f"## Summary\n- x\n\nResolves-Queue: {a}\nResolves-Queue: {b}, q-20200101-abcdef\n"
        lines, failed = self.sync({"32": pr_json(body=body)})
        self.assertFalse(failed)
        open_ids = [i["id"] for i in queue_items.list_items(key)]
        self.assertEqual(open_ids, [c])
        text = "\n".join(lines)
        self.assertIn(a, text)
        self.assertIn("q-20200101-abcdef", text)  # unknown id reported, not fatal

    def test_resolves_queue_ignored_when_pr_not_merged(self):
        key = self.register(self.root)
        a = queue_items.add_item(key, "Debt: a", kind="note")
        self.track_raw(key, 33)
        self.sync({"33": pr_json(merged=False, body=f"Resolves-Queue: {a}")})
        self.assertEqual([i["id"] for i in queue_items.list_items(key)], [a])

    def test_resolves_queue_at_factory_prs_level(self):
        key = self.register(self.root, vcs_level="factory-prs")
        a = queue_items.add_item(key, "Debt: a", kind="note")
        self.track_raw(key, 34)
        self.sync({"34": pr_json(body=f"Resolves-Queue: {a}")})
        self.assertEqual(queue_items.list_items(key), [])

    def test_resolved_queue_ids_parsing(self):
        self.assertEqual(prs.resolved_queue_ids("x\nResolves-Queue: q-20261122-abc123, q-20261122-abc123\n"
                                                "- Resolves-Queue: q-20261123-0f0f0f"),
                         ["q-20261122-abc123", "q-20261123-0f0f0f"])
        self.assertEqual(prs.resolved_queue_ids(None), [])


class ReviewStaleSyncTest(FactoryTestCase):
    """Phase 2: prs sync marks a stored review packet stale when the PR's head moved past it."""

    CLASSIFIED = "c" * 40
    NEWER = "d" * 40

    def setUp(self):
        super().setUp()
        self.root = self.make_repo()

    def classify(self, number, sha=CLASSIFIED, tier="medium", repo="o/r"):
        from agent_factory import review
        review.store({"pr": {"repo": repo, "number": number, "url": f"https://github.com/{repo}/pull/{number}",
                             "head_sha": sha},
                      "risk": {"tier": tier}, "recorded_at": "2026-12-03T00:00:00Z"})

    def doc(self, number, repo="o/r"):
        from agent_factory import review
        return json.loads(review.store_file(repo, number).read_text())

    run_sync = PrSyncTest.sync
    track_raw = PrSyncTest.track_raw

    def test_new_head_marks_stale_and_keeps_the_record(self):
        key = self.register(self.root)
        self.track_raw(key, 40)
        self.classify(40, tier="high")
        lines, failed = self.run_sync({"40": pr_json(state="open", merged=False, sha=self.NEWER)})
        self.assertFalse(failed)
        doc = self.doc(40)
        self.assertEqual(doc["stale"]["head_sha"], self.NEWER)
        self.assertEqual(doc["stale"]["classified"], self.CLASSIFIED)
        self.assertEqual(doc["stale"]["tier"], "high")
        self.assertEqual(doc["latest"], self.CLASSIFIED)
        self.assertEqual(list(doc["heads"]), [self.CLASSIFIED])
        self.assertEqual(len(doc["history"]), 1)
        self.assertTrue(any("marked stale" in line and "was high" in line for line in lines), lines)

    def test_marking_is_idempotent_for_the_same_head(self):
        key = self.register(self.root)
        self.track_raw(key, 41)
        self.classify(41)
        self.run_sync({"41": pr_json(state="open", merged=False, sha=self.NEWER)})
        first = self.doc(41)["stale"]["detected_at"]
        lines, _ = self.run_sync({"41": pr_json(state="open", merged=False, sha=self.NEWER)})
        self.assertEqual(self.doc(41)["stale"]["detected_at"], first)
        self.assertFalse(any("stale" in line for line in lines), lines)

    def test_a_later_head_updates_the_mark(self):
        key = self.register(self.root)
        self.track_raw(key, 42)
        self.classify(42)
        self.run_sync({"42": pr_json(state="open", merged=False, sha=self.NEWER)})
        self.run_sync({"42": pr_json(state="open", merged=False, sha="e" * 40)})
        self.assertEqual(self.doc(42)["stale"]["head_sha"], "e" * 40)
        self.assertEqual(self.doc(42)["stale"]["classified"], self.CLASSIFIED)

    def test_head_back_at_the_classified_sha_clears_the_mark(self):
        key = self.register(self.root)
        self.track_raw(key, 43)
        self.classify(43)
        self.run_sync({"43": pr_json(state="open", merged=False, sha=self.NEWER)})
        lines, _ = self.run_sync({"43": pr_json(state="open", merged=False, sha=self.CLASSIFIED)})
        self.assertNotIn("stale", self.doc(43))
        self.assertTrue(any("stale mark cleared" in line for line in lines), lines)

    def test_current_head_and_unclassified_prs_are_untouched(self):
        from agent_factory import review
        key = self.register(self.root)
        self.track_raw(key, 44)
        self.track_raw(key, 45)
        self.classify(44)
        lines, failed = self.run_sync({"44": pr_json(state="open", merged=False, sha=self.CLASSIFIED),
                                       "45": pr_json(state="open", merged=False, sha=self.NEWER)})
        self.assertFalse(failed)
        self.assertNotIn("stale", self.doc(44))
        self.assertFalse(review.store_file("o/r", 45).exists())
        self.assertFalse(any("stale" in line for line in lines), lines)

    def test_merged_or_closed_prs_are_not_marked(self):
        key = self.register(self.root)
        self.track_raw(key, 46)
        self.track_raw(key, 47)
        self.classify(46)
        self.classify(47)
        self.run_sync({"46": pr_json(sha=self.NEWER), "47": pr_json(merged=False, sha=self.NEWER)})
        self.assertNotIn("stale", self.doc(46))
        self.assertNotIn("stale", self.doc(47))

    def test_factory_prs_level_marks_too(self):
        key = self.register(self.root, vcs_level="factory-prs")
        self.track_raw(key, 48)
        self.classify(48)
        self.run_sync({"48": pr_json(state="open", merged=False, sha=self.NEWER)})
        self.assertEqual(self.doc(48)["stale"]["head_sha"], self.NEWER)

    def test_record_without_a_valid_tier_is_not_marked(self):
        from agent_factory import review
        self.classify(51, tier="bogus")
        self.assertIsNone(review.mark_stale("o/r", 51, self.NEWER))
        self.assertNotIn("stale", self.doc(51))
        self.assertEqual(review.stored_state("o/r", 51, self.NEWER)[0], "unclassified")

    def test_record_clears_the_mark(self):
        from agent_factory import review
        self.classify(49)
        review.mark_stale("o/r", 49, self.NEWER)
        self.assertIn("stale", self.doc(49))
        self.classify(49, sha=self.NEWER, tier="low")
        doc = self.doc(49)
        self.assertNotIn("stale", doc)
        self.assertEqual(doc["latest"], self.NEWER)
        self.assertEqual([h["head_sha"] for h in doc["history"]], [self.CLASSIFIED, self.NEWER])

    def test_queue_still_derives_stale_from_the_head(self):
        from agent_factory import review
        self.classify(50, tier="low")
        self.assertEqual(review.stored_state("o/r", 50, self.NEWER), ("stale", "low", self.CLASSIFIED))
