"""单价核对 Agent 的专项回归测试 —— 负责人：藏智慧

覆盖：跟期运单按运单日期锁价、单价核对、最低收费核对、
      燃油附加费核对、报价期无覆盖转人工。
运行：python -m unittest discover -s tests -t . -v
"""

from __future__ import annotations

import unittest

from agents.price_check import PriceCheckAgent

BOOKS = [
    {"effective_from": "2026-11-01", "effective_to": "2026-11-30",
     "unit_price_per_km": "2.50", "fuel_rate": "0.06", "min_charge": "30.00"},
    {"effective_from": "2026-12-01", "effective_to": "2026-12-31",
     "unit_price_per_km": "2.80", "fuel_rate": "0.08", "min_charge": "35.00"},
]


def _doc(**kw):
    base = {
        "bill_id": "B1", "waybill_no": "WB1", "charge_item": "运费",
        "billing_date": "2026-12-10", "order_date": "2026-12-10",
        "qty": 100.0, "unit_price": 2.80, "amount": 280.0,
    }
    base.update(kw)
    return base


class TestPriceCheck(unittest.TestCase):
    def setUp(self):
        self.agent = PriceCheckAgent()

    def test_跟期运单按运单日期锁价(self):
        """下单在11月、账单跨到12月：应锁11月报价2.50，不能套12月2.80。"""
        docs = [_doc(order_date="2026-11-20", billing_date="2026-12-05",
                     unit_price=2.80, amount=280.0)]
        out = self.agent.handle({"documents": docs, "price_book": BOOKS})
        price = [d for d in out["diffs"] if d["kind"] == "单价"]
        self.assertEqual(len(price), 1)
        self.assertEqual(price[0]["amount_gap"], 30.0)   # (2.80-2.50)*100
        self.assertIn("order_date", price[0]["detail"])

    def test_跟期运单按新期单价计费不误报(self):
        """下单在12月、账单也在12月，按2.80计费应无差异。"""
        docs = [_doc(order_date="2026-12-02", billing_date="2026-12-10",
                     unit_price=2.80, amount=280.0)]
        out = self.agent.handle({"documents": docs, "price_book": BOOKS})
        self.assertEqual(out["diffs"], [])

    def test_最低收费核对(self):
        """小里程运费低于最低收费，按最低收费兜底。"""
        docs = [_doc(qty=5.0, unit_price=2.80, amount=14.0)]  # 应为35.00
        out = self.agent.handle({"documents": docs, "price_book": BOOKS})
        amounts = [d for d in out["diffs"] if d["kind"] == "金额"]
        self.assertEqual(len(amounts), 1)
        self.assertEqual(amounts[0]["amount_gap"], -21.0)

    def test_燃料附加费核对(self):
        """同运单有运费基数时，按 fuel_rate 核对燃料附加费。"""
        docs = [
            _doc(bill_id="B1", waybill_no="WB1", unit_price=2.80, amount=280.0),
            _doc(bill_id="B2", waybill_no="WB1", charge_item="燃料附加费",
                 qty=1.0, unit_price=50.0, amount=50.0),  # 应为 280*0.08=22.40
        ]
        out = self.agent.handle({"documents": docs, "price_book": BOOKS})
        fuels = [d for d in out["diffs"] if d["kind"] == "燃料附加费"]
        self.assertEqual(len(fuels), 1)
        self.assertEqual(fuels[0]["amount_gap"], 27.6)

    def test_燃料附加费无运费基数不误报(self):
        docs = [_doc(bill_id="B2", charge_item="燃料附加费",
                     qty=1.0, unit_price=35.0, amount=35.0)]
        out = self.agent.handle({"documents": docs, "price_book": BOOKS})
        self.assertEqual(out["diffs"], [])

    def test_报价期无覆盖转人工(self):
        docs = [_doc(order_date="2026-10-15", billing_date="2026-12-10")]
        out = self.agent.handle({"documents": docs, "price_book": BOOKS})
        self.assertEqual(len(out["diffs"]), 1)
        self.assertEqual(out["diffs"][0]["verdict"], "no_rule")
        self.assertTrue(out["diffs"][0]["route_to_human"])


if __name__ == "__main__":
    unittest.main()
