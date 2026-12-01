"""Lesson trust rules (lib/agent_factory/lessons.py)."""
import unittest

from helpers import FactoryTestCase


class LessonsTestCase(FactoryTestCase):
    def setUp(self):
        super().setUp()
        from agent_factory import lessons
        from agent_factory.util import AFError
        self.L = lessons
        self.AFError = AFError

    def add(self, rule="use tabs", **kw):
        return self.L.add_lesson(rule, **kw)

    def get(self, lid):
        return self.L.get_lesson(lid)

    def project(self):
        return self.register(self.make_repo())


class AddDefaultsTest(LessonsTestCase):
    def test_stated_is_active(self):
        self.assertEqual(self.get(self.add(source="stated"))["status"], "active")

    def test_inferred_is_trial(self):
        self.assertEqual(self.get(self.add(source="inferred"))["status"], "trial")

    def test_safety_is_proposed(self):
        l = self.get(self.add(safety=True))
        self.assertEqual(l["status"], "proposed")
        self.assertTrue(l["safety"])

    def test_safety_inferred_is_proposed(self):
        self.assertEqual(self.get(self.add(source="inferred", safety=True))["status"], "proposed")

    def test_imported_is_active(self):
        self.assertEqual(self.get(self.add(source="imported"))["status"], "active")

    def test_safety_cannot_start_active(self):
        with self.assertRaises(self.AFError):
            self.add(safety=True, status="active")

    def test_inferred_cannot_start_active(self):
        with self.assertRaises(self.AFError):
            self.add(source="inferred", status="active")

    def test_inferred_may_start_proposed_or_retired(self):
        self.assertEqual(self.get(self.add(source="inferred", status="proposed"))["status"], "proposed")

    def test_validation(self):
        for kw in ({"rule": "  "}, {"scope": "team"}, {"source": "guess"}, {"status": "bogus"}):
            with self.subTest(kw=kw):
                with self.assertRaises(self.AFError):
                    self.add(**({"rule": "x"} | kw))

    def test_project_scope_needs_registered_project(self):
        with self.assertRaises(self.AFError):
            self.add(scope="project")
        with self.assertRaises(self.AFError):
            self.add(scope="project", project="nope")

    def test_project_scope_stores_under_project(self):
        key = self.project()
        l = self.get(self.add(scope="project", project=key))
        self.assertEqual((l["scope"], l["project"]), ("project", key))
        self.assertIn(str(self.data / "projects" / key / "lessons"), l["path"])

    def test_user_scope_drops_project(self):
        key = self.project()
        l = self.get(self.add(scope="user", project=key))
        self.assertIsNone(l["project"])

    def test_roles_normalized(self):
        l = self.get(self.add(roles="agent-factory:lead-eng, implementer, lead-eng"))
        self.assertEqual(l["roles"], ["lead-eng", "worker-implementer"])
        self.assertEqual(self.get(self.add(roles=("lead-eng", "all")))["roles"], ["all"])

    def test_every_agent_file_is_a_known_role(self):
        # A new agent missing from ROLES can't be given lessons: `lesson add` refuses its name.
        from pathlib import Path
        agents = Path(__file__).resolve().parent.parent / "agents"
        names = sorted(p.stem for p in agents.glob("*.md"))
        self.assertIn("lead-research", names)
        self.assertEqual(self.L.unknown_roles(names), [])

    def test_rule_collapsed_to_one_line_and_why_kept(self):
        l = self.get(self.add("a\n  b   c", why="because"))
        self.assertEqual(l["rule"], "a b c")
        self.assertEqual(l["why"], "because")

    def test_evidence_stored(self):
        self.assertEqual(self.get(self.add(evidence=["a", " ", "b"]))["evidence"], ["a", "b"])


