"""汇合与结算建议 Agent 专项回归测试 —— 负责人：高嘉忆（gaojiayi0625）

覆盖：冲突裁决、同单金额去重、跨路关联、不可裁决整批转人工、
      少收方向、人工反馈回流、失败分类与护栏兼容。
运行：python -m unittest discover -s tests -t . -v
"""

from __future__ import annotations

import json
import unittest

from agents.merge import MergeAgent
from core.governance import FORBIDDEN_PHRASES, Guardrail
from core.runner import DataError, PolicyError


def price_diff(bill_id="B1", waybill_no="WB1", gap=24.0, confidence="high",
               verdict="diff", kind="单价", **extra):
    row = {
        "bill_id": bill_id, "waybill_no": waybill_no, "kind": kind,
        "verdict": verdict, "detail": f"账单单价高于报价 {gap} 元",
        "amount_gap": gap, "route_to_human": False, "confidence": confidence,
    }
    row.update(extra)
    return row


def measure_diff(bill_id="B1", waybill_no="WB1", gap=84.0, confidence="high",
                 kind="里程", **extra):
    row = {
        "bill_id": bill_id, "waybill_no": waybill_no, "kind": kind,
        "detail": f"账单里程与系统口径不一致，差 {gap} 元",
        "amount_gap": gap, "route_to_human": False, "confidence": confidence,
    }
    row.update(extra)
    return row


def duplicate_flag(waybill_no="WB1", gap=168.0, confidence="high",
                   bill_ids=None, **extra):
    row = {
        "waybill_no": waybill_no, "charge_item": "运费", "kind": "运费",
        "rule_id": "D1", "bill_ids": bill_ids or ["B1", "B2"],
        "detail": "同票号同费用项重复计费",
        "amount_gap": gap, "confidence": confidence,
        "route_to_human": confidence != "high",
    }
    row.update(extra)
    return row


