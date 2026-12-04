"""Phase 1d: `review backtest` against a fake gh (no real GitHub calls)."""
import json

from helpers import FactoryTestCase

from agent_factory import review_backtest as rb
from agent_factory.util import AFError, read_json


def diff(path, *added):
    body = "\n".join("+" + a for a in added)
    return (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
            f"@@ -0,0 +1,{len(added)} @@\n{body}\n")


def listed(number, closed, merged=True, base_sha="b" * 40):
    return {"number": number, "title": f"PR {number}", "html_url": f"https://github.com/o/r/pull/{number}",
            "user": {"login": "me"}, "closed_at": closed, "merged_at": closed if merged else None,
            "base": {"ref": "main", "sha": base_sha}, "head": {"sha": str(number) * 40}}


class BacktestGH:
    def __init__(self, prs, diffs, policy=None, fail_diff=()):
        self.prs, self.diffs, self.policy, self.fail_diff, self.calls = prs, diffs, policy, set(fail_diff), []

    def __call__(self, args, paginate=False):
        self.calls.append(list(args))
        path = args[-1]
        if path.startswith("repos/o/r/pulls?state=closed"):
            return json.dumps(self.prs)
        if path.startswith("repos/o/r/contents/"):
            if self.policy is None:
                raise AFError("gh api failed: HTTP 404 Not Found")
            return self.policy
        if path.startswith("repos/o/r/pulls/"):
            n = int(path.rsplit("/", 1)[1])
            if n in self.fail_diff:
                raise AFError("gh api failed: HTTP 406 diff too large")
            return self.diffs[n]
        raise AssertionError(f"unexpected gh call: {args}")


REPOS = [{"repo": "o/r", "project": "r"}]


class ReviewBacktestTest(FactoryTestCase):
    def test_takes_most_recently_closed_and_caches(self):
        prs = [listed(1, "2026-11-01T00:00:00Z"), listed(2, "2026-11-20T00:00:00Z"),
               listed(3, "2026-11-10T00:00:00Z", merged=False), {**listed(4, None)}]
        gh = BacktestGH(prs, {1: diff("a.md", "x"), 2: diff("src/auth/x.ts", "y"), 3: diff("b.md", "z")})
        out = rb.fetch(gh, REPOS, limit=2)
        self.assertEqual(out["o/r"]["listed"], [2, 3])
        entry = read_json(rb.cache_file("o/r", 3), None)
        self.assertFalse(entry["merged"])
        self.assertIn("?ref=" + "b" * 40, gh.calls[-1][-1])  # policy read at the base commit, not the branch
        n = len(gh.calls)
        rb.fetch(gh, REPOS, limit=2)
        self.assertEqual(len(gh.calls), n + 1)  # only the listing; cached PRs are not fetched again
        self.assertFalse([c for c in gh.calls if "-X" in c or "-f" in c])

    def test_errors_are_rows_and_retried(self):
        gh = BacktestGH([listed(1, "2026-11-01T00:00:00Z")], {1: diff("a.md", "x")}, fail_diff={1})
        rb.fetch(gh, REPOS)
        rows = rb.run(read_json(rb.backtest_dir() / "set.json", None))
        self.assertEqual(len(rows), 1)
        self.assertIn("diff too large", rows[0]["error"])
        self.assertEqual(rb.summary(rows)["per_repo"]["o/r"]["errors"], 1)
        gh.fail_diff = set()
        rb.fetch(gh, REPOS)
        rows = rb.run(read_json(rb.backtest_dir() / "set.json", None))
        self.assertEqual(rows[0]["floor"], "low")

    def test_offline_refloors_from_cache_with_every_hit(self):
        files = "".join(diff(f"src/auth/f{i}.ts", "x") for i in range(7))
        gh = BacktestGH([listed(1, "2026-11-01T00:00:00Z")], {1: files})
        rb.fetch(gh, REPOS)
        b = rb.backtest(offline=True)
        row = b["rows"][0]
        self.assertEqual(row["floor"], "high")
        self.assertEqual(len([e for e in row["evidence"] if e["category"] == "auth"]), 7)  # uncapped
        self.assertIn("auth:path:**/auth/**", row["hits"])
        self.assertNotIn("x", json.dumps(row["evidence"]).replace("auth", ""))  # no matched text

    def test_offline_without_cache_fails(self):
        with self.assertRaises(AFError):
            rb.backtest(offline=True)

    def test_repo_policy_from_cache_applies(self):
        policy = json.dumps({"categories": {"custom": {"floor": "high", "paths": ["**/money/**"]}}})
        gh = BacktestGH([listed(1, "2026-11-01T00:00:00Z")], {1: diff("money/a.ts", "x")}, policy=policy)
        rb.fetch(gh, REPOS)
        row = rb.run(read_json(rb.backtest_dir() / "set.json", None))[0]
        self.assertEqual(row["categories"], ["custom"])

    def test_compare_recall_and_false_positives(self):
        rows = [
            {"key": "o/r#1", "repo": "o/r", "floor": "high", "hits": ["auth:pattern#0"]},
            {"key": "o/r#2", "repo": "o/r", "floor": "low", "hits": []},
            {"key": "o/r#3", "repo": "o/r", "floor": "high", "hits": ["auth:pattern#0", "secrets:pattern#0"]},
            {"key": "o/r#4", "repo": "o/r", "floor": "low", "hits": []},
            {"key": "o/r#5", "repo": "o/r", "error": "boom"},
        ]
        labels = {"o/r#1": {"tier": "critical", "category": "auth"},
                  "o/r#2": {"tier": "high", "category": "payments"},   # a miss
                  "o/r#3": {"tier": "low", "category": None},          # a false positive
                  "o/r#4": {"tier": "high", "category": None},         # broad impact: not a recall miss
                  "o/r#5": {"tier": "high", "category": "auth"}}       # error rows are not labeled
        c = rb.compare(rows, labels, {"auth", "payments", "secrets"})
        self.assertEqual((c["labeled"], c["protected"]), (4, 2))
        self.assertEqual(c["recall"], 0.5)
        self.assertEqual([m["key"] for m in c["misses"]], ["o/r#2"])
        self.assertEqual(c["fp_by_hit"], {"auth:pattern#0": 1, "secrets:pattern#0": 1})
        self.assertEqual(c["fp_rate"], 0.5)
        self.assertEqual(c["on_floor_high"]["user_critical"], 1)
