"""重复计费排查 Skill 单元测试 —— 负责人：闵敏

不依赖 data/ 下的共享样例表，全部用内存构造单据，
避免影响组长的预期结果口径。运行：
    python -m unittest tests.test_duplicate -v
"""

from __future__ import annotations

import unittest
from typing import Any

from agents.duplicate import (
    AMEND_DAY_WINDOW,
    SPLIT_QTY_TOLERANCE,
    TYPO_EDIT_DISTANCE,
    DuplicateAgent,
    _edit_distance,
)


def doc(bill_id: str, wb: str, item: str, billing_date: str,
        qty: float, amount: float, ref_km: float = 60.0,
        order_date: str = "2026-12-10", **extra: Any) -> dict[str, Any]:
    d = {
        "bill_id": bill_id,
        "waybill_no": wb,
        "charge_item": item,
        "billing_date": billing_date,
        "qty": qty,
        "unit_price": 2.8,
        "amount": amount,
        "charged_distance_km": qty,
        "system_distance_km": ref_km,
        "actual_weight_t": 2.0,
        "billable_weight_t": 2.0,
        "order_date": order_date,
    }
    d.update(extra)
    return d


class TestDuplicateSkill(unittest.TestCase):
    def setUp(self):
        self.agent = DuplicateAgent()

    def run_flags(self, *docs):
        return self.agent.handle({"documents": list(docs)})["flags"]

    # ---------- D1 纯重复 ----------
    def test_d1_exact_duplicate_high_confidence(self):
        flags = self.run_flags(
            doc("B1", "WB2001", "运费", "2026-12-12", 60, 168.0),
            doc("B2", "WB2001", "运费", "2026-12-12", 60, 168.0),
        )
        self.assertEqual(len(flags), 1)
        f = flags[0]
        self.assertEqual(f["rule_id"], "D1")
        self.assertEqual(f["confidence"], "high")
        self.assertFalse(f["route_to_human"])
        self.assertEqual(f["amount_gap"], 168.0)
        self.assertEqual(f["times"], 2)
        self.assertEqual(f["kind"], "运费")

    # ---------- D2 改单重计 ----------
    def test_d2_amendment_within_3_days(self):
        flags = self.run_flags(
            doc("B1", "WB2002", "运费", "2026-12-10", 80, 100.0),
            doc("B2", "WB2002", "运费", "2026-12-11", 80, 120.0),
        )
        self.assertEqual(flags[0]["rule_id"], "D2")
        self.assertEqual(flags[0]["confidence"], "medium")
        self.assertTrue(flags[0]["route_to_human"])
        self.assertEqual(flags[0]["amount_gap"], 100.0)  # 旧单未作废 = 多收
        self.assertTrue(flags[0]["evidence"]["qty_consistent"])

    def test_d2_window_boundary_3_days_fires(self):
        flags = self.run_flags(
            doc("B1", "WB2003", "运费", "2026-12-08", 80, 100.0),
            doc("B2", "WB2003", "运费", "2026-12-11", 80, 120.0),
        )
        self.assertEqual(flags[0]["rule_id"], "D2")

    def test_d2_window_4_days_falls_back(self):
        flags = self.run_flags(
            doc("B1", "WB2004", "运费", "2026-12-07", 80, 100.0),
            doc("B2", "WB2004", "运费", "2026-12-11", 80, 120.0),
        )
        self.assertEqual(flags[0]["rule_id"], "FALLBACK")
        self.assertEqual(flags[0]["confidence"], "low")
        self.assertTrue(flags[0]["route_to_human"])

    # ---------- D3 拆单 ----------
    def test_d3_split_each_line_full_quantity(self):
        # 两笔各按台账全程 60km 计费，qty 60/60.5 均在 5% 容差内
        self.assertLessEqual(abs(60.5 - 60) / 60, SPLIT_QTY_TOLERANCE)
        flags = self.run_flags(
            doc("B1", "WB2005", "运费", "2026-12-12", 60, 168.0, ref_km=60),
            doc("B2", "WB2005", "运费", "2026-12-13", 60.5, 168.0, ref_km=60),
        )
        self.assertEqual(flags[0]["rule_id"], "D3")
        self.assertEqual(flags[0]["confidence"], "medium")
        self.assertTrue(flags[0]["route_to_human"])
        self.assertEqual(flags[0]["amount_gap"], 168.0)  # 只应计一笔
        self.assertEqual(flags[0]["evidence"]["ledger_distance_km"], 60.0)

    def test_d3_qty_beyond_tolerance_not_split(self):
        # qty 偏差超过 5%，不能判拆单 → 金额相同日期不同 → 兜底转人工
        flags = self.run_flags(
            doc("B1", "WB2006", "运费", "2026-12-12", 60, 168.0, ref_km=60),
            doc("B2", "WB2006", "运费", "2026-12-14", 66, 168.0, ref_km=60),
        )
        self.assertNotEqual(flags[0]["rule_id"], "D3")

    # ---------- D4 跨月重计 ----------
    def test_d4_cross_month_rebill(self):
        flags = self.run_flags(
            doc("B1", "WB2007", "运费", "2026-11-15", 80, 224.0,
                ref_km=120, order_date="2026-11-13"),
            doc("B2", "WB2007", "运费", "2026-12-10", 80, 230.0,
                ref_km=120, order_date="2026-11-13"),
        )
        self.assertEqual(flags[0]["rule_id"], "D4")
        self.assertEqual(flags[0]["confidence"], "medium")
        self.assertTrue(flags[0]["route_to_human"])
        self.assertEqual(flags[0]["evidence"]["months"], ["2026-11", "2026-12"])
        self.assertEqual(flags[0]["evidence"]["order_date"], "2026-11-13")

    # ---------- 兜底与干净数据 ----------
    def test_clean_documents_no_flags(self):
        flags = self.run_flags(
            doc("B1", "WB2008", "运费", "2026-12-12", 60, 168.0),
            doc("B2", "WB2009", "运费", "2026-12-13", 80, 224.0),
            doc("B3", "WB2008", "燃料附加费", "2026-12-12", 1, 35.0, ref_km=0),
        )
        self.assertEqual(flags, [])

    def test_different_charge_items_not_confused(self):
        # 同票号不同费用项出现两次是正常开单，不判重复
        flags = self.run_flags(
            doc("B1", "WB2010", "运费", "2026-12-12", 60, 168.0),
            doc("B2", "WB2010", "燃料附加费", "2026-12-12", 1, 35.0, ref_km=0),
        )
        self.assertEqual(flags, [])

    # ---------- 契约对齐 ----------
    def test_every_flag_has_judgement_evidence(self):
        """契约完成判定：每条疑似重复都附判定依据。"""
        flags = self.run_flags(
            doc("B1", "WB2101", "运费", "2026-12-12", 60, 168.0),
            doc("B2", "WB2101", "运费", "2026-12-12", 60, 168.0),
            doc("B3", "WB2102", "运费", "2026-12-10", 80, 100.0),
            doc("B4", "WB2102", "运费", "2026-12-11", 80, 120.0),
            doc("B5", "WB2103", "运费", "2026-11-15", 80, 224.0, ref_km=120),
            doc("B6", "WB2103", "运费", "2026-12-16", 80, 224.0, ref_km=120),
        )
        self.assertTrue(flags)
        for f in flags:
            self.assertTrue(f.get("rule_id"), f"缺判定规则：{f}")
            self.assertTrue(f.get("detail"), f"缺判定依据说明：{f}")
            self.assertTrue(f.get("evidence"), f"缺结构化证据：{f}")

    def test_flags_sorted_high_confidence_first(self):
        flags = self.run_flags(
            doc("B1", "WB2104", "运费", "2026-12-12", 60, 168.0),
            doc("B2", "WB2104", "运费", "2026-12-12", 60, 168.0),
            doc("B3", "WB2105", "运费", "2026-12-10", 80, 100.0),
            doc("B4", "WB2105", "运费", "2026-12-11", 80, 120.0),
        )
        self.assertEqual([f["confidence"] for f in flags], ["high", "medium"])

    def test_constants_match_plan(self):
        self.assertEqual(AMEND_DAY_WINDOW, 3)
        self.assertEqual(SPLIT_QTY_TOLERANCE, 0.05)

    def test_output_schema_matches_contract(self):
        out = self.agent.handle({"documents": [
            doc("B1", "WB2106", "运费", "2026-12-12", 60, 168.0),
            doc("B2", "WB2106", "运费", "2026-12-12", 60, 168.0),
        ]})
        self.assertIn("flags", out)


