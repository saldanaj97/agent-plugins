"""Phase 1c: `review queue` against a fake gh (no real GitHub calls)."""
import json
import os
import subprocess

from helpers import BIN, FactoryTestCase

from agent_factory import projects, review
from agent_factory.util import AFError, parse_iso

NOW = parse_iso("2026-12-03T12:00:00Z")


def pr(number, created, sha=None, title=None, draft=False, author="me"):
    return {"number": number, "title": title or f"PR {number}", "url": f"https://github.com/{{repo}}/pull/{number}",
            "head_sha": sha or (str(number) * 40)[:40], "created_at": created, "author": author, "draft": draft}


class QueueGH:
    """Answers `repos/<repo>/pulls?state=open...` with jq-style output, one JSON object per line."""

    def __init__(self, open_prs, fail=()):
        self.open_prs, self.fail, self.calls = open_prs, set(fail), []

    def writes(self):
        return [c for c in self.calls if "-X" in c or "-f" in c]

    def __call__(self, args, paginate=False):
        self.calls.append(list(args))
        path = args[0]
        for repo, items in self.open_prs.items():
            if path.startswith(f"repos/{repo}/pulls?"):
                if repo in self.fail:
                    raise AFError("gh api failed: HTTP 502")
                return "\n".join(json.dumps({**p, "url": p["url"].replace("{repo}", repo)}) for p in items)
        for repo in self.fail:
            if path.startswith(f"repos/{repo}/pulls?"):
                raise AFError("gh api failed: HTTP 502")
        raise AssertionError(f"unexpected gh call: {args}")


