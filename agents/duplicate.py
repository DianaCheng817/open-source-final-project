"""重复计费排查 Agent —— 负责人：闵敏

职责：识别改单前后新旧两笔是否同一票、拆单与跳月重计。
TODO(闵敏)：改单前后的关联字段目前靠（票号, 费用项, 金额, 日期）全同来兜，
真实场景要用改单流水的 parent_id 关联。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from agents.base import BaseAgent


class DuplicateAgent(BaseAgent):
    agent_id = "duplicate"

    def handle(self, payload: dict[str, Any]) -> dict[str, Any]:
        documents = self.require(payload, "documents")

        buckets: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for doc in documents:
            buckets[(doc["waybill_no"], doc["charge_item"])].append(doc)

        flags: list[dict[str, Any]] = []
        for (waybill_no, item), docs in buckets.items():
            if len(docs) < 2:
                continue
            ids = [d["bill_id"] for d in docs]
            amounts = {d["amount"] for d in docs}
            dates = {d["billing_date"] for d in docs}
            same_amount = len(amounts) == 1
            same_date = len(dates) == 1
            flags.append({
                "waybill_no": waybill_no,
                "charge_item": item,
                "kind": item,          # 与其他 Agent 的差异字段对齐
                "bill_ids": ids,
                "times": len(docs),
                "detail": (
                    f"同票号 {waybill_no} 的「{item}」出现 {len(docs)} 次"
                    + ("，金额与计费日完全一致" if same_amount and same_date else "，金额或日期不同，需核对改单")
                ),
                "amount_gap": round(docs[-1]["amount"] * (len(docs) - 1), 2),
                "confidence": "high" if same_amount and same_date else "medium",
                "route_to_human": not (same_amount and same_date),
            })

        return {"flags": flags}
