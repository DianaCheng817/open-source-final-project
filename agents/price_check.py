"""单价核对 Agent —— 负责人：藏智慧

职责：按运单日期选对应版本报价表，核对单价、燃油附加费、最低收费。
TODO(藏智慧)：跟期运单（下单在旧期、账单在新期）的取价口径要再定一次。
"""

from __future__ import annotations

from typing import Any

from agents.base import BaseAgent


def _pick_book(books: list[dict[str, str]], day: str) -> dict[str, str] | None:
    for book in books:
        if book["effective_from"] <= day <= book["effective_to"]:
            return book
    return None


class PriceCheckAgent(BaseAgent):
    agent_id = "price_check"

    def handle(self, payload: dict[str, Any]) -> dict[str, Any]:
        documents = self.require(payload, "documents")
        books = self.require(payload, "price_book")

        diffs: list[dict[str, Any]] = []
        checked = 0

        for doc in documents:
            if doc["charge_item"] != "运费":
                continue
            checked += 1
            book = _pick_book(books, doc["billing_date"])
            if book is None:
                diffs.append({
                    "bill_id": doc["bill_id"], "waybill_no": doc["waybill_no"],
                    "kind": "单价", "verdict": "no_rule",
                    "detail": f"{doc['billing_date']} 无覆盖报价期",
                    "route_to_human": True, "confidence": "low",
                })
                continue

            std_price = float(book["unit_price_per_km"])
            billed = doc["unit_price"]
            if abs(std_price - billed) > 1e-6:
                gap = round((billed - std_price) * doc["qty"], 2)
                diffs.append({
                    "bill_id": doc["bill_id"], "waybill_no": doc["waybill_no"],
                    "kind": "单价", "verdict": "diff",
                    "detail": f"账单 {billed}/km，报价表 {std_price}/km（{book['effective_from']} 起）",
                    "amount_gap": gap, "route_to_human": False, "confidence": "high",
                })

            # 最低收费
            std_amount = round(std_price * doc["qty"], 2)
            if std_amount < float(book["min_charge"]):
                std_amount = float(book["min_charge"])
            gap = round(doc["amount"] - std_amount, 2)
            if abs(gap) > 0.01 and not any(
                d["bill_id"] == doc["bill_id"] and d["kind"] == "单价" for d in diffs
            ):
                diffs.append({
                    "bill_id": doc["bill_id"], "waybill_no": doc["waybill_no"],
                    "kind": "金额", "verdict": "diff",
                    "detail": f"账单金额 {doc['amount']}，按报价应为 {std_amount}",
                    "amount_gap": gap, "route_to_human": False, "confidence": "high",
                })

        return {"diffs": diffs, "checked": checked}