class TestCrossRefHint(unittest.TestCase):
    """D2 与单价路的交叉佐证（第二批增强 3）。"""

    def setUp(self):
        self.agent = DuplicateAgent()

    def run_flags(self, *docs):
        return self.agent.handle({"documents": list(docs)})["flags"]

    def test_d2_unit_price_hint_when_prices_differ(self):
        flags = self.run_flags(
            doc("B1", "WB2301", "运费", "2026-12-05", 90, 252.0, unit_price=2.8),
            doc("B2", "WB2301", "运费", "2026-12-07", 90, 270.0, unit_price=3.0),
        )
        self.assertEqual(len(flags), 1)
        f = flags[0]
        self.assertEqual(f["rule_id"], "D2")
        self.assertTrue(f["evidence"]["unit_price_hint"])
        self.assertIn("单价不一致", f["detail"])
        self.assertIn("单价核对路", f["detail"])

    def test_d2_no_hint_when_prices_same(self):
        flags = self.run_flags(
            doc("B1", "WB2302", "运费", "2026-12-05", 80, 224.0),
            doc("B2", "WB2302", "运费", "2026-12-07", 80, 200.0),
        )
        self.assertEqual(len(flags), 1)
        f = flags[0]
        self.assertEqual(f["rule_id"], "D2")
        self.assertFalse(f["evidence"]["unit_price_hint"])
        self.assertNotIn("单价不一致", f["detail"])

    def test_wb1008_pipeline_cross_ref(self):
        """样例 WB1008：改单重计 + 新单单价 3.00 与旧单 2.80 不一致 → 佐证提示。"""
        from core.runner import Orchestrator
        from agents.intake import IntakeAgent
        from agents.price_check import PriceCheckAgent
        from agents.measurement import MeasurementAgent
        from agents.merge import MergeAgent
        orch = Orchestrator({
            "intake": IntakeAgent(), "price_check": PriceCheckAgent(),
            "measurement": MeasurementAgent(), "duplicate": DuplicateAgent(),
            "merge": MergeAgent(),
        })
        result = orch.run({"batch_id": "cross-ref-batch"})
        f = next(d for d in result.diffs
                 if d["source"] == "duplicate" and d["waybill_no"] == "WB1008")
        self.assertTrue(f["evidence"]["unit_price_hint"])
        self.assertEqual(f["evidence"]["unit_prices"], [2.8, 3.0])
        self.assertIn("单价核对路", f["detail"])


