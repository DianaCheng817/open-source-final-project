"""计量口径核对 Agent 专项测试 —— 负责人：华心怡

覆盖里程绝对/相对容差、Decimal 重量进位、可配置规则、体积重、
缺值与非法输入转人工、去重、非运费过滤及共享样例的端到端负例。
全部单元用例使用内存单据，不修改组长维护的共享数据。
"""

from __future__ import annotations

import unittest

from agents.intake import IntakeAgent
from agents.measurement import MeasurementAgent
from core.runner import DataError


def doc(**kw):
    """构造一张默认完全匹配的运费单，按需覆盖测试字段。"""
    base = {
        "bill_id": "B1",
        "waybill_no": "WB1",
        "charge_item": "运费",
        "billing_date": "2026-12-10",
        "order_date": "2026-12-10",
        "qty": 100.0,
        "unit_price": 2.8,
        "amount": 280.0,
        "charged_distance_km": 100.0,
        "system_distance_km": 100.0,
        "actual_weight_t": 2.0,
        "billable_weight_t": 2.0,
    }
    base.update(kw)
    return base


class MeasurementTestCase(unittest.TestCase):
    def setUp(self):
        self.agent = MeasurementAgent()

    def run_agent(self, *documents, rules=None):
        payload = {"documents": list(documents)}
        if rules is not None:
            payload["measurement_rules"] = rules
        return self.agent.handle(payload)


class TestDistance(MeasurementTestCase):
    def test_clean_document_has_two_matched_checks(self):
        out = self.run_agent(doc())
        self.assertEqual(out["diffs"], [])
        self.assertEqual(out["checked"], 1)
        self.assertEqual(len(out["checks"]), 2)
        self.assertEqual(out["stats"]["matched"], 2)

    def test_distance_diff_has_signed_amount_and_evidence(self):
        out = self.run_agent(doc(charged_distance_km=150.0, system_distance_km=120.0))
        distance = next(item for item in out["diffs"] if item["kind"] == "里程")
        self.assertEqual(distance["verdict"], "diff")
        self.assertEqual(distance["amount_gap"], 84.0)
        self.assertFalse(distance["route_to_human"])
        self.assertEqual(distance["confidence"], "high")
        self.assertEqual(distance["evidence"]["delta_km"], 30.0)
        self.assertIn("amount_formula", distance["evidence"])

    def test_distance_exact_tolerance_boundary_does_not_fire(self):
        out = self.run_agent(doc(charged_distance_km=100.5))
        self.assertEqual(out["diffs"], [])

    def test_distance_above_tolerance_fires(self):
        out = self.run_agent(doc(charged_distance_km=100.6))
        self.assertEqual([item["kind"] for item in out["diffs"]], ["里程"])

    def test_relative_tolerance_can_be_configured(self):
        rules = {"distance": {"absolute_tolerance_km": 0.5, "relative_tolerance": 0.02}}
        matched = self.run_agent(doc(charged_distance_km=102.0), rules=rules)
        diff = self.run_agent(doc(charged_distance_km=103.0), rules=rules)
        self.assertEqual(matched["diffs"], [])
        self.assertEqual(len(diff["diffs"]), 1)
        self.assertEqual(diff["diffs"][0]["evidence"]["tolerance_km"], 2.0)

    def test_missing_distance_goes_to_human_without_amount(self):
        out = self.run_agent(doc(system_distance_km=None))
        distance = out["diffs"][0]
        self.assertEqual(distance["verdict"], "insufficient")
        self.assertTrue(distance["route_to_human"])
        self.assertNotIn("amount_gap", distance)

    def test_non_finite_distance_is_rejected_as_insufficient(self):
        out = self.run_agent(doc(system_distance_km=float("nan")))
        self.assertEqual(out["diffs"][0]["kind"], "里程")
        self.assertEqual(out["diffs"][0]["verdict"], "insufficient")

    def test_distance_diff_does_not_invent_amount_without_unit_price(self):
        out = self.run_agent(doc(charged_distance_km=110.0, unit_price=None))
        self.assertEqual(out["diffs"][0]["kind"], "里程")
        self.assertNotIn("amount_gap", out["diffs"][0])