class ConfirmTest(LessonsTestCase):
    def test_trial_promotes_at_three_confirmations_with_no_contradictions(self):
        lid = self.add(source="inferred")
        self.L.confirm(lid)
        self.L.confirm(lid)
        self.assertEqual(self.get(lid)["status"], "trial")
        _, msg = self.L.confirm(lid)
        l = self.get(lid)
        self.assertEqual((l["status"], l["confirmations"]), ("active", 3))
        self.assertIn("promoted to active", msg)

    def test_contradicted_trial_lesson_is_retired_and_not_promoted_by_confirmations(self):
        lid = self.add(source="inferred")
        self.L.contradict(lid)
        for _ in range(4):
            self.L.confirm(lid)
        self.assertEqual(self.get(lid)["status"], "retired")

    def test_trial_with_prior_contradiction_does_not_promote(self):
        # Reached by the user moving a contradicted lesson back to trial.
        lid = self.add(source="inferred")
        self.L.contradict(lid)
        self.L.set_lesson(lid, status="trial", by_user=True)
        for _ in range(3):
            self.L.confirm(lid)
        l = self.get(lid)
        self.assertEqual(l["status"], "trial")
        self.assertEqual(l["contradictions"], 1)

    def test_safety_never_promotes(self):
        lid = self.add(safety=True, source="inferred")
        self.L.set_lesson(lid, status="trial", by_user=True)
        for _ in range(5):
            self.L.confirm(lid)
        l = self.get(lid)
        self.assertEqual(l["status"], "trial")
        self.assertEqual(l["confirmations"], 5)

    def test_proposed_safety_stays_proposed(self):
        lid = self.add(safety=True)
        for _ in range(5):
            self.L.confirm(lid)
        self.assertEqual(self.get(lid)["status"], "proposed")

    def test_active_stays_active_and_counts(self):
        lid = self.add()
        self.L.confirm(lid)
        l = self.get(lid)
        self.assertEqual((l["status"], l["confirmations"]), ("active", 1))

    def test_evidence_merged_without_duplicates(self):
        lid = self.add(source="inferred")
        self.L.confirm(lid, evidence="a, b")
        self.L.confirm(lid, evidence=["b", "c"])
        self.assertEqual(self.get(lid)["evidence"], ["a", "b", "c"])


class ContradictTest(LessonsTestCase):
    def test_trial_is_retired(self):
        lid = self.add(source="inferred")
        _, msg = self.L.contradict(lid, evidence="saw it")
        l = self.get(lid)
        self.assertEqual((l["status"], l["contradictions"]), ("retired", 1))
        self.assertIn("retired", msg)
        self.assertEqual(l["evidence"], ["saw it"])

    def test_active_goes_to_proposed(self):
        lid = self.add()
        self.L.contradict(lid)
        self.assertEqual(self.get(lid)["status"], "proposed")

    def test_proposed_and_retired_only_count(self):
        for status in ("proposed", "retired"):
            lid = self.add(source="inferred", status=status)
            self.L.contradict(lid)
            l = self.get(lid)
            self.assertEqual((l["status"], l["contradictions"]), (status, 1))


