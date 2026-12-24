"""回归测试：底座与护栏。改了 core/ 必须先跑这个。

负责人：成御萌（组长）
运行：python -m unittest discover -s tests -t . -v
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from agents.duplicate import DuplicateAgent
from agents.intake import IntakeAgent
from agents.measurement import MeasurementAgent
from agents.merge import MergeAgent
from agents.price_check import PriceCheckAgent
from core.contract import DelegationContract, validate_all
from core.governance import Guardrail
from core.runner import Orchestrator

EVAL = Path(__file__).resolve().parent / "eval_cases.json"


def build_orchestrator() -> Orchestrator:
    return Orchestrator({
        "intake": IntakeAgent(),
        "price_check": PriceCheckAgent(),
        "measurement": MeasurementAgent(),
        "duplicate": DuplicateAgent(),
        "merge": MergeAgent(),
    })


class TestContract(unittest.TestCase):
    def test_all_contracts_valid(self):
        self.assertEqual(validate_all(), [], "委托契约存在缺项，先补契约再调度")

    def test_missing_goal_rejected(self):
        bad = DelegationContract(
            agent_id="x", owner="某人", goal="", context=["a"],
            read_scope=["a"], write_scope=[], output_schema={"k": "str"},
            done_criteria="完", on_failure="转人工",
        )
        self.assertTrue(any("目标" in p for p in bad.validate()))

    def test_forbidden_write_scope_rejected(self):
        bad = DelegationContract(
            agent_id="y", owner="某人", goal="结算", context=["a"],
            read_scope=["a"], write_scope=["settlement"], output_schema={"k": "str"},
            done_criteria="完", on_failure="转人工",
        )
        self.assertTrue(any("越界" in p for p in bad.validate()))


class TestGuardrail(unittest.TestCase):
    def test_red_line_action_blocked(self):
        g = Guardrail()
        self.assertFalse(g.review_action("auto_settle").allowed)
        self.assertFalse(g.review_action("send_to_carrier").allowed)

    def test_unknown_action_blocked(self):
        g = Guardrail()
        self.assertFalse(g.review_action("do_whatever").allowed)

    def test_draft_allowed(self):
        g = Guardrail()
        self.assertTrue(g.review_action("generate_draft").allowed)

    def test_forbidden_phrase_blocked(self):
        g = Guardrail()
        self.assertFalse(g.review_text("本批结算已完成", "merge").allowed)

    def test_orphan_diff_blocks_draft(self):
        g = Guardrail()
        draft = {"status": "DRAFT"}
        diffs = [{"bill_id": "B1", "detail": "x"}]     # 没有去向
        self.assertFalse(g.review_completeness(draft, diffs).allowed)

    def test_non_draft_blocks(self):
        g = Guardrail()
        draft = {"status": "FINAL"}
        diffs = [{"bill_id": "B1", "disposition": "reject_bill_line"}]
        self.assertFalse(g.review_completeness(draft, diffs).allowed)


class TestPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.orch = build_orchestrator()
        cls.result = cls.orch.run({"batch_id": "test-batch"})

    def test_status_done(self):
        self.assertEqual(self.result.status, "DONE")

    def test_draft_marked(self):
        self.assertEqual(self.result.draft["status"], "DRAFT")
        self.assertIn("未发送承运商", self.result.draft["note"])

    def test_every_diff_has_disposition(self):
        for d in self.result.diffs:
            self.assertTrue(
                d.get("disposition"), f"差异没有去向：{d}"
            )

    def test_duplicate_amount_positive(self):
        dupes = [d for d in self.result.diffs if d["source"] == "duplicate"]
        self.assertTrue(dupes, "样例数据里应能识别出重复计费")
        self.assertGreater(dupes[0]["amount_gap"], 0)

    def test_graph_has_all_steps(self):
        owners = {s.agent_id: s.owner for s in self.result.graph.steps}
        self.assertEqual(
            owners,
            {"intake": "蔡征芸", "price_check": "藏智慧", "measurement": "华心怡",
             "duplicate": "闵敏", "merge": "高嘉忆"},
        )

    def test_idempotent(self):
        again = self.orch.run({"batch_id": "test-batch"})
        self.assertTrue(again.idempotent_hit)

    def test_eval_cases_expectations(self):
        """评测集：每条用例写明应出现的差异，跑通就算过。"""
        cases = json.loads(EVAL.read_text(encoding="utf-8"))["cases"]
        seen = {(d["source"], d.get("waybill_no"), d.get("kind")) for d in self.result.diffs}
        for case in cases:
            key = (case["source"], case["waybill_no"], case["kind"])
            self.assertIn(key, seen, f"评测用例未命中：{case['desc']}")


if __name__ == "__main__":
    unittest.main()