class TestDuplicatePipeline(unittest.TestCase):
    """集成层：用 data/ 真实样例跑完整管线，验证 D2/D3/D4 端到端可检出。

    对应评测集 E05/E06/E07（闵敏补充的三类重复计费案例）。
    """

    @classmethod
    def setUpClass(cls):
        from core.runner import Orchestrator
        from agents.intake import IntakeAgent
        from agents.price_check import PriceCheckAgent
        from agents.measurement import MeasurementAgent
        from agents.merge import MergeAgent
        cls.orch = Orchestrator({
            "intake": IntakeAgent(),
            "price_check": PriceCheckAgent(),
            "measurement": MeasurementAgent(),
            "duplicate": DuplicateAgent(),
            "merge": MergeAgent(),
        })
        cls.result = cls.orch.run({"batch_id": "dup-skill-batch"})
        cls.dupes = {d["waybill_no"]: d for d in cls.result.diffs
                     if d["source"] == "duplicate"}

    def test_d2_amendment_case_detected(self):
        f = self.dupes.get("WB1008")
        self.assertIsNotNone(f, "WB1008 改单重计未检出")
        self.assertEqual(f["rule_id"], "D2")
        self.assertTrue(f["route_to_human"])

    def test_d2_amend_ref_from_parent_id(self):
        """E1：样例数据带 parent_id 时，D2 证据应引用改单流水号。"""
        f = self.dupes.get("WB1008")
        self.assertIsNotNone(f, "WB1008 改单重计未检出")
        self.assertEqual(f["evidence"].get("amend_ref"), "AM20261208-01")
        self.assertIn("AM20261208-01", f["detail"])
        self.assertTrue(f["evidence"]["parent_id_linked"])

    def test_d3_split_case_detected(self):
        f = self.dupes.get("WB1009")
        self.assertIsNotNone(f, "WB1009 拆单未检出")
        self.assertEqual(f["rule_id"], "D3")
        self.assertEqual(f["amount_gap"], 336.0)

    def test_d4_cross_month_case_detected(self):
        f = self.dupes.get("WB1010")
        self.assertIsNotNone(f, "WB1010 跨月重计未检出")
        self.assertEqual(f["rule_id"], "D4")
        self.assertIn("2026-11", f["evidence"]["months"])

    def test_d1_still_detected_on_wb1004(self):
        f = self.dupes.get("WB1004")
        self.assertIsNotNone(f, "WB1004 纯重复未检出")
        self.assertEqual(f["rule_id"], "D1")
        self.assertEqual(f["confidence"], "high")


