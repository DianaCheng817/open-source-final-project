"""受理阶段的金额边界、异常数值及跨表定位回归测试。"""

import unittest

from agents.intake import IntakeAgent, convert_value, map_row
from tests.test_intake import BOOKS, bill, ledger


class TestIntakeBoundaries(unittest.TestCase):
    def run_batch(self, bills, *, ledger_rows=None, units=None):
        return IntakeAgent().handle({
            "carrier_bill": bills,
            "waybill_ledger": [ledger()] if ledger_rows is None else ledger_rows,
            "price_book": [dict(row) for row in BOOKS],
            "units": units or {},
        })

    def test_one_cent_difference_is_allowed_in_both_directions(self):
        for amount in ("0.99", "1.01"):
            with self.subTest(amount=amount):
                result = self.run_batch([bill(qty="1", unit_price="1", amount=amount)])
                self.assertEqual(result["dirty"], [])
                self.assertEqual(result["documents"][0]["amount"], float(amount))

    def test_more_than_one_cent_is_not_rounded_away(self):
        for amount in ("0.989999", "1.010001", "1.02"):
            with self.subTest(amount=amount):
                result = self.run_batch([bill(qty="1", unit_price="1", amount=amount)])
                self.assertEqual(result["documents"], [])
                self.assertIn("金额与数量", result["dirty"][0]["problems"][0])

    def test_overflow_in_distance_is_isolated_to_the_bad_row(self):
        result = self.run_batch([bill(charged_distance="1e309"), bill(bill_id="B2")])
        self.assertEqual([doc["bill_id"] for doc in result["documents"]], ["B2"])
        self.assertEqual(result["dirty"][0]["row"], 2)
        self.assertIn("charged_distance", result["dirty"][0]["problems"][0])

    def test_overflow_during_scaling_is_rejected_with_or_without_hint(self):
        for text, hint in (("1e306万元", ""), ("1e306", "万元")):
            with self.subTest(text=text, hint=hint):
                value, reason = convert_value("amount", text, hint)
                self.assertIsNone(value)
                self.assertIn("范围", reason)

    def test_overflow_in_freight_product_is_reported(self):
        result = self.run_batch([bill(qty="1e200", unit_price="1e200")])
        self.assertEqual(result["documents"], [])
        self.assertIn("数量×单价超出", result["dirty"][0]["problems"][0])

    def test_first_nonempty_alias_wins(self):
        mapped = map_row({"单号": " ", "Bill-No": "0007", "bill_id": "0009"})
        self.assertEqual(mapped["bill_id"], "0007")

    def test_ledger_units_are_applied_to_the_ledger_only(self):
        result = self.run_batch(
            [bill(charged_distance="60")],
            ledger_rows=[ledger(system_distance_km="60000", actual_weight_t="1250")],
            units={"waybill_ledger": {"system_distance_km": "m", "actual_weight_t": "kg"}},
        )
        doc = result["documents"][0]
        self.assertEqual(doc["charged_distance_km"], 60)
        self.assertEqual(doc["system_distance_km"], 60)
        self.assertEqual(doc["actual_weight_t"], 1.25)

    def test_duplicate_waybill_warns_and_uses_first_ledger_row(self):
        result = self.run_batch(
            [bill()], ledger_rows=[ledger(), ledger(system_distance_km="999")]
        )
        self.assertEqual(result["documents"][0]["system_distance_km"], 60)
        self.assertIn("重复", result["issues"][0])
        self.assertIn("WB1", result["issues"][0])

    def test_blank_ledger_key_is_reported_separately_from_bill_errors(self):
        result = self.run_batch([bill()], ledger_rows=[ledger(), ledger(waybill_no=" ")])
        self.assertIn("第 3 行", result["issues"][0])
        self.assertIn("waybill_no", result["issues"][0])
        self.assertEqual(result["stats"], {"bills": 1, "clean": 1, "dirty": 0})

    def test_one_bad_bill_has_one_source_row_and_multiple_reasons(self):
        result = self.run_batch([bill(), bill(bill_id="B2", qty="", amount="USD 60")])
        self.assertEqual(result["stats"], {"bills": 2, "clean": 1, "dirty": 1})
        (item,) = result["dirty"]
        self.assertEqual((item["row"], item["bill_id"], item["waybill_no"]), (3, "B2", "WB1"))
        self.assertIn("qty 缺失", item["problems"])
        self.assertTrue(any("amount" in p and "外币" in p for p in item["problems"]))
