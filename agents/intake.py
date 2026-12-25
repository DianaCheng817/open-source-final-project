"""受理与标准化 Agent —— 负责人：蔡征芸

职责：把三张表统一成一套字段和单位，挑出脏数据。
TODO(蔡征芸)：字段映射规则、单位换算、串行/版本错位识别都还能再补。
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from agents.base import BaseAgent

DATA = Path(__file__).resolve().parent.parent / "data"


def _read(name: str) -> list[dict[str, str]]:
    with open(DATA / name, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


class IntakeAgent(BaseAgent):
    agent_id = "intake"

    def handle(self, payload: dict[str, Any]) -> dict[str, Any]:
        bills = payload.get("carrier_bill") or _read("carrier_bill.csv")
        ledger = payload.get("waybill_ledger") or _read("waybill_ledger.csv")
        books = payload.get("price_book") or _read("price_book.csv")

        ledger_by_wb = {row["waybill_no"]: row for row in ledger}
        documents: list[dict[str, Any]] = []
        dirty: list[dict[str, Any]] = []

        for bill in bills:
            problems = []
            if not bill.get("qty", "").strip():
                problems.append("qty 缺失")
            if not bill.get("billing_date", "").strip():
                problems.append("billing_date 缺失")
            wb = bill.get("waybill_no", "").strip()
            if not bill.get("bill_id", "").strip():
                problems.append("bill_id 缺失")
            if not bill.get("charge_item", "").strip():
                problems.append("charge_item 缺失")
            if wb not in ledger_by_wb:
                problems.append(f"运单 {wb} 在台账中不存在")
            if problems:
                dirty.append({"bill_id": bill.get("bill_id", ""), "waybill_no": wb, "problems": problems})
                continue

            led = ledger_by_wb[wb]
            numeric_fields = {
                "qty": bill.get("qty"),
                "unit_price": bill.get("unit_price"),
                "amount": bill.get("amount"),
                "charged_distance_km": bill.get("charged_distance"),
                "system_distance_km": led.get("system_distance_km"),
                "actual_weight_t": led.get("actual_weight_t"),
                "billable_weight_t": led.get("billable_weight_t"),
            }
            converted: dict[str, float] = {}
            for field, value in numeric_fields.items():
                try:
                    converted[field] = float(value)
                except (TypeError, ValueError):
                    problems.append(f"{field} 缺失或不是数字")
            if problems:
                dirty.append({"bill_id": bill.get("bill_id", ""), "waybill_no": wb, "problems": problems})
                continue
            documents.append({
                "bill_id": bill["bill_id"],
                "waybill_no": wb,
                "charge_item": bill["charge_item"],
                "billing_date": bill["billing_date"],
                "order_date": led.get("order_date", ""),
                **converted,
            })

        return {
            "documents": documents,
            "dirty": dirty,
            "price_book": books,
            "stats": {"bills": len(bills), "clean": len(documents), "dirty": len(dirty)},
        }