class SetLessonTest(LessonsTestCase):
    def test_without_by_user_can_retire_non_active(self):
        for kw in ({"source": "inferred"}, {"safety": True}, {"source": "inferred", "status": "proposed"}):
            with self.subTest(kw=kw):
                lid = self.add(**kw)
                self.L.set_lesson(lid, status="retired")
                self.assertEqual(self.get(lid)["status"], "retired")

    def test_without_by_user_cannot_retire_active(self):
        lid = self.add()
        with self.assertRaises(self.AFError):
            self.L.set_lesson(lid, status="retired")
        self.assertEqual(self.get(lid)["status"], "active")

    def test_without_by_user_cannot_activate_or_move(self):
        lid = self.add(source="inferred")
        for status in ("active", "proposed"):
            with self.subTest(status=status):
                with self.assertRaises(self.AFError):
                    self.L.set_lesson(lid, status=status)
        self.assertEqual(self.get(lid)["status"], "trial")

    def test_without_by_user_cannot_activate_safety(self):
        lid = self.add(safety=True)
        with self.assertRaises(self.AFError) as cm:
            self.L.set_lesson(lid, status="active")
        self.assertIn("safety", str(cm.exception))

    def test_same_status_is_noop_allowed(self):
        lid = self.add(source="inferred")
        self.L.set_lesson(lid, status="trial")
        self.assertEqual(self.get(lid)["status"], "trial")

    def test_invalid_status(self):
        with self.assertRaises(self.AFError):
            self.L.set_lesson(self.add(), status="weird", by_user=True)

    def test_by_user_can_do_anything(self):
        lid = self.add(source="inferred")
        for status in ("active", "proposed", "retired", "trial"):
            self.L.set_lesson(lid, status=status, by_user=True)
            self.assertEqual(self.get(lid)["status"], status)

    def test_accept_activates_safety_and_forget_retires_active(self):
        lid = self.add(safety=True)
        self.L.accept(lid)
        self.assertEqual(self.get(lid)["status"], "active")
        self.L.forget(lid)
        self.assertEqual(self.get(lid)["status"], "retired")

    def test_wording_change_allowed_on_plain_trial(self):
        lid = self.add(source="inferred")
        self.L.set_lesson(lid, rule="new  rule", roles="lead-eng", why="w")
        l = self.get(lid)
        self.assertEqual((l["rule"], l["roles"], l["why"]), ("new rule", ["lead-eng"], "w"))

    def test_wording_change_needs_user_unless_plain_trial(self):
        cases = {
            "active": self.add(),
            "proposed": self.add(source="inferred", status="proposed"),
            "retired": self.add(source="inferred", status="retired"),
            "safety": self.add(safety=True, source="inferred", status="proposed"),
        }
        for name, lid in cases.items():
            for kw in ({"rule": "other"}, {"roles": "lead-eng"}):
                with self.subTest(case=name, kw=kw):
                    with self.assertRaises(self.AFError):
                        self.L.set_lesson(lid, **kw)
        for lid in cases.values():
            self.L.set_lesson(lid, rule="by the user", by_user=True)
            self.assertEqual(self.get(lid)["rule"], "by the user")

    def test_safety_trial_wording_needs_user(self):
        lid = self.add(safety=True)
        self.L.set_lesson(lid, status="trial", by_user=True)
        with self.assertRaises(self.AFError):
            self.L.set_lesson(lid, rule="softer")

    def test_empty_rule_rejected(self):
        lid = self.add(source="inferred")
        with self.assertRaises(self.AFError):
            self.L.set_lesson(lid, rule="   ")

    def test_why_alone_is_allowed(self):
        lid = self.add()
        self.L.set_lesson(lid, why="more context")
        self.assertEqual(self.get(lid)["why"], "more context")

    def test_unknown_or_bad_id(self):
        with self.assertRaises(self.AFError):
            self.L.set_lesson("l-nope", status="retired")
        with self.assertRaises(self.AFError):
            self.L.get_lesson("../etc/passwd")


class PromoteTest(LessonsTestCase):
    def test_project_lesson_moves_to_user_scope(self):
        key = self.project()
        lid = self.add("keep it", scope="project", project=key, source="inferred")
        old = self.get(lid)["path"]
        self.L.promote(lid)
        l = self.get(lid)
        self.assertEqual((l["scope"], l["project"], l["status"], l["rule"]), ("user", None, "trial", "keep it"))
        self.assertEqual(l["path"], str(self.data / "user" / "lessons" / (lid + ".md")))
        from pathlib import Path
        self.assertFalse(Path(old).exists())
        self.assertEqual([x["id"] for x in self.L.list_lessons()], [lid])

    def test_user_lesson_cannot_be_promoted(self):
        with self.assertRaises(self.AFError):
            self.L.promote(self.add())


class ListTest(LessonsTestCase):
    def test_filters(self):
        key = self.project()
        a = self.add(roles="lead-eng")
        b = self.add(source="inferred", roles="worker-tester")
        c = self.add(scope="project", project=key)
        ids = lambda **kw: {l["id"] for l in self.L.list_lessons(**kw)}
        self.assertEqual(ids(project=key), {a, b, c})
        self.assertEqual(ids(), {a, b})
        self.assertEqual(ids(scope="project", project=key), {c})
        self.assertEqual(ids(status="trial"), {b})
        self.assertEqual(ids(role="lead-eng"), {a})
        self.assertEqual(ids(role="lead-eng", project=key), {a, c})
        self.assertEqual(ids(role="agent-factory:worker-tester"), {b})
        self.assertEqual(ids(role="tester"), {b})

    def test_unreadable_file_skipped(self):
        lid = self.add()
        (self.data / "user" / "lessons" / "junk.md").write_text("no frontmatter")
        self.assertEqual([l["id"] for l in self.L.list_lessons()], [lid])