class TestMergeAdjudication(unittest.TestCase):
    def setUp(self):
        self.agent = MergeAgent()

    # ---------- 冲突裁决与金额去重 ----------

    def test_same_bill_multi_actionable_keeps_strongest_only(self):
        """同单两路都判可采纳：按证据等级+来源优先级留一条，另一条转人工佐证。"""
        out = self.agent.handle({
            "price_diffs": [price_diff(gap=24.0)],
            "measurement_diffs": [measure_diff(gap=84.0)],
        })
        diffs = out["draft"]["diffs"]
        self.assertEqual(len(diffs), 2)
        by_source = {d["source"]: d for d in diffs}
        self.assertEqual(by_source["price_check"]["disposition"], "reject_bill_line")
        self.assertEqual(by_source["measurement"]["disposition"], "route_to_human")
        self.assertIn("不重复计入可追回金额", by_source["measurement"]["conflict_note"])
        self.assertEqual(out["draft"]["recoverable_amount"], 24.0)
        self.assertTrue(any(a["type"] == "AMOUNT_DEDUP" for a in out["draft"]["adjudications"]))

    def test_evidence_rank_beats_amount(self):
        """高置信度低金额应胜过中置信度高金额。"""
        out = self.agent.handle({
            "price_diffs": [price_diff(gap=10.0, confidence="high")],
            "measurement_diffs": [measure_diff(gap=500.0, confidence="medium")],
        })
        winner = next(d for d in out["draft"]["diffs"] if d["disposition"] != "route_to_human")
        self.assertEqual(winner["source"], "price_check")

    def test_cross_source_link_does_not_deny_other_view(self):
        """同单单价与计量口径不同：建立关联，不简单否定计量结论。"""
        out = self.agent.handle({
            "price_diffs": [price_diff(gap=24.0)],
            "measurement_diffs": [measure_diff(gap=84.0, confidence="medium", route_to_human=True)],
        })
        notes = [d.get("conflict_note", "") for d in out["draft"]["diffs"]]
        self.assertTrue(any("合并核定" in n for n in notes))
        self.assertTrue(any(a["type"] == "CROSS_SOURCE_LINK" for a in out["draft"]["adjudications"]))

    def test_unresolvable_conflict_escalates_whole_batch(self):
        """同单同口径方向相反且证据同级：整批转人工，不给出可主张金额。"""
        out = self.agent.handle({
            "price_diffs": [price_diff(gap=30.0, kind="金额")],
            "measurement_diffs": [measure_diff(gap=-30.0, kind="金额")],
        })
        draft = out["draft"]
        self.assertTrue(draft["human_review_required"])
        self.assertEqual(draft["recoverable_amount"], 0.0)
        self.assertTrue(all(d["disposition"] == "route_to_human" for d in draft["diffs"]))
        self.assertEqual(len(out["human_queue"]), len(draft["diffs"]))
        self.assertTrue(any(a["type"] == "UNRESOLVED_BATCH" for a in draft["adjudications"]))

    # ---------- 各类输入的处置 ----------

    def test_undercharge_not_counted_as_recoverable(self):
        """账单少收：不进入可追回金额，转人工确认补收，计入疑似少收统计。"""
        out = self.agent.handle({"price_diffs": [price_diff(gap=-21.0)]})
        self.assertEqual(out["draft"]["recoverable_amount"], 0.0)
        self.assertEqual(out["draft"]["suspected_undercharge"], 21.0)
        self.assertEqual(out["draft"]["diffs"][0]["disposition"], "route_to_human")
        self.assertIn("补收", out["draft"]["diffs"][0]["detail"])

    def test_duplicate_confidence_disposition(self):
        """高置信度重复计费可建议驳回，中低置信度转人工。"""
        out = self.agent.handle({
            "duplicate_flags": [
                duplicate_flag("WB1", gap=168.0, confidence="high"),
                duplicate_flag("WB2", gap=252.0, confidence="medium", bill_ids=["B3", "B4"]),
            ]
        })
        by_wb = {d["waybill_no"]: d for d in out["draft"]["diffs"]}
        self.assertEqual(by_wb["WB1"]["disposition"], "reject_duplicate")
        self.assertEqual(by_wb["WB2"]["disposition"], "route_to_human")
        self.assertEqual(out["draft"]["recoverable_amount"], 168.0)

    def test_dirty_goes_human_queue_only(self):
        """脏数据只进人工队列，不混进差异清单。"""
        out = self.agent.handle({
            "dirty_list": [{"bill_id": "B7", "problems": ["qty 缺失", "计费日非法"]}]
        })
        self.assertEqual(out["draft"]["diff_count"], 0)
        self.assertEqual(len(out["human_queue"]), 1)
        self.assertEqual(out["human_queue"][0]["reason"], "qty 缺失；计费日非法")
        self.assertEqual(out["human_queue"][0]["source"], "intake")

    def test_no_rule_goes_human(self):
        """报价无覆盖期（no_rule）不能当成可采纳差异。"""
        out = self.agent.handle({
            "price_diffs": [price_diff(gap=0.0, verdict="no_rule", confidence="low")]
        })
        self.assertEqual(out["draft"]["recoverable_amount"], 0.0)
        self.assertEqual(out["draft"]["diffs"][0]["disposition"], "route_to_human")

    # ---------- 人工反馈回流 ----------

    def test_feedback_can_confirm_high_and_override_to_human(self):
        """反馈可确认高置信度结论，也可把已采纳结论收紧回人工。"""
        out = self.agent.handle({
            "duplicate_flags": [
                duplicate_flag("WB1", gap=168.0, confidence="high"),
                duplicate_flag("WB2", gap=300.0, confidence="medium"),
            ],
            "human_feedback": [
                {"waybill_no": "WB2", "kind": "运费", "decision": "confirm_action",
                 "reason": "已核对改单流水", "reviewer": "复核员"},
                {"waybill_no": "WB1", "decision": "override_to_human",
                 "reason": "承运商补充了作废说明", "reviewer": "复核员"},
            ],
        })
        by_wb = {d["waybill_no"]: d for d in out["draft"]["diffs"]}
        self.assertTrue(by_wb["WB1"]["feedback_applied"])
        self.assertEqual(by_wb["WB1"]["disposition"], "route_to_human")
        self.assertTrue(by_wb["WB2"]["feedback_applied"])
        self.assertEqual(by_wb["WB2"]["disposition"], "route_to_human")  # 中置信度不允许升级
        self.assertEqual(out["draft"]["recoverable_amount"], 0.0)
        self.assertEqual(out["draft"]["summary"]["feedback_applied_count"], 2)

    # ---------- 失败分类与护栏 ----------

    def test_missing_all_inputs_raises_data_error(self):
        with self.assertRaises(DataError):
            self.agent.handle({"batch_id": "B"})

    def test_non_list_input_raises_data_error(self):
        with self.assertRaises(DataError):
            self.agent.handle({"price_diffs": {"bad": 1}})

    def test_forbidden_action_raises_policy_error(self):
        with self.assertRaises(PolicyError):
            self.agent.handle({
                "price_diffs": [price_diff(action="auto_settle")],
            })

    def test_forbidden_phrase_in_input_raises_policy_error(self):
        with self.assertRaises(PolicyError):
            self.agent.handle({
                "price_diffs": [price_diff(detail="结算已完成")],
            })

    def test_draft_passes_all_guardrails(self):
        out = self.agent.handle({
            "price_diffs": [price_diff(gap=24.0)],
            "measurement_diffs": [measure_diff(gap=84.0, route_to_human=True, confidence="medium")],
            "dirty_list": [{"bill_id": "B7", "problems": ["qty 缺失"]}],
        })
        draft = out["draft"]
        guard = Guardrail()
        self.assertTrue(guard.review_text(json.dumps(draft, ensure_ascii=False), "merge").allowed)
        self.assertTrue(guard.review_completeness(draft, draft["diffs"]).allowed)
        self.assertEqual(draft["status"], "DRAFT")
        self.assertIn("未发送承运商", draft["note"])
        for phrase in FORBIDDEN_PHRASES:
            self.assertNotIn(phrase, draft["note"])

    def test_sort_is_deterministic(self):
        """相同证据与金额时，排序由稳定键决定，重复运行结果完全一致。"""
        payload = {
            "price_diffs": [
                price_diff("B3", "WB3", 24.0), price_diff("B1", "WB1", 24.0),
                price_diff("B2", "WB2", 24.0),
            ]
        }
        first = self.agent.handle(payload)
        second = self.agent.handle(payload)
        self.assertEqual(first, second)
        self.assertEqual(
            [d["bill_id"] for d in first["draft"]["diffs"]], ["B1", "B2", "B3"]
        )


if __name__ == "__main__":
    unittest.main()
