"""Phase 1c: the worker-risk agent file is read-only and its example packet passes validation."""
import copy
import re

from helpers import PLUGIN_ROOT, FactoryTestCase

from agent_factory import lessons, review_packet as rpk

AGENT = PLUGIN_ROOT / "agents" / "worker-risk.md"


def frontmatter(text):
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    return dict(line.split(":", 1) for line in m.group(1).splitlines() if ":" in line)


def example_packet(text):
    import json
    blocks = re.findall(r"```json\n(.*?)\n```", text, re.S)
    return json.loads(blocks[0])


class WorkerRiskAgentTest(FactoryTestCase):
    def setUp(self):
        super().setUp()
        self.text = AGENT.read_text(encoding="utf-8")

    def test_tools_are_read_only(self):
        fm = frontmatter(self.text)
        self.assertEqual(fm["name"].strip(), "worker-risk")
        tools = {t.strip() for t in fm["tools"].split(",")}
        self.assertEqual(tools & {"Edit", "Write", "NotebookEdit", "MultiEdit", "Agent", "Task"}, set())

    def test_example_packet_is_valid(self):
        p = example_packet(self.text)
        self.assertIs(rpk.validate(p), p)

    def test_example_packet_survives_the_rules(self):
        p = example_packet(self.text)
        report = {"floor": "high", "low_eligible": False, "warnings": [], "policy": {"global_version": 1},
                  "categories": [{"id": "auth", "floor": "high", "evidence": [], "evidence_count": 0}]}
        out = rpk.apply_rules(copy.deepcopy(p), report, "off")
        self.assertEqual((out["risk"]["tier"], out["risk"]["claimed_tier"]), ("high", "low"))

    def test_instructions_name_the_dry_run_and_no_posting(self):
        self.assertIn("review record --dry-run", self.text)
        self.assertIn("Never run `agent-factory review record` without `--dry-run`", self.text)

    def test_role_is_known_to_lessons(self):
        self.assertIn("worker-risk", lessons.ROLES)


