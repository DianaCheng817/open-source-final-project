"""汇合与结算建议 Agent —— 负责人：高嘉忆

职责：汇总四路结论，裁决互相冲突的判定，按证据强弱排序，出结算建议草稿。
TODO(高嘉忆)：冲突裁决目前按「证据等级 + 金额」两维排序，可再加人工反馈回流。
"""

from __future__ import annotations

from typing import Any

from agents.base import BaseAgent

# 证据强弱：高 > 中 > 低
CONF_RANK = {"high": 3, "medium": 2, "low": 1}


class MergeAgent(BaseAgent):
    agent_id = "merge"

    def handle(self, payload: dict[str, Any]) -> dict[str, Any]:
        price = payload.get("price_diffs", [])
        measure = payload.get("measurement_diffs", [])
        dupes = payload.get("duplicate_flags", [])
        dirty = payload.get("dirty_list", [])

        diffs: list[dict[str, Any]] = []
        human_queue: list[dict[str, Any]] = []

        # 一路：单价/金额差异
        for d in price:
            item = dict(d)
            item["source"] = "price_check"
            item["disposition"] = "reject_bill_line" if d["verdict"] == "diff" else "route_to_human"
            if d.get("route_to_human"):
                human_queue.append({"bill_id": d["bill_id"], "reason": d["detail"], "source": "price_check"})
            diffs.append(item)

        # 二路：计量口径差异
        for d in measure:
            item = dict(d)
            item["source"] = "measurement"
            # 冲突裁决：单价那边已经判过同一张单，计量这边降级为待核
            if any(x["bill_id"] == d["bill_id"] and x["source"] == "price_check" for x in diffs):
                item["disposition"] = "route_to_human"
                item["conflict_note"] = "同单已存在单价差异，金额以单价口径为准，计量差异仅作佐证"
                human_queue.append({"bill_id": d["bill_id"], "reason": item["conflict_note"], "source": "measurement"})
            else:
                item["disposition"] = "reject_bill_line" if not d.get("route_to_human") else "route_to_human"
                if d.get("route_to_human"):
                    human_queue.append({"bill_id": d["bill_id"], "reason": d["detail"], "source": "measurement"})
            diffs.append(item)

        # 三路：重复计费
        for f in dupes:
            item = dict(f)
            item["source"] = "duplicate"
            item["disposition"] = "reject_duplicate" if f["confidence"] == "high" else "route_to_human"
            if f.get("route_to_human"):
                human_queue.append({"waybill_no": f["waybill_no"], "reason": f["detail"], "source": "duplicate"})
            diffs.append(item)

        # 四路：脏数据
        for d in dirty:
            human_queue.append({"bill_id": d["bill_id"], "reason": "；".join(d["problems"]), "source": "intake"})

        # 按证据强弱 + 金额绝对值排序
        diffs.sort(key=lambda x: (CONF_RANK.get(x.get("confidence", "low"), 1), abs(x.get("amount_gap", 0) or 0)), reverse=True)

        recoverable = round(sum(d["amount_gap"] for d in diffs
                                if d.get("amount_gap") and d.get("disposition", "").startswith("reject")), 2)

        draft = {
            "status": "DRAFT",
            "note": "本文件为结算建议草稿，未确认、未发送承运商；请人工复核后另行处理",
            "batch_id": payload.get("batch_id"),
            "diff_count": len(diffs),
            "recoverable_amount": recoverable,
            "human_queue_size": len(human_queue),
            "diffs": diffs,
        }
        return {"draft": draft, "human_queue": human_queue}
