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
