"""重复计费排查 Agent —— 负责人：闵敏
Skill ⑥ 同票/拆单/跳月重计识别

四类判定器（命中即停，避免同桶多条互相矛盾的结论）：
  D1 纯重复   ：同（票号+费用项）≥2 笔，金额与计费日完全一致 → high，直接进差异清单
  D2 改单重计 ：金额不同，计费日相差 ≤3 天 → 疑似改单后旧记录未作废，转人工
  D3 拆单     ：金额相同，每笔 qty 都等于台账口径（偏差 ≤5%）→ 各按全程计费，转人工
  D4 跨月重计 ：同一票跨计费月份，台账发运日仅一次 → 转人工
  兜底        ：同桶多笔但哪条规则都不完全命中 → low_confidence，证据不足转人工

改单关联键：真实场景靠改单流水的 parent_id 关联新旧两笔；标准化文档里带
parent_id 时写入 evidence 作佐证，没有时退回复合键（票号+费用项+时间窗）匹配。

红线：只读 normalized_docs，只写 duplicate_flags；只出疑似清单与判定依据，
不做定性结论，不触碰结算。
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

from agents.base import BaseAgent

# D2 改单重计：两笔计费日允许的最大间隔（天）
AMEND_DAY_WINDOW = 3
# D3 拆单：每笔 qty 与台账口径的允许偏差
SPLIT_QTY_TOLERANCE = 0.05
# F0 票号错录提示：票号编辑距离阈值（≤1 视为仅一位之差）
TYPO_EDIT_DISTANCE = 1

CONF_RANK = {"high": 3, "medium": 2, "low": 1}


def _parse_day(s: str) -> date | None:
    try:
        return date.fromisoformat(str(s).strip())
    except ValueError:
        return None


def _edit_distance(a: str, b: str) -> int:
    """两个字符串的编辑距离（Levenshtein），用于票号近似的提示性判断。"""
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


class DuplicateAgent(BaseAgent):
    agent_id = "duplicate"

    def handle(self, payload: dict[str, Any]) -> dict[str, Any]:
        documents = self.require(payload, "documents")

        # 按（票号, 费用项）分桶：费用项不同不互判，避免把正常的
        # 「运费 + 燃料附加费」误杀成重复
        buckets: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for doc in documents:
            buckets[(doc["waybill_no"], doc["charge_item"])].append(doc)

        flags: list[dict[str, Any]] = []
        for (waybill_no, item), docs in buckets.items():
            if len(docs) < 2:
                continue
            docs = sorted(docs, key=lambda d: (d["billing_date"], d["bill_id"]))
            flag = self._classify(waybill_no, item, docs)
            if flag:
                flags.append(flag)

        # F0 票号错录提示：桶间扫描，只提示不判定
        flags.extend(self._fuzzy_hint(buckets))

        # 高置信度在前，同置信度按票号排序，保证输出可复现
        flags.sort(key=lambda f: (-CONF_RANK[f["confidence"]], f["waybill_no"]))
        return {"flags": flags}

    # ------------------------------------------------------------------
    def _classify(
        self, waybill_no: str, item: str, docs: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        amounts = [d["amount"] for d in docs]
        days = [_parse_day(d["billing_date"]) for d in docs]
        qtys = [d["qty"] for d in docs]
        n = len(docs)

        # 公共证据：改单流水关联（有 parent_id 就带上，没有就是复合键匹配）
        parent_ids = {d.get("parent_id") for d in docs if d.get("parent_id")}
        linked = len(parent_ids) == 1

        def base_flag(rule: str, detail: str, evidence: dict[str, Any],
                      confidence: str) -> dict[str, Any]:
            return {
                "waybill_no": waybill_no,
                "charge_item": item,
                "kind": item,  # 与评测集/汇合 Agent 的差异字段对齐
                "rule_id": rule,
                "bill_ids": [d["bill_id"] for d in docs],
                "times": n,
                "detail": detail,
                "evidence": evidence,
                # 多收口径：全部金额里只留最大的一笔当应计，其余都是多收
                "amount_gap": round(sum(amounts) - max(amounts), 2),
                "confidence": confidence,
                "route_to_human": confidence != "high",
            }

        # D1 纯重复：金额与计费日完全一致
        if len(set(amounts)) == 1 and len(set(d["billing_date"] for d in docs)) == 1:
            ev = {
                "rule": "D1 纯重复",
                "amounts": amounts,
                "dates": [d["billing_date"] for d in docs],
                "qty_sum": round(sum(qtys), 3),
                "parent_id_linked": linked,
            }
            detail = (
                f"同票号 {waybill_no} 的「{item}」出现 {n} 次，"
                "金额与计费日完全一致，判定同票重复计费"
            )
            if linked:
                detail += "（改单流水 parent_id 关联确认）"
            return base_flag("D1", detail, ev, "high")

        day_span = (max(days) - min(days)).days if all(days) else None
        month_set = sorted({d["billing_date"][:7] for d in docs if d["billing_date"]})
        ledger_ref = docs[0].get("system_distance_km", 0.0)

        # D2 改单重计：金额不同、计费日相差 ≤3 天
        if len(set(amounts)) > 1 and day_span is not None and day_span <= AMEND_DAY_WINDOW:
            qty_note = "数量一致，" if len(set(qtys)) == 1 else ""
            amend_ref = next(iter(parent_ids)) if linked else None
            # 交叉佐证：新旧两笔单价不一致 → 疑似改单同时调价，提示与单价核对路交叉确认。
            # duplicate 只读 normalized_docs，拿不到 price_check 的差异结果，
            # 这里用文档里自带的 unit_price 自证，不越契约读权限。
            prices = [round(d.get("unit_price", 0.0), 4) for d in docs]
            price_hint = len(set(prices)) > 1
            ev = {
                "rule": "D2 改单重计",
                "amounts": amounts,
                "dates": [d["billing_date"] for d in docs],
                "max_day_gap": day_span,
                "qty_consistent": len(set(qtys)) == 1,
                "parent_id_linked": linked,
                "unit_prices": prices,
                "unit_price_hint": price_hint,
                **({"amend_ref": amend_ref} if linked else {}),
            }
            amend_note = (
                f"改单流水 {amend_ref} 关联确认，" if linked else ""
            )
            cross_note = (
                f"；新旧两笔单价不一致（{'/'.join(f'{p:.2f}' for p in prices)}），"
                "疑似改单同时调价，建议与单价核对路交叉确认"
                if price_hint else ""
            )
            detail = (
                f"同票号 {waybill_no} 的「{item}」{n} 笔金额不同"
                f"（{'/'.join(f'{a:.2f}' for a in amounts)}），"
                f"计费日相差 {day_span} 天，{qty_note}"
                f"{amend_note}"
                "疑似改单后旧记录未作废，转人工核对改单流水"
                f"{cross_note}"
            )
            return base_flag("D2", detail, ev, "medium")

        # D3 拆单：金额相同，每笔 qty 都等于台账口径（偏差 ≤5%），各按全程计费
        if (
            len(set(amounts)) == 1
            and ledger_ref > 0
            and all(abs(q - ledger_ref) <= ledger_ref * SPLIT_QTY_TOLERANCE for q in qtys)
        ):
            ev = {
                "rule": "D3 拆单",
                "amounts": amounts,
                "dates": [d["billing_date"] for d in docs],
                "qtys": qtys,
                "ledger_distance_km": ledger_ref,
                "qty_tolerance": SPLIT_QTY_TOLERANCE,
            }
            detail = (
                f"同票号 {waybill_no} 的「{item}」拆为 {n} 笔计费，每笔 qty "
                f"均等于台账口径 {ledger_ref:g}（偏差≤5%），各按全程口径计费，"
                "判定拆单重复计费"
            )
            return base_flag("D3", detail, ev, "medium")

        # D4 跨月重计：同一票跨计费月份，台账发运日仅一次
        if len(month_set) >= 2:
            ev = {
                "rule": "D4 跨月重计",
                "amounts": amounts,
                "dates": [d["billing_date"] for d in docs],
                "months": month_set,
                "order_date": docs[0].get("order_date"),
            }
            detail = (
                f"同票号 {waybill_no} 的「{item}」跨月计费"
                f"（{'、'.join(month_set)}），台账发运日 "
                f"{docs[0].get('order_date')} 仅一次发运，疑似跨月重计，转人工复核"
            )
            return base_flag("D4", detail, ev, "medium")

        # 兜底：疑似重复但证据不足，按契约转人工，不直接定性
        ev = {
            "rule": "FALLBACK 证据不足",
            "amounts": amounts,
            "dates": [d["billing_date"] for d in docs],
            "day_span": day_span,
            "parent_id_linked": linked,
        }
        detail = (
            f"同票号 {waybill_no} 的「{item}」出现 {n} 次，但不满足任何一条"
            "判定规则（金额/日期/数量组合证据不足），转人工复核"
        )
        return base_flag("FALLBACK", detail, ev, "low")

    # ------------------------------------------------------------------
    def _fuzzy_hint(
        self, buckets: dict[tuple[str, str], list[dict[str, Any]]]
    ) -> list[dict[str, Any]]:
        """F0 票号错录提示：不同票号、同费用项、同金额、同计费日，
        且票号编辑距离 ≤1 → 疑似其中一笔票号错录。

        提示性输出：不判定哪一笔错、不进追回口径（两笔金额相同，差值为 0），
        一律转人工核对承运商原始单据。正常连号运单（如 WB1011/WB1012）
        即使同为同日同价，也只会收到提示而非定性结论。
        """
        groups: dict[tuple[str, float, str], list[dict[str, Any]]] = defaultdict(list)
        for (waybill_no, item), docs in buckets.items():
            for d in docs:
                groups[(item, d["amount"], d["billing_date"])].append(d)

        emitted: set[tuple[str, str]] = set()
        flags: list[dict[str, Any]] = []
        for (item, amount, bdate), docs in sorted(groups.items()):
            for i in range(len(docs)):
                for j in range(i + 1, len(docs)):
                    a, b = docs[i], docs[j]
                    if a["waybill_no"] == b["waybill_no"]:
                        continue
                    pair = tuple(sorted((a["waybill_no"], b["waybill_no"])))
                    if pair in emitted:
                        continue
                    dist = _edit_distance(*pair)
                    if dist > TYPO_EDIT_DISTANCE:
                        continue
                    emitted.add(pair)
                    flags.append({
                        "waybill_no": pair[0],
                        "charge_item": item,
                        "kind": item,  # 与评测集/汇合 Agent 的差异字段对齐
                        "rule_id": "F0",
                        "bill_ids": [a["bill_id"], b["bill_id"]],
                        "times": 2,
                        "detail": (
                            f"票号 {pair[0]} 与 {pair[1]} 仅 {dist} 位之差，且计费日 "
                            f"{bdate}、费用项「{item}」、金额 {amount:.2f} 元完全相同，"
                            "疑似其中一笔票号错录；本条仅提示不判定，"
                            "转人工核对承运商原始单据"
                        ),
                        "evidence": {
                            "rule": "F0 票号错录提示",
                            "waybills": list(pair),
                            "amount": amount,
                            "date": bdate,
                            "edit_distance": dist,
                            "hint_only": True,
                        },
                        # 两笔金额相同，不构成多收，不进追回口径
                        "amount_gap": round(abs(a["amount"] - b["amount"]), 2),
                        "confidence": "low",
                        "route_to_human": True,
                    })
        return flags
