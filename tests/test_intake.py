"""受理与标准化 Skill 单元测试 —— 负责人：蔡征芸

覆盖字段映射别名、单位换算（里程/重量/金额/数量）、脏数据识别
（缺字段、错误类型、未知费用项、台账无此运单、重复 bill_id、非法日期、
非金额关系、负数、燃料附加费里程口径），以及跨表关联与不丢单不变量。

不依赖 data/ 下的共享样例表：全部用内存构造，避免影响组长口径。
运行：python -m unittest tests.test_intake -v
"""

from __future__ import annotations

import unittest

from agents.intake import (
    ALIASES,
    convert_value,
    map_row,
    IntakeAgent,
)


def bill(**kw):
    base = {
        "bill_id": "B1",
        "waybill_no": "WB1",
        "charge_item": "运费",
        "billing_date": "2026-12-10",
        "qty": "60",
        "unit_price": "2.80",
        "amount": "168.00",
        "charged_distance": "60",
    }
    base.update(kw)
    return base


def ledger(**kw):
    base = {
        "waybill_no": "WB1",
        "order_date": "2026-12-10",
        "actual_weight_t": "1.0",
        "billable_weight_t": "1.0",
        "system_distance_km": "60",
    }
    base.update(kw)
    return base


BOOKS = [{
    "effective_from": "2026-12-01", "effective_to": "2026-12-31",
    "unit_price_per_km": "2.80", "fuel_rate": "0.08", "min_charge": "35.00",
}]


class TestFieldMapping(unittest.TestCase):
    def test_alias_english(self):
        m = map_row({"bill_no": "B1", "waybill": "WB1", "fee_type": "运费",
                     "bill_date": "2026-12-10", "quantity": "60",
                     "unit_rate": "2.80", "total_fee": "168", "billed_distance": "60"})
        self.assertEqual(m["bill_id"], "B1")
        self.assertEqual(m["waybill_no"], "WB1")
        self.assertEqual(m["charge_item"], "运费")
        self.assertEqual(m["billing_date"], "2026-12-10")
        self.assertEqual(m["qty"], "60")
        self.assertEqual(m["unit_price"], "2.80")
        self.assertEqual(m["amount"], "168")
        self.assertEqual(m["charged_distance"], "60")

    def test_alias_chinese(self):
        m = map_row({"单号": "B1", "运单号": "WB1", "费用类型": "运费",
                     "账单日期": "2026-12-10", "数量": "60", "单价": "2.80",
                     "金额": "168", "账单里程": "60"})
        self.assertEqual(m["bill_id"], "B1")
        self.assertEqual(m["charge_item"], "运费")
        self.assertEqual(m["amount"], "168")

    def test_unknown_columns_preserved(self):
        m = map_row({"bill_id": "B1", "remark": "备注X"})
        self.assertEqual(m["remark"], "备注X")

    def test_extra_alias_not_polluting_global(self):
        m = map_row({"carrier_bill_id": "B9"}, {"bill_id": ["carrier_bill_id"]})
        self.assertEqual(m["bill_id"], "B9")
        self.assertNotIn("carrier_bill_id", ALIASES["bill_id"])

    def test_case_insensitive(self):
        m = map_row({"Bill_No": "B1", "Waybill No": "WB1"})
        self.assertEqual(m["bill_id"], "B1")
        self.assertEqual(m["waybill_no"], "WB1")


class TestUnitConversion(unittest.TestCase):
    def test_distance_km_passthrough(self):
        val, err = convert_value("charged_distance", "120")
        self.assertIsNone(err)
        self.assertAlmostEqual(val, 120.0)

    def test_distance_m_to_km(self):
        val, err = convert_value("charged_distance", "1500m")
        self.assertIsNone(err)
        self.assertAlmostEqual(val, 1.5)

    def test_distance_header_unit_hint(self):
        val, err = convert_value("charged_distance", "120", "m")
        self.assertIsNone(err)
        self.assertAlmostEqual(val, 0.12)

    def test_weight_kg_to_t(self):
        val, err = convert_value("actual_weight_t", "2500kg")
        self.assertIsNone(err)
        self.assertAlmostEqual(val, 2.5)

    def test_weight_smallest_unit_g(self):
        val, err = convert_value("actual_weight_t", "1500000g")
        self.assertIsNone(err)
        self.assertAlmostEqual(val, 1.5, places=6)

    def test_money_rmb_and_yuan(self):
        self.assertAlmostEqual(convert_value("amount", "¥168")[0], 168.0)
        self.assertAlmostEqual(convert_value("amount", "1.68万元")[0], 16800.0)

    def test_qty_thousand_separator(self):
        val, err = convert_value("qty", "1,200")
        self.assertIsNone(err)
        self.assertAlmostEqual(val, 1200.0)

    def test_identifier_never_converted(self):
        val, err = convert_value("waybill_no", "WB1000")
        self.assertIsNone(val)
        self.assertIsNotNone(err)

    def test_unknown_unit_goes_dirty(self):
        val, err = convert_value("actual_weight_t", "2.5担")
        self.assertIsNone(val)
        self.assertIn("无法识别", err)

    def test_foreign_currency_rejected(self):
        val, err = convert_value("amount", "168 USD")
        self.assertIsNone(val)
        self.assertIn("外币", err)

    def test_conflicting_units_rejected(self):
        val, err = convert_value("charged_distance", "1500m", "km")
        self.assertIsNone(val)
        self.assertIn("冲突", err)

    def test_negative_distance_reported(self):
        val, err = convert_value("charged_distance", "-5km")
        self.assertIsNone(err)
        self.assertAlmostEqual(val, -5.0)