class ContextTextTest(LessonsTestCase):
    def test_empty_when_nothing_applies(self):
        self.assertEqual(self.L.context_text("lead-eng"), "")

    def test_role_filtering(self):
        self.add("for all")
        self.add("for eng", roles="lead-eng")
        self.add("for tester", roles="worker-tester")
        text = self.L.context_text("lead-eng")
        self.assertIn("for all", text)
        self.assertIn("for eng", text)
        self.assertNotIn("for tester", text)
        self.assertTrue(text.startswith(self.L.CONTEXT_HEADER))

    def test_role_prefix_and_old_names(self):
        self.add("for tester", roles="worker-tester")
        self.assertIn("for tester", self.L.context_text("agent-factory:worker-tester"))
        self.assertIn("for tester", self.L.context_text("tester"))

    def test_only_active_and_trial_included_and_trial_marked(self):
        self.add("act")
        self.add("tri", source="inferred")
        self.add("prop", safety=True)
        self.add("ret", source="inferred", status="retired")
        text = self.L.context_text("lead-eng")
        self.assertIn("- act", text.splitlines())
        self.assertIn("- tri (on trial)", text.splitlines())
        self.assertNotIn("prop", text)
        self.assertNotIn("ret", text)

    def test_ordering_active_before_trial_project_before_user(self):
        key = self.project()
        self.add("user-trial", source="inferred")
        self.add("user-active")
        self.add("proj-active", scope="project", project=key)
        self.add("proj-trial", scope="project", project=key, source="inferred")
        lines = self.L.context_text("lead-eng", project=key).splitlines()[1:]
        self.assertEqual(lines, ["- proj-active", "- user-active", "- proj-trial (on trial)", "- user-trial (on trial)"])

    def test_project_lessons_only_with_project(self):
        key = self.project()
        self.add("proj rule", scope="project", project=key)
        self.assertNotIn("proj rule", self.L.context_text("lead-eng"))
        self.assertIn("proj rule", self.L.context_text("lead-eng", project=key))
        self.assertNotIn("proj rule", self.L.context_text("lead-eng", project="other-project"))

    def test_context_limit(self):
        for i in range(self.L.CONTEXT_LIMIT + 5):
            self.add(f"rule {i:02d}", created=f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z")
        lines = self.L.context_text("lead-eng").splitlines()
        self.assertEqual(len(lines) - 1, self.L.CONTEXT_LIMIT)
        self.assertIn("- rule 00", lines)
        self.assertNotIn("- rule %02d" % (self.L.CONTEXT_LIMIT + 4), lines)

    def test_active_beats_trial_at_limit(self):
        for i in range(self.L.CONTEXT_LIMIT):
            self.add(f"trial {i}", source="inferred")
        self.add("the active one")
        self.assertIn("- the active one", self.L.context_text("lead-eng").splitlines())

    def test_updates_last_applied_only_for_injected(self):
        used = self.add("used")
        unused = self.add("unused", roles="worker-tester")
        self.assertIsNone(self.get(used)["last_applied"])
        self.L.context_text("lead-eng")
        self.assertTrue(self.get(used)["last_applied"])
        self.assertIsNone(self.get(unused)["last_applied"])

    def test_empty_role_only_includes_all_role_lessons(self):
        self.add("for all")
        self.add("for eng", roles="lead-eng")
        text = self.L.context_text("")
        self.assertIn("for all", text)
        self.assertNotIn("for eng", text)



class VerifierInheritsTest(LessonsTestCase):
    """The verifier does the tester's and reviewer's jobs, so their lessons reach it."""

    def test_reviewer_and_tester_lessons_reach_the_verifier(self):
        self.add("review only after every change is committed", roles=["worker-reviewer"])
        self.add("capture screenshots on the smallest device", roles=["tester"])
        self.add("write the copy in sentence case", roles=["worker-writer"])
        text = self.L.context_text("agent-factory:worker-verifier")
        self.assertIn("review only after every change is committed", text)
        self.assertIn("capture screenshots on the smallest device", text)
        self.assertNotIn("sentence case", text)

    def test_verifier_lessons_do_not_reach_the_reviewer(self):
        self.add("verify on the simulator", roles=["worker-verifier"])
        self.assertNotIn("verify on the simulator", self.L.context_text("worker-reviewer"))

if __name__ == "__main__":
    unittest.main()
