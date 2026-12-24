"""计量口径核对 Agent —— 负责人：华心怡

职责：比对里程与重量两套口径，定位取值冲突。
TODO(华心怡)：体积重（cube weight）这一路还没接，进位规则要写成可配置表。
"""

from __future__ import annotations

from typing import Any

from agents.base import BaseAgent


class MeasurementAgent(BaseAgent):
    agent_id = "measurement"

    def handle(self, payload: dict[str, Any]) -> dict[str, Any]:
        documents = self.require(payload, "documents")
        diffs: list[dict[str, Any]] = []
        checked = 0
        seen: set[tuple[str, str]] = set()   # 同一票同一口径只报一次（重复单交给 duplicate 处理）

        for doc in documents:
            if doc["charge_item"] != "运费":
                continue
            checked += 1

            # 里程口径
            billed_km = doc["charged_distance_km"]
            sys_km = doc["system_distance_km"]
            if abs(billed_km - sys_km) > 0.5 and (doc["waybill_no"], "里程") not in seen:
                seen.add((doc["waybill_no"], "里程"))
                diffs.append({
                    "bill_id": doc["bill_id"], "waybill_no": doc["waybill_no"],
                    "kind": "里程", "verdict": "diff",
                    "detail": f"账单里程 {billed_km}km，系统里程 {sys_km}km，差 {round(billed_km - sys_km, 1)}km",
                    "amount_gap": round((billed_km - sys_km) * doc["unit_price"], 2),
                    "route_to_human": False, "confidence": "high",
                })

            # 重量口径：实重升为计费重的进位是否合理（0.5t 进位箱）
            actual = doc["actual_weight_t"]
            billable = doc["billable_weight_t"]
            expected = round(actual * 2 + 0.4999) / 2   # 0.5t 向上进位
            if abs(billable - expected) > 1e-6 and (doc["waybill_no"], "重量") not in seen:
                seen.add((doc["waybill_no"], "重量"))
                diffs.append({
                    "bill_id": doc["bill_id"], "waybill_no": doc["waybill_no"],
                    "kind": "重量", "verdict": "diff",
                    "detail": f"实重 {actual}t，按 0.5t 进位应为 {expected}t，台账计费重 {billable}t",
                    "route_to_human": True, "confidence": "medium",
                })

        return {"diffs": diffs, "checked": checked}