class ReviewQueueTest(FactoryTestCase):
    def register(self, name, remote):
        root = self.make_repo(name, remote=remote)
        return projects.init_project(root, name=name)

    def classify(self, repo, number, sha, tier):
        review.store({"pr": {"repo": repo, "number": number, "head_sha": sha}, "risk": {"tier": tier},
                      "recorded_at": "2026-12-02T00:00:00Z"})

    def test_github_repo_parses_remotes(self):
        for url in ("https://github.com/Own/Repo.git", "git@github.com:Own/Repo.git", "ssh://git@github.com/Own/Repo",
                    "https://github.com/Own/Repo/"):
            self.assertEqual(review.github_repo(url), "Own/Repo", url)
        for url in (None, "", "https://gitlab.com/o/r.git", "/tmp/local/repo", "git@example.com:o/r.git"):
            self.assertIsNone(review.github_repo(url), url)

    def test_ordering_states_and_tiers(self):
        self.register("alpha", "https://github.com/o/alpha.git")
        self.register("beta", "git@github.com:o/beta.git")
        a1 = pr(1, "2026-12-01T00:00:00Z")           # classified medium
        a2 = pr(2, "2026-11-30T00:00:00Z")           # stale, was low -> shown high
        a3 = pr(3, "2026-12-02T00:00:00Z")           # unclassified -> high
        a4 = pr(4, "2026-11-29T00:00:00Z")           # classified critical
        b1 = pr(5, "2026-11-28T00:00:00Z")           # unclassified -> high, older than alpha's
        b2 = pr(6, "2026-12-03T06:00:00Z")           # classified low
        self.classify("o/alpha", 1, a1["head_sha"], "medium")
        self.classify("o/alpha", 2, "f" * 40, "low")
        self.classify("o/alpha", 4, a4["head_sha"], "critical")
        self.classify("o/beta", 6, b2["head_sha"], "low")
        gh = QueueGH({"o/alpha": [a1, a2, a3, a4], "o/beta": [b1, b2]})
        q = review.queue(gh=gh, now=NOW)
        got = [(i["repo"], i["number"], i["state"], i["tier"]) for i in q["items"]]
        self.assertEqual(got, [
            ("o/alpha", 4, "classified", "critical"),
            ("o/alpha", 2, "stale", "high"),
            ("o/alpha", 3, "unclassified", "high"),
            ("o/beta", 5, "unclassified", "high"),
            ("o/alpha", 1, "classified", "medium"),
            ("o/beta", 6, "classified", "low"),
        ])
        stale = q["items"][1]
        self.assertEqual(stale["stored_tier"], "low")
        self.assertEqual(stale["recorded_head"], "f" * 40)
        self.assertEqual(q["next"], ["https://github.com/o/alpha/pull/2", "https://github.com/o/alpha/pull/3",
                                     "https://github.com/o/beta/pull/5"])
        self.assertEqual(q["items"][-1]["waited"], "6h")
        self.assertEqual(q["items"][0]["waited"], "4d")
        self.assertEqual(gh.writes(), [])
        # Deterministic: same input, same output.
        self.assertEqual(review.queue(gh=QueueGH({"o/alpha": [a4, a3, a2, a1], "o/beta": [b2, b1]}), now=NOW), q)

    def test_stale_critical_stays_critical(self):
        self.register("alpha", "https://github.com/o/alpha.git")
        a = pr(1, "2026-12-01T00:00:00Z")
        self.classify("o/alpha", 1, "e" * 40, "critical")
        q = review.queue(gh=QueueGH({"o/alpha": [a]}), now=NOW)
        self.assertEqual((q["items"][0]["state"], q["items"][0]["tier"]), ("stale", "critical"))

    def test_same_time_ties_break_on_repo_then_number(self):
        self.register("alpha", "https://github.com/o/alpha.git")
        t = "2026-12-01T00:00:00Z"
        q = review.queue(gh=QueueGH({"o/alpha": [pr(9, t), pr(3, t)]}), now=NOW)
        self.assertEqual([i["number"] for i in q["items"]], [3, 9])

    def test_drafts_are_listed_but_not_sent_to_the_judge(self):
        self.register("alpha", "https://github.com/o/alpha.git")
        q = review.queue(gh=QueueGH({"o/alpha": [pr(1, "2026-12-01T00:00:00Z", draft=True)]}), now=NOW)
        self.assertEqual(len(q["items"]), 1)
        self.assertTrue(q["items"][0]["draft"])
        self.assertEqual(q["next"], [])

    def test_empty_queue(self):
        self.register("alpha", "https://github.com/o/alpha.git")
        q = review.queue(gh=QueueGH({"o/alpha": []}), now=NOW)
        self.assertEqual((q["items"], q["next"], q["errors"]), ([], [], []))
        self.assertEqual(q["repos"], ["o/alpha"])
        self.assertIn("No open pull requests in 1 registered repository", review.format_queue(q))

    def test_no_projects(self):
        q = review.queue(gh=QueueGH({}), now=NOW)
        self.assertEqual((q["repos"], q["items"]), ([], []))
        self.assertIn("No registered project has a GitHub remote", review.format_queue(q))

    def test_non_github_and_shared_remotes(self):
        self.register("alpha", "https://github.com/o/alpha.git")
        self.register("alpha-copy", "git@github.com:o/alpha.git")
        self.register("lab", "https://gitlab.com/o/lab.git")
        self.register("plain", None)
        gh = QueueGH({"o/alpha": [pr(1, "2026-12-01T00:00:00Z")]})
        q = review.queue(gh=gh, now=NOW)
        self.assertEqual(q["repos"], ["o/alpha"])
        self.assertEqual(len(gh.calls), 1)  # one listing per repo, even when two projects share it
        self.assertEqual(len(q["items"]), 1)
        self.assertEqual(sorted(s["project"] for s in q["skipped"]), ["lab", "plain"])

    def test_failing_repo_is_reported_not_fatal(self):
        self.register("alpha", "https://github.com/o/alpha.git")
        self.register("beta", "https://github.com/o/beta.git")
        gh = QueueGH({"o/beta": [pr(1, "2026-12-01T00:00:00Z")]}, fail={"o/alpha"})
        q = review.queue(gh=gh, now=NOW)
        self.assertEqual([i["repo"] for i in q["items"]], ["o/beta"])
        self.assertEqual([e["repo"] for e in q["errors"]], ["o/alpha"])
        text = review.format_queue(q)
        self.assertIn("could not list o/alpha", text)
        self.assertIn("partial: 1 of 2 repositories could not be listed", text)

    def test_every_repo_failing_is_not_an_empty_queue(self):
        self.register("alpha", "https://github.com/o/alpha.git")
        text = review.format_queue(review.queue(gh=QueueGH({}, fail={"o/alpha"}), now=NOW))
        self.assertNotIn("No open pull requests", text)
        self.assertIn("Could not list 1 of 1 registered repositories", text)
        self.assertIn("error: could not list o/alpha", text)

    def test_text_output(self):
        self.register("alpha", "https://github.com/o/alpha.git")
        a1, a2 = pr(1, "2026-12-01T00:00:00Z", title="Add login"), pr(2, "2026-12-02T00:00:00Z")
        self.classify("o/alpha", 2, a2["head_sha"], "low")
        text = review.format_queue(review.queue(gh=QueueGH({"o/alpha": [a1, a2]}), now=NOW))
        self.assertIn("high (1)", text)
        self.assertIn("low (1)", text)
        self.assertLess(text.index("high (1)"), text.index("low (1)"))
        self.assertIn("alpha: Add login (unclassified, waited 2d) https://github.com/o/alpha/pull/1", text)
        self.assertIn("worker-risk next: https://github.com/o/alpha/pull/1", text)

    def test_cli_needs_no_network_for_an_empty_registry(self):
        r = subprocess.run([str(BIN), "review", "queue", "--json"], capture_output=True, text=True, env=self.env())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["items"], [])


if __name__ == "__main__":
    import unittest
    unittest.main()