class TestWeight(MeasurementTestCase):
    def test_half_tonne_up_rounding_detects_underbilling(self):
        out = self.run_agent(doc(actual_weight_t=2.2, billable_weight_t=2.2))
        weight = out["diffs"][0]
        self.assertEqual(weight["kind"], "重量")
        self.assertEqual(weight["verdict"], "diff")
        self.assertEqual(weight["evidence"]["expected_billable_weight_t"], 2.5)
        self.assertTrue(weight["route_to_human"])
        self.assertEqual(weight["confidence"], "medium")

    def test_correct_up_rounding_does_not_fire(self):
        out = self.run_agent(doc(actual_weight_t=2.2, billable_weight_t=2.5))
        self.assertEqual(out["diffs"], [])

    def test_exact_step_boundary_is_stable(self):
        out = self.run_agent(doc(actual_weight_t=2.5, billable_weight_t=2.5))
        self.assertEqual(out["diffs"], [])

    def test_nearest_rounding_can_be_configured(self):
        rules = {"weight": {"mode": "nearest"}}
        out = self.run_agent(
            doc(actual_weight_t=2.2, billable_weight_t=2.0), rules=rules
        )
        self.assertEqual(out["diffs"], [])

    def test_step_size_can_be_configured(self):
        rules = {"weight": {"step_t": 1.0}}
        out = self.run_agent(
            doc(actual_weight_t=2.2, billable_weight_t=2.5), rules=rules
        )
        self.assertEqual(out["diffs"][0]["evidence"]["expected_billable_weight_t"], 3.0)

    def test_missing_actual_weight_goes_to_human(self):
        out = self.run_agent(doc(actual_weight_t=""))
        weight = out["diffs"][0]
        self.assertEqual(weight["kind"], "重量")
        self.assertEqual(weight["verdict"], "insufficient")
        self.assertTrue(weight["route_to_human"])

    def test_negative_actual_weight_is_not_rounded(self):
        out = self.run_agent(doc(actual_weight_t=-0.1))
        self.assertEqual(out["diffs"][0]["verdict"], "insufficient")

    def test_dimensions_enable_volumetric_weight(self):
        out = self.run_agent(doc(
            actual_weight_t=0.2,
            billable_weight_t=0.5,
            length_cm=200,
            width_cm=200,
            height_cm=100,
        ))
        weight = out["diffs"][0]
        self.assertEqual(weight["kind"], "重量")
        self.assertAlmostEqual(weight["evidence"]["volumetric_weight_t"], 2 / 3)
        self.assertEqual(weight["evidence"]["expected_billable_weight_t"], 1.0)
        self.assertIn("max(实重, 体积重)", weight["evidence"]["formula"])

    def test_direct_volumetric_weight_can_match(self):
        out = self.run_agent(doc(
            actual_weight_t=0.2,
            volumetric_weight_t=0.8,
            billable_weight_t=1.0,
        ))
        self.assertEqual(out["diffs"], [])

    def test_volume_m3_can_be_used(self):
        out = self.run_agent(doc(
            actual_weight_t=0.2,
            volume_m3=4.8,
            billable_weight_t=1.0,
        ))
        self.assertEqual(out["diffs"], [])

    def test_incomplete_dimensions_go_to_human(self):
        out = self.run_agent(doc(length_cm=200, width_cm=100))
        weight = out["diffs"][0]
        self.assertEqual(weight["kind"], "重量")
        self.assertEqual(weight["verdict"], "insufficient")
        self.assertIn("不完整", weight["detail"])


class TestMeasurementContract(MeasurementTestCase):
    def test_non_freight_is_ignored(self):
        out = self.run_agent(doc(charge_item="燃料附加费"))
        self.assertEqual(out["checked"], 0)
        self.assertEqual(out["checks"], [])
        self.assertEqual(out["diffs"], [])

    def test_same_waybill_and_kind_is_reported_once(self):
        docs = [
            doc(bill_id="B1", charged_distance_km=110.0),
            doc(bill_id="B2", charged_distance_km=120.0),
        ]
        out = self.run_agent(*docs)
        self.assertEqual(len(out["diffs"]), 1)
        self.assertEqual(len(out["checks"]), 4)
        self.assertEqual(out["stats"]["flagged"], 1)

    def test_invalid_rounding_mode_is_data_error(self):
        with self.assertRaises(DataError):
            self.run_agent(doc(), rules={"weight": {"mode": "random"}})

    def test_unknown_rule_is_rejected(self):
        with self.assertRaises(DataError):
            self.run_agent(doc(), rules={"weight": {"unknown": 1}})

    def test_empty_documents_follow_base_failure_path(self):
        with self.assertRaises(DataError):
            self.run_agent()

    def test_every_abnormal_result_has_evidence_and_human_policy(self):
        out = self.run_agent(doc(
            charged_distance_km=150.0,
            actual_weight_t=2.2,
            billable_weight_t=2.2,
        ))
        self.assertEqual(len(out["diffs"]), 2)
        for item in out["diffs"]:
            self.assertTrue(item["evidence"])
            self.assertIn("route_to_human", item)
            self.assertIn(item["verdict"], ("diff", "insufficient"))


class TestMeasurementSharedSamples(unittest.TestCase):
    """用共享样例验证评测正例与负例，但不改写任何共享文件。"""

    @classmethod
    def setUpClass(cls):
        intake = IntakeAgent().handle({})
        cls.out = MeasurementAgent().handle({"documents": intake["documents"]})

    def test_wb1003_has_distance_and_weight_diffs(self):
        kinds = {
            item["kind"] for item in self.out["diffs"]
            if item["waybill_no"] == "WB1003"
        }
        self.assertEqual(kinds, {"里程", "重量"})

    def test_wb1005_correct_weight_rounding_is_not_reported(self):
        matches = [item for item in self.out["diffs"]
                   if item["waybill_no"] == "WB1005" and item["kind"] == "重量"]
        self.assertEqual(matches, [])

    def test_wb1001_has_no_measurement_diff(self):
        matches = [item for item in self.out["diffs"]
                   if item["waybill_no"] == "WB1001"]
        self.assertEqual(matches, [])


if __name__ == "__main__":
    unittest.main()
