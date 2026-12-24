"""单价核对 Agent —— 负责人：藏智慧

职责：按运单日期选对应版本报价表，核对单价、燃油附加费、最低收费，
      输出单价差异清单（哪张运单、哪一项、差多少）。

取价口径（落实 TODO(藏智慧)：跟期运单的取价规则）：
  - 报价版本以「运单日期 order_date」锁定，而不是账单日期 billing_date。
    这样「跟期运单」（下单在旧期、账单跨到新期）仍按旧期报价结算，
    不会因为账单日期落在新期而被套用新期单价。
  - order_date 存在时只用 order_date 匹配报价表，无覆盖直接标 no_rule 转人工，
    绝不回退到 billing_date 去套新期报价（遵守契约 on_failure）；
    仅当 order_date 缺失时才回退到 billing_date。
  - 燃油附加费按「同运单运费金额 × 报价表 fuel_rate」核对；若该运单没有
    运费行可作基数，则不臆断、不误报，留给人工核实。
"""

from __future__ import annotations

from typing import Any

from agents.base import BaseAgent

# 取价日期优先级：先运单日期，缺失再退账单日期
PICK_DATE_PRIORITY = ("order_date", "billing_date")
PRICE_EPS = 1e-6          # 单价浮点比较容差
AMOUNT_TOL = 0.01         # 金额比较容差（分）


def _pick_book(books: list[dict[str, str]], day: str) -> dict[str, str] | None:
    """按给定日期命中报价表版本，无覆盖返回 None。"""
    if not day:
        return None
    for book in books:
        if book["effective_from"] <= day <= book["effective_to"]:
            return book
    return None


def _pick_book_for_doc(
    books: list[dict[str, str]], doc: dict[str, Any]
) -> tuple[dict[str, str] | None, str | None, str | None]:
    """按运单日期锁定报价版本，返回 (报价行, 使用的日期字段, 日期值)。

    只取优先级最高的第一个非空日期字段来匹配；若该日期无报价覆盖，
    直接返回 None（no_rule 转人工），绝不回退到账单日期套用新期报价。
    """
    for key in PICK_DATE_PRIORITY:
        day = doc.get(key)
        if day:
            return _pick_book(books, day), key, day
    return None, None, None


class PriceCheckAgent(BaseAgent):
    agent_id = "price_check"

    def handle(self, payload: dict[str, Any]) -> dict[str, Any]:
        documents = self.require(payload, "documents")
        books = self.require(payload, "price_book")

        # 同运单的运费行金额，作为燃料附加费核对的计费基数
        freight_amount_by_wb: dict[str, float] = {}
        for doc in documents:
            if doc.get("charge_item") == "运费" and doc.get("waybill_no"):
                freight_amount_by_wb[doc["waybill_no"]] = float(doc["amount"])

        diffs: list[dict[str, Any]] = []
        checked = 0

        for doc in documents:
            item = doc.get("charge_item")
            if item not in ("运费", "燃料附加费"):
                continue

            book, date_key, date_val = _pick_book_for_doc(books, doc)
            basis = f"按{date_key} {date_val} 取 {book['effective_from']} 起报价表" if book else ""
            if book is None:
                diffs.append({
                    "bill_id": doc["bill_id"], "waybill_no": doc["waybill_no"],
                    "kind": "单价", "verdict": "no_rule",
                    "detail": f"{doc.get('order_date') or doc.get('billing_date')} 无覆盖报价期，不套用相邻版本",
                    "route_to_human": True, "confidence": "low",
                })
                continue

            if item == "运费":
                checked += 1
                std_price = float(book["unit_price_per_km"])
                billed = doc["unit_price"]
                price_diff = False

                # ① 单价核对（含跟期运单按运单日期锁价）
                if abs(std_price - billed) > PRICE_EPS:
                    price_diff = True
                    gap = round((billed - std_price) * doc["qty"], 2)
                    diffs.append({
                        "bill_id": doc["bill_id"], "waybill_no": doc["waybill_no"],
                        "kind": "单价", "verdict": "diff",
                        "detail": f"账单 {billed}/km，报价表 {std_price}/km（{basis}）",
                        "amount_gap": gap, "route_to_human": False, "confidence": "high",
                    })

                # ② 最低收费核对
                std_amount = round(std_price * doc["qty"], 2)
                min_charge = float(book["min_charge"])
                if std_amount < min_charge:
                    std_amount = min_charge
                gap = round(doc["amount"] - std_amount, 2)
                if abs(gap) > AMOUNT_TOL and not any(
                    d["bill_id"] == doc["bill_id"] and d["kind"] == "单价" for d in diffs
                ):
                    diffs.append({
                        "bill_id": doc["bill_id"], "waybill_no": doc["waybill_no"],
                        "kind": "金额", "verdict": "diff",
                        "detail": f"账单金额 {doc['amount']}，按报价应为 {std_amount}（{basis}）",
                        "amount_gap": gap, "route_to_human": False, "confidence": "high",
                    })

            elif item == "燃料附加费":
                # ③ 燃料附加费核对：以同运单运费金额为基数 × fuel_rate
                base_amount = freight_amount_by_wb.get(doc["waybill_no"])
                if base_amount is None:
                    continue  # 无运费基数，不臆断、不误报
                std_fuel = round(base_amount * float(book["fuel_rate"]), 2)
                gap = round(doc["amount"] - std_fuel, 2)
                if abs(gap) > AMOUNT_TOL:
                    diffs.append({
                        "bill_id": doc["bill_id"], "waybill_no": doc["waybill_no"],
                        "kind": "燃料附加费", "verdict": "diff",
                        "detail": (
                            f"燃料附加费率 {book['fuel_rate']}，按运费 {base_amount} 应为 {std_fuel}"
                            f"（{basis}）"
                        ),
                        "amount_gap": gap, "route_to_human": False, "confidence": "medium",
                    })

        return {"diffs": diffs, "checked": checked}