class TestDirtyDetection(unittest.TestCase):
    def setUp(self):
        self.agent = IntakeAgent()

    def _run(self, bills=None, ledger_rows=None, books=None, payload=None):
        p = {
            "carrier_bill": bills if bills is not None else [bill()],
            "waybill_ledger": ledger_rows if ledger_rows is not None else [ledger()],
            "price_book": books if books is not None else BOOKS,
        }
        if payload:
            p.update(payload)
        return self.agent.handle(p)

    def assert_dirty(self, out, *needles):
        self.assertEqual(len(out["documents"]), 0, out)
        self.assertEqual(len(out["dirty"]), 1, out)
        text = "；".join(out["dirty"][0]["problems"])
        for n in needles:
            self.assertIn(n, text)

    def test_clean_row_passes(self):
        out = self._run()
        self.assertEqual(len(out["documents"]), 1)
        self.assertEqual(out["dirty"], [])
        self.assertEqual(out["documents"][0]["bill_id"], "B1")

    def test_missing_qty_dirty(self):
        out = self._run([bill(qty="")])
        self.assert_dirty(out, "qty 缺失")

    def test_missing_bill_id_dirty(self):
        out = self._run([bill(bill_id="")])
        self.assert_dirty(out, "bill_id 缺失")

    def test_unknown_charge_item_dirty(self):
        out = self._run([bill(charge_item="神秘费用")])
        self.assert_dirty(out, "不在已知费用项")

    def test_invalid_date_dirty(self):
        out = self._run([bill(billing_date="2026-13-40")])
        self.assert_dirty(out, "不是合法日期")

    def test_date_normalized_not_dirty(self):
        out = self._run([bill(billing_date="2026/12/10")])
        self.assertEqual(len(out["documents"]), 1)
        self.assertEqual(out["documents"][0]["billing_date"], "2026-12-10")

    def test_waybill_not_in_ledger_dirty(self):
        out = self._run([bill(waybill_no="WB999")])
        self.assert_dirty(out, "台账中不存在")

    def test_duplicate_bill_id_in_batch_dirty(self):
        out = self._run([bill(), bill()])
        self.assertEqual(len(out["documents"]), 1)
        self.assertEqual(len(out["dirty"]), 1)
        self.assertIn("重复", "；".join(out["dirty"][0]["problems"]))

    def test_amount_not_matching_qty_times_price_dirty(self):
        out = self._run([bill(qty="60", unit_price="2.80", amount="999")])
        self.assert_dirty(out, "金额与数量×单价不符")

    def test_negative_amount_dirty(self):
        out = self._run([bill(amount="-168")])
        self.assert_dirty(out, "负数")

    def test_fuel_with_nonzero_distance_dirty(self):
        out = self._run([bill(charge_item="燃料附加费", qty="1", unit_price="35",
                             amount="35", charged_distance="60")])
        self.assert_dirty(out, "燃料附加费")

    def test_qty_not_numeric_dirty(self):
        out = self._run([bill(qty="六十")])
        self.assert_dirty(out, "不是数字")

    def test_ledger_weight_missing_dirty(self):
        rows = [ledger(actual_weight_t="")]
        out = self._run(ledger_rows=rows)
        self.assert_dirty(out, "actual_weight_t")

    def test_mixed_unit_bill_clean(self):
        """带单位的数值也能干净通过（1500m 里程 = 1.5km）。"""
        b = bill(qty="1200", unit_price="2.80", amount="3360", charged_distance="1500m")
        led = ledger(system_distance_km="1.5", actual_weight_t="2500kg", billable_weight_t="2.5")
        out = self._run([b], [led])
        self.assertEqual(len(out["documents"]), 1)
        doc = out["documents"][0]
        self.assertAlmostEqual(doc["charged_distance_km"], 1.5)
        self.assertAlmostEqual(doc["actual_weight_t"], 2.5)

    def test_header_unit_and_inline_unit_conflict_dirty(self):
        out = self._run([bill(charged_distance="1500m")],
                       payload={"units": {"charged_distance": "km"}})
        self.assert_dirty(out, "冲突")

    def test_book_period_inverted_reported_as_issue(self):
        bad = [{"effective_from": "2026-12-31", "effective_to": "2026-12-01",
                "unit_price_per_km": "2.80", "fuel_rate": "0.08", "min_charge": "35.00"}]
        out = self._run(books=bad)
        self.assertTrue(out["issues"], "覆盖期颠倒应进入 issues")

    def test_stats_invariant_every_bill_accounted(self):
        bills = [
            bill(),
            bill(bill_id="B2", qty=""),            # dirty
            bill(bill_id="B3", waybill_no="WB9"),  # dirty
        ]
        out = self._run(bills)
        s = out["stats"]
        self.assertEqual(s["bills"], 3)
        self.assertEqual(s["clean"] + s["dirty"], s["bills"])


if __name__ == "__main__":
    unittest.main()