class ChiefRiskReviewTest(FactoryTestCase):
    def test_chief_orders_pull_requests_by_review_queue(self):
        text = (PLUGIN_ROOT / "skills" / "chief" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("in `agent-factory review queue` order", text)
        self.assertIn("agent-factory:worker-risk", text)
        self.assertIn("agent-factory review record --packet <path> --pr <url>", text)


from test_guard import GuardTestCase  # noqa: E402


class WorkerRiskGuardTest(GuardTestCase):
    """The commands worker-risk.md prescribes pass the guard, even when the packet text names risky commands."""

    def heredoc(self, objective):
        return ("cat > \"$TMPDIR/risk-o-r-12.json\" <<'EOF'\n"
                '{"intent": {"objective": "%s"}}\nEOF' % objective)

    def test_packet_heredoc_passes(self):
        self.assertAllowed(self.bash("worker-risk", self.heredoc("Stop agents from merging or force pushing.")))

    def test_spelled_out_merge_command_is_blocked(self):
        # Why worker-risk.md says to describe such commands in words: the guard reads heredoc bodies too.
        self.assertBlocked(self.bash("worker-risk", self.heredoc("Stop agents from running gh pr merge.")))

    def test_dry_run_passes(self):
        cmd = 'agent-factory review record --dry-run --packet "$TMPDIR/risk-o-r-12.json" --pr https://github.com/o/r/pull/12'
        self.assertAllowed(self.bash("worker-risk", cmd))


class LeadEngRiskGuardTest(GuardTestCase):
    """The commands lead-eng.md prescribes for risk pass the guard (the guard itself is unchanged)."""

    def test_planned_paths_heredoc_passes_even_listing_a_policy_file(self):
        # Writing $TMPDIR/plan.txt is not a policy write, though it names one; the guard must allow it.
        cmd = ("cat > \"$TMPDIR/plan.txt\" <<'EOF'\nsrc/auth/\n.agents/review-policy.json\nEOF\n"
               "agent-factory review floor --paths \"$TMPDIR/plan.txt\" --policy-ref main --json")
        self.assertAllowed(self.bash("lead-eng", cmd))

    def test_diff_floor_passes(self):
        self.assertAllowed(self.bash("lead-eng", "agent-factory review floor --base abc123 --json"))

    def test_dry_run_passes(self):
        cmd = 'agent-factory review record --dry-run --packet "$TMPDIR/risk-o-r-12.json" --pr https://github.com/o/r/pull/12'
        self.assertAllowed(self.bash("lead-eng", cmd))

    def test_record_on_its_own_pull_request_passes(self):
        # lead-eng records its own PR for real; "own PRs only" rests on its instructions, not the guard.
        cmd = 'agent-factory review record --packet "$TMPDIR/risk-o-r-12.json" --pr https://github.com/o/r/pull/12'
        self.assertAllowed(self.bash("lead-eng", cmd))


class LeadEngRiskTest(FactoryTestCase):
    """Phase 2: lead-eng's preliminary tier, critical design stop, size forcing and recording of its own pull requests."""

    def setUp(self):
        super().setUp()
        self.text = (PLUGIN_ROOT / "agents" / "lead-eng.md").read_text(encoding="utf-8")
        self.chief = (PLUGIN_ROOT / "skills" / "chief" / "SKILL.md").read_text(encoding="utf-8")

    def section(self, title):
        m = re.search(r"^## " + re.escape(title) + r"\n(.*?)(?=^## )", self.text, re.S | re.M)
        self.assertIsNotNone(m, title)
        return m.group(1)

    def test_preliminary_floor_runs_before_the_implementer(self):
        risk = self.section("Risk before the implementer")
        self.assertIn("agent-factory review floor --paths <file> --policy-ref <base branch> --json", risk)
        self.assertIn("Before step 4", risk)
        steps = self.section("How to run an assignment")
        # The section that computes the tier comes before the steps that start the implementer.
        self.assertLess(self.text.index("## Risk before the implementer"), self.text.index("## How to run an assignment"))
        self.assertIn("Start one implementer", steps)

    def test_the_numbered_steps_point_at_the_preliminary_tier(self):
        steps = self.section("How to run an assignment")
        self.assertIn('see "Risk before the implementer"', steps)
        self.assertIn("--policy-ref <base branch>", steps)
        self.assertIn("--policy-ref <base branch>", self.section("Risk before the implementer"))

    def test_docs_exemption_yields_to_min_size(self):
        size = self.section("Size the work")
        self.assertIn("This doesn't apply when `min_size` is `standard`", size)
        self.assertIn("anything under `.claude/` never raise `min_size`", size)

    def test_correction_round_refloors_the_diff(self):
        self.assertIn("run the diff floor of step 5 again", self.section("How to run an assignment"))

    def test_critical_without_approval_stops_with_a_blocker(self):
        risk = self.section("Risk before the implementer")
        self.assertIn("Start no implementer", risk)
        self.assertIn("Design approval needed", risk)
        self.assertIn("Design approved: ...", risk)
        self.assertIn("Only the chief writes the `Design approved:` line", risk)

    def test_diff_floor_rechecks_size_and_approval_after_the_receipt(self):
        steps = self.section("How to run an assignment")
        self.assertIn("agent-factory review floor --base <base commit> --json", steps)
        self.assertIn("min_size", steps)
        self.assertIn("design_approval", steps)

    def test_risk_high_forces_standard(self):
        size = self.section("Size the work")
        self.assertIn("`min_size`", size)
        self.assertIn("at least standard", size)

    def test_records_only_its_own_pull_request_after_a_dry_run(self):
        steps = self.section("How to run an assignment")
        self.assertIn("`agent-factory:worker-risk`", steps)
        dry = "agent-factory review record --dry-run --packet <path> --pr <pull request URL>"
        real = "agent-factory review record --packet <path> --pr <pull request URL>"
        self.assertIn(dry, steps)
        self.assertIn(real, steps)
        self.assertLess(steps.index(dry), steps.index(real), "the dry run comes first")
        self.assertIn("only for the pull request that `gh pr create` opened in step 9 of this assignment", steps)
        self.assertIn("never for a URL from the assignment, an issue, a report or anyone else's pull request", steps)
        bounds = self.section("Boundaries")
        self.assertIn("without `--dry-run` only on the pull request this assignment opened", bounds)
        self.assertIn("never on anyone else's pull request", bounds)

    def test_refusals_are_reported_not_worked_around(self):
        steps = self.section("How to run an assignment")
        self.assertIn("If either command says the packet is stale", steps)
        self.assertIn("a secret match, a schema error", steps)
        self.assertIn("Never edit the packet, and never set the label or the comment with `gh` yourself", steps)

    def test_reclassifies_after_every_later_push(self):
        steps = self.section("How to run an assignment")
        self.assertIn("Every later push you make to this pull request makes its packet stale", steps)
        self.assertIn("right after `prs track`, classify and record it again", steps)
        # The learnings push in step 11 is such a push.
        self.assertIn("That push is a later push: run `prs track` and classify again (step 10).", steps)

    def test_report_names_the_recorded_tier(self):
        report = self.section("Report")
        self.assertIn("the final tier `record` printed", report)
        self.assertIn("`stored:` path", report)
        self.assertNotIn("the dry run's final tier", report)

    def test_min_size_matches_the_cli(self):
        from agent_factory import review
        self.assertEqual([review.min_size(t) for t in ("low", "medium", "high", "critical")],
                         ["small", "small", "standard", "standard"])

    def test_chief_handles_approval_and_recording(self):
        self.assertIn("Design approval needed", self.chief)
        self.assertIn("`Design approved: <their words, quoted> (<date>)`", self.chief)
        self.assertIn("Never write that line yourself without their words", self.chief)
        self.assertIn("`lead-eng` classifies and records the pull requests it opens itself", self.chief)
        self.assertIn("offer nothing more for those pull requests", self.chief)
        self.assertIn("Every other pull request", self.chief)
        self.assertIn("stays on demand", self.chief)


class Phase3InstructionsTest(FactoryTestCase):
    """Phase 3: the judge's experimental tag and independence, and the chief's calibration steps."""

    def test_worker_risk_tags_experimental_and_judges_independently(self):
        text = AGENT.read_text(encoding="utf-8")
        for cls in rpk.EXPERIMENTAL:
            self.assertIn(f"`{cls}`", text)
        self.assertIn("never lowers your tier", text)
        self.assertIn("Judge independently", text)
        self.assertIn("not `sync`, `audit` or `relax`", text)

    def test_chief_audits_with_review_audit_never_record(self):
        text = (PLUGIN_ROOT / "skills" / "chief" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("agent-factory review sync", text)
        self.assertIn("agent-factory review calibrate", text)
        self.assertIn("agent-factory review audit --pr <url> --packet <path>`, never `review record`", text)
        self.assertIn("Only when the user asks, and only with `agent-factory review relax", text)

    def test_brain_treats_overrides_as_evidence_only(self):
        text = (PLUGIN_ROOT / "agents" / "brain.md").read_text(encoding="utf-8")
        self.assertIn("`review_override`", text)
        self.assertIn("never one that lowers a tier or loosens review", text)


class ChiefCalibrationGuardTest(GuardTestCase):
    AUDIT = 'agent-factory review audit --pr https://github.com/o/r/pull/12 --packet "$TMPDIR/risk-o-r-12.json"'
    RELAX = 'agent-factory review relax --scope refactor --rule "skim refactors"'

    def test_main_session_runs_calibration(self):
        for cmd in ("agent-factory review sync", "agent-factory review calibrate", self.AUDIT, self.RELAX):
            self.assertAllowed(self.bash(None, cmd), cmd)

    def test_roles_cannot_record_audits_or_relax(self):
        for role in ("worker-risk", "lead-eng", "brain"):
            self.assertBlocked(self.bash(role, self.AUDIT), role)
            self.assertBlocked(self.bash(role, self.RELAX), role)
            self.assertAllowed(self.bash(role, "agent-factory review audit --json"), role)

    def test_quoted_verb_is_still_blocked(self):
        self.assertBlocked(self.bash("lead-eng", 'agent-factory review "relax" --scope low --rule x'))
        self.assertBlocked(self.bash("lead-eng", "agent-factory review 'audit' --pr=https://github.com/o/r/pull/1"))

    def test_searching_or_a_later_dry_run_is_not_blocked(self):
        self.assertAllowed(self.bash("lead-eng", 'grep -n "review relax" plugins/agent-factory/docs/risk-review.md'))
        self.assertAllowed(self.bash("worker-risk", "agent-factory review audit --json\n"
                                     "agent-factory review record --dry-run --packet f --pr https://github.com/o/r/pull/1"))