class TestFuzzyWaybillHint(unittest.TestCase):
    """F0 票号错录提示（第二批增强 2）：只提示不判定，一律转人工。"""

    def setUp(self):
        self.agent = DuplicateAgent()

    def test_f0_fires_for_near_identical_waybills(self):
        flags = self.agent.handle({"documents": [
            doc("B1", "WB2201", "运费", "2026-12-20", 90, 252.0),
            doc("B2", "WB2202", "运费", "2026-12-20", 90, 252.0),
        ]})["flags"]
        self.assertEqual(len(flags), 1)
        f = flags[0]
        self.assertEqual(f["rule_id"], "F0")
        self.assertEqual(f["confidence"], "low")
        self.assertTrue(f["route_to_human"])
        self.assertEqual(f["amount_gap"], 0.0)
        self.assertTrue(f["evidence"]["hint_only"])

    def test_f0_not_fired_for_same_waybill(self):
        # 同票号两笔同日同金额走 D1，不该出 F0
        flags = self.agent.handle({"documents": [
            doc("B1", "WB2203", "运费", "2026-12-20", 90, 252.0),
            doc("B2", "WB2203", "运费", "2026-12-20", 90, 252.0),
        ]})["flags"]
        self.assertEqual([f["rule_id"] for f in flags], ["D1"])

    def test_f0_not_fired_when_edit_distance_too_far(self):
        flags = self.agent.handle({"documents": [
            doc("B1", "WB2204", "运费", "2026-12-20", 90, 252.0),
            doc("B2", "WB2299", "运费", "2026-12-20", 90, 252.0),
        ]})["flags"]
        self.assertEqual(flags, [])

    def test_f0_not_fired_when_amounts_or_dates_differ(self):
        flags = self.agent.handle({"documents": [
            doc("B1", "WB2205", "运费", "2026-12-20", 90, 252.0),
            doc("B2", "WB2206", "运费", "2026-12-21", 90, 252.0),
            doc("B3", "WB2207", "运费", "2026-12-20", 90, 280.0),
            doc("B4", "WB2208", "运费", "2026-12-21", 90, 280.0),
        ]})["flags"]
        self.assertEqual(flags, [])

    def test_edit_distance_basics(self):
        self.assertEqual(_edit_distance("WB1011", "WB1012"), 1)
        self.assertEqual(_edit_distance("WB1002", "WB1010"), 2)
        self.assertEqual(_edit_distance("ABC", "ABC"), 0)

    def test_typo_threshold_constant(self):
        self.assertEqual(TYPO_EDIT_DISTANCE, 1)


if __name__ == "__main__":
    unittest.main()
