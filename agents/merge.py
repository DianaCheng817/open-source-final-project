"""汇合与结算建议 Agent —— 负责人：高嘉忆（GitHub: gaojiayi0625）｜本人账号单独提交
Skill ⑤ 冲突裁决与草稿生成
点名册验收对照：四路汇总与证据排序、同单去重防重复累计金额、
                同运单疑点关联、结算草稿与人工复核清单、不直接出具结算单

职责：汇总四路结论（单价、计量、重复计费、脏数据），裁决互相冲突的判定，
按证据强弱排序，生成带依据的结算建议草稿和人工复核队列。

裁决原则：
  1. 证据优先：high > medium > low；同等级按来源硬证据排序
     price_check（报价表锁价）> measurement（台账里程/重量）> duplicate（时间窗推断）。
  2. 同单不双计：同一张账单若被多路判出多个可采纳差异，只保留证据最强的一条
     计入 recoverable_amount，其余降级为佐证并转人工，避免重复主张同一笔金额。
  3. 口径不同不互相否定：同运单的「单价」与「里程」是不同口径，建立关联说明，
     提示复核员合并核定，而不是简单宣称「以单价口径为准」。
  4. 直接矛盾不硬裁：同单同口径出现金额方向相反且证据同级的结论时，
     整批转人工，不给出可采纳金额。
  5. 只出草稿：不自动结算、不开票、不改台账、不联系承运商；人工反馈可回流，
     但反馈只能收紧为转人工或确认高置信度结论，不能绕过人工升级低置信度。

红线：只写 draft_settlement 与 human_queue，所有对外动作由人工确认。
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from typing import Any

from agents.base import BaseAgent
from core.governance import FORBIDDEN_ACTIONS, FORBIDDEN_PHRASES
from core.runner import DataError, PolicyError

# 证据强弱：高 > 中 > 低
CONF_RANK = {"high": 3, "medium": 2, "low": 1}

# 同等证据下的来源优先级：报价表硬证据 > 台账口径 > 时间窗/数量推断 > 脏数据
SOURCE_RANK = {"price_check": 3, "measurement": 2, "duplicate": 1, "intake": 0}

# 有明确证据、可作为建议草稿主张的去向
ACTIONABLE_DISPOSITIONS = {"reject_bill_line", "reject_duplicate"}

# 四路输入名（供输入校验与摘要使用）
INPUT_KEYS = ("price_diffs", "measurement_diffs", "duplicate_flags", "dirty_list")


def _num(value: Any) -> float | None:
    """把金额差转成 float；布尔/非数字/NaN/Inf 一律视为缺失，不猜。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(result):
        return None
    return round(result, 2)


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _row_key(row: dict[str, Any]) -> str:
    """稳定排序键，保证同分的情况下输出顺序可复现。"""
    return "|".join([
        _text(row.get("source")),
        _text(row.get("bill_id")),
        _text(row.get("waybill_no")),
        _text(row.get("kind")),
    ])


def _group_key(row: dict[str, Any]) -> str:
    """同单归组键：优先账单号，缺账单号时退到运单号。"""
    bill_id = _text(row.get("bill_id"))
    if bill_id:
        return f"bill:{bill_id}"
    wb = _text(row.get("waybill_no"))
    return f"waybill:{wb}" if wb else ""


class MergeAgent(BaseAgent):
    agent_id = "merge"

    # ------------------------------------------------------------ 入口

    def handle(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise DataError("汇合输入必须是字典")
        if not any(key in payload for key in INPUT_KEYS):
            raise DataError("缺少四路汇合输入（price_diffs / measurement_diffs / duplicate_flags / dirty_list）")

        self._check_policy(payload)
        rows = self._collect_rows(payload)

        adjudications: list[dict[str, Any]] = []
        unresolved = self._adjudicate(rows, adjudications)
        feedback_log = self._apply_feedback(rows, payload.get("human_feedback"), adjudications)
        # 反馈可把某条升级为可采纳；反馈后再守一次「同单只计一条」，防止绕过去重
        self._enforce_single_actionable(rows, adjudications)

        # 契约 on_failure：两路结论直接矛盾且无法裁决时，整批转人工，不硬凑金额
        if unresolved:
            for row in rows:
                row["disposition"] = "route_to_human"
                row["route_to_human"] = True
                row["conflict_note"] = (
                    row.get("conflict_note", "")
                    + "；同批存在无法裁决的同口径矛盾，整批转人工"
                ).strip("；")
            adjudications.append({
                "type": "UNRESOLVED_BATCH",
                "rule": "直接矛盾且无法裁决 → 整批转人工",
                "conflicts": unresolved,
            })

        # 脏数据不参与金额计算，直接进入人工队列
        dirty_rows = [r for r in rows if r["source"] == "intake"]
        diffs = [r for r in rows if r["source"] != "intake"]
        # 先按稳定键升序，再按证据主序降序：同分按 bill_id 升序，结果可复现
        diffs.sort(key=_row_key)
        diffs.sort(key=self._sort_key, reverse=True)

        human_queue = self._build_human_queue(diffs + dirty_rows)
        draft = self._build_draft(payload, diffs, human_queue, adjudications, feedback_log, bool(unresolved))

        return {"draft": draft, "human_queue": human_queue}

    # ------------------------------------------------------------ 输入归一

    def _collect_rows(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        """把四路异构输出归一成同一套字段，缺字段不崩、不猜。"""
        rows: list[dict[str, Any]] = []

        for key in INPUT_KEYS:
            items = payload.get(key)
            if items is None:
                continue
            if not isinstance(items, list):
                raise DataError(f"汇合输入 {key} 必须是列表")
            for item in items:
                if not isinstance(item, dict):
                    raise DataError(f"汇合输入 {key} 中存在非字典项，无法裁决")
                if key == "dirty_list":
                    rows.append(self._from_dirty(item))
                elif key == "duplicate_flags":
                    rows.append(self._from_duplicate(item))
                else:
                    rows.append(self._from_diff(item, "price_check" if key == "price_diffs" else "measurement"))

        return rows

    @staticmethod
    def _base_row(item: dict[str, Any], source: str, kind: Any) -> dict[str, Any]:
        return {
            "source": source,
            "bill_id": _text(item.get("bill_id")),
            "waybill_no": _text(item.get("waybill_no")),
            "kind": _text(kind),
            "detail": _text(item.get("detail")),
            "confidence": _text(item.get("confidence")) or "low",
            "amount_gap": _num(item.get("amount_gap")),
            "route_to_human": bool(item.get("route_to_human", False)),
            "rule_id": _text(item.get("rule_id")),
            "disposition": "route_to_human",
            "linked_sources": [],
        }

    def _from_diff(self, item: dict[str, Any], source: str) -> dict[str, Any]:
        row = self._base_row(item, source, item.get("kind"))
        verdict = _text(item.get("verdict")) or "diff"
        gap = row["amount_gap"]

        if source == "price_check":
            if verdict == "no_rule":
                row["route_to_human"] = True
            elif verdict == "diff" and gap is not None and gap > 0 and not row["route_to_human"]:
                row["disposition"] = "reject_bill_line"
            else:
                # 少收/无金额差/结论非 diff：不自动主张追回，交人工判断补收或改单
                row["route_to_human"] = True
                if gap is not None and gap < 0:
                    row["detail"] = (row["detail"] + "；账单金额低于应计，需人工确认是否补收或调整").strip("；")
        else:
            if gap is not None and gap > 0 and not row["route_to_human"]:
                row["disposition"] = "reject_bill_line"
            else:
                row["route_to_human"] = True
                if gap is not None and gap < 0:
                    row["detail"] = (row["detail"] + "；账单口径低于台账口径，需人工确认").strip("；")
        return row

    def _from_duplicate(self, item: dict[str, Any]) -> dict[str, Any]:
        row = self._base_row(item, "duplicate", item.get("kind") or item.get("charge_item"))
        row["bill_ids"] = [str(b) for b in (item.get("bill_ids") or []) if b]
        if item.get("evidence") is not None:
            row["evidence"] = item["evidence"]
        high_conf = row["confidence"] == "high" and not row["route_to_human"]
        if high_conf and row["amount_gap"] is not None and row["amount_gap"] > 0:
            row["disposition"] = "reject_duplicate"
        else:
            row["route_to_human"] = True
        return row

    @staticmethod
    def _from_dirty(item: dict[str, Any]) -> dict[str, Any]:
        problems = item.get("problems")
        if isinstance(problems, list):
            reason = "；".join(_text(p) for p in problems if _text(p))
        else:
            reason = _text(problems or item.get("detail") or item.get("reason") or "脏数据待核")
        row = {
            "source": "intake",
            "bill_id": _text(item.get("bill_id")),
            "waybill_no": _text(item.get("waybill_no")),
            "kind": "脏数据",
            "detail": reason,
            "confidence": "low",
            "amount_gap": None,
            "route_to_human": True,
            "rule_id": "",
            "disposition": "route_to_human",
            "linked_sources": [],
        }
        return row

    @staticmethod
    def _check_policy(payload: dict[str, Any]) -> None:
        """上游四路结论与人工反馈若夹带红线动作或越权表述，直接拒绕，不进入草稿。"""
        for key in (*INPUT_KEYS, "human_feedback"):
            items = payload.get(key)
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                for field in ("action", "next_action", "disposition", "decision"):
                    val = _text(item.get(field))
                    if val in FORBIDDEN_ACTIONS:
                        raise PolicyError(f"汇合输入 {key} 含红线动作「{val}」，拒绝生成草稿")
                text = json.dumps(item, ensure_ascii=False, default=str)
                for phrase in FORBIDDEN_PHRASES:
                    if phrase in text:
                        raise PolicyError(f"汇合输入 {key} 含越权表述「{phrase}」，拒绝生成草稿")

    # ------------------------------------------------------------ 冲突裁决

    def _adjudicate(
        self,
        rows: list[dict[str, Any]],
        adjudications: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """按账单归组做冲突裁决，返回无法裁决的同口径矛盾列表。"""
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        by_waybill: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            key = _group_key(row)
            if key:
                groups[key].append(row)
            if row["waybill_no"]:
                by_waybill[row["waybill_no"]].append(row)

        unresolved: list[dict[str, Any]] = []
        for key, group in groups.items():
            # ① 同单同口径的相反结论：证据同级则无法裁决，整批转人工
            by_kind: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for row in group:
                if row["amount_gap"] is not None and row["kind"]:
                    by_kind[row["kind"]].append(row)
            for kind, items in by_kind.items():
                pos = [r for r in items if r["amount_gap"] > 0]
                neg = [r for r in items if r["amount_gap"] < 0]
                if pos and neg:
                    left, right = pos[0], neg[0]
                    if CONF_RANK.get(left["confidence"], 1) == CONF_RANK.get(right["confidence"], 1):
                        unresolved.append({
                            "key": key, "kind": kind,
                            "sources": sorted({left["source"], right["source"]}),
                            "amount_gaps": [left["amount_gap"], right["amount_gap"]],
                            "reason": "同单同口径金额方向相反且证据等级相同，无法裁决",
                        })

            # ② 同单多路并存：建立关联说明（不同口径不互相否定；脏数据不参与口径关联，保留原始异常原因）
            sources = sorted({r["source"] for r in group if r["source"] != "intake"})
            if len(sources) > 1:
                for row in group:
                    if row["source"] == "intake":
                        continue
                    others = [s for s in sources if s != row["source"]]
                    row["linked_sources"] = others
                    note = "同单存在 " + "/".join(others) + " 路结论，复核时合并核定，避免重复主张"
                    row["conflict_note"] = (row.get("conflict_note", "") + "；" + note).strip("；")
                adjudications.append({
                    "type": "CROSS_SOURCE_LINK",
                    "rule": "同单不同口径互不否定，建立关联并防止重复计金额",
                    "key": key,
                    "sources": sources,
                })

            # ③ 同单多条可采纳差异：只保留证据最强的一条计入可追回金额
            actionable = [r for r in group if r["disposition"] in ACTIONABLE_DISPOSITIONS]
            if len(actionable) > 1:
                actionable.sort(key=_row_key)
                actionable.sort(key=self._evidence_key, reverse=True)
                winner = actionable[0]
                for loser in actionable[1:]:
                    loser["disposition"] = "route_to_human"
                    loser["route_to_human"] = True
                    loser["amount_counted"] = False
                    loser["superseded_by"] = winner["source"] + ":" + winner["kind"]
                    loser["conflict_note"] = (
                        loser.get("conflict_note", "")
                        + f"；同单已由 {winner['source']}/{winner['kind']} 主口径承接金额，"
                          "本条降级为佐证并转人工，不重复计入可追回金额"
                    ).strip("；")
                    adjudications.append({
                        "type": "AMOUNT_DEDUP",
                        "rule": "同单只保留证据最强的一条计入可追回金额，其余降级为佐证",
                        "key": key,
                        "winner": {"source": winner["source"], "kind": winner["kind"],
                                   "confidence": winner["confidence"], "amount_gap": winner["amount_gap"]},
                        "superseded": {"source": loser["source"], "kind": loser["kind"],
                                       "confidence": loser["confidence"], "amount_gap": loser["amount_gap"]},
                    })

        # ④ 跨账单的重复计费与单价结论关联（同一运单、不同 bill_id）
        for wb, items in by_waybill.items():
            sources = sorted({r["source"] for r in items})
            if "duplicate" in sources and len(sources) > 1:
                adjudications.append({
                    "type": "WAYBILL_LINK",
                    "rule": "同运单重复计费与单价/计量结论关联，人工复核时合并核定",
                    "waybill_no": wb,
                    "sources": sources,
                })
        return unresolved

    def _apply_feedback(
        self,
        rows: list[dict[str, Any]],
        feedback: Any,
        adjudications: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """人工反馈回流：允许收紧为转人工，或确认高置信度结论，不放大低置信度权限。"""
        applied: list[dict[str, Any]] = []
        if feedback is None:
            return applied
        if not isinstance(feedback, list):
            raise DataError("human_feedback 必须是列表")

        for item in feedback:
            if not isinstance(item, dict):
                raise DataError("human_feedback 中存在非字典项")
            if not any(_text(item.get(f)) for f in ("bill_id", "waybill_no", "kind", "rule_id", "source")):
                raise DataError("human_feedback 缺少定位字段（bill_id / waybill_no / kind / rule_id / source），拒绝全批套用")
            decision = _text(item.get("decision"))
            if decision not in ("confirm_human", "confirm_action", "override_to_human"):
                raise DataError(f"不支持的人工反馈类型：{decision}")
            matched = [r for r in rows if self._feedback_matches(r, item)]
            for row in matched:
                if decision == "confirm_action":
                    if row["confidence"] != "high" or row["amount_gap"] is None or row["amount_gap"] <= 0:
                        # 低置信度或金额方向不支持采纳，只能继续转人工
                        row["disposition"] = "route_to_human"
                        row["route_to_human"] = True
                    else:
                        row["disposition"] = "reject_duplicate" if row["source"] == "duplicate" else "reject_bill_line"
                        row["route_to_human"] = False
                else:
                    row["disposition"] = "route_to_human"
                    row["route_to_human"] = True
                row["feedback_applied"] = True
                row["feedback_reason"] = _text(item.get("reason")) or "人工反馈回流"
                applied.append({
                    "bill_id": row["bill_id"], "waybill_no": row["waybill_no"],
                    "kind": row["kind"], "source": row["source"],
                    "decision": decision, "reason": row["feedback_reason"],
                    "reviewer": _text(item.get("reviewer")),
                })
                adjudications.append({
                    "type": "HUMAN_FEEDBACK",
                    "rule": "人工反馈回流",
                    "decision": decision,
                    "bill_id": row["bill_id"], "waybill_no": row["waybill_no"],
                    "reason": row["feedback_reason"],
                })
        return applied

    @classmethod
    def _enforce_single_actionable(
        cls,
        rows: list[dict[str, Any]],
        adjudications: list[dict[str, Any]],
    ) -> None:
        """人工反馈可能把同单第二条升级为可采纳；反馈后再次保证同单只计一条。"""
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            key = _group_key(row)
            if key:
                groups[key].append(row)
        for key, group in groups.items():
            actionable = [r for r in group if r["disposition"] in ACTIONABLE_DISPOSITIONS]
            if len(actionable) <= 1:
                continue
            actionable.sort(key=_row_key)
            actionable.sort(key=cls._evidence_key, reverse=True)
            winner = actionable[0]
            for loser in actionable[1:]:
                loser["disposition"] = "route_to_human"
                loser["route_to_human"] = True
                loser["amount_counted"] = False
                loser["superseded_by"] = winner["source"] + ":" + winner["kind"]
                loser["conflict_note"] = (
                    loser.get("conflict_note", "")
                    + f"；人工反馈后同单仍由 {winner['source']}/{winner['kind']} 主口径承接金额，"
                      "本条转人工，不重复计入可追回金额"
                ).strip("；")
                adjudications.append({
                    "type": "AMOUNT_DEDUP",
                    "rule": "人工反馈后同单仍只允许一条主口径计入可追回金额",
                    "key": key,
                    "winner": {"source": winner["source"], "kind": winner["kind"],
                               "confidence": winner["confidence"], "amount_gap": winner["amount_gap"]},
                    "superseded": {"source": loser["source"], "kind": loser["kind"],
                                   "confidence": loser["confidence"], "amount_gap": loser["amount_gap"]},
                })

    @staticmethod
    def _feedback_matches(row: dict[str, Any], feedback: dict[str, Any]) -> bool:
        for field in ("bill_id", "waybill_no", "kind", "rule_id", "source"):
            expected = _text(feedback.get(field))
            if expected and expected != _text(row.get(field)):
                return False
        return True

    # ------------------------------------------------------------ 排序与产出

    @staticmethod
    def _evidence_key(row: dict[str, Any]) -> tuple[int, int, float]:
        return (
            CONF_RANK.get(row["confidence"], 1),
            SOURCE_RANK.get(row["source"], 0),
            abs(row["amount_gap"] or 0),
        )

    @classmethod
    def _sort_key(cls, row: dict[str, Any]) -> tuple[int, int, int, float]:
        return (
            CONF_RANK.get(row["confidence"], 1),
            1 if row["disposition"] in ACTIONABLE_DISPOSITIONS else 0,
            SOURCE_RANK.get(row["source"], 0),
            abs(row["amount_gap"] or 0),
        )

    def _build_human_queue(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        queue: list[dict[str, Any]] = []
        for row in rows:
            if row["disposition"] != "route_to_human" and not row["route_to_human"]:
                continue
            reason = row.get("conflict_note") or row["detail"] or "需人工复核"
            queue.append({
                "bill_id": row["bill_id"],
                "waybill_no": row["waybill_no"],
                "kind": row["kind"],
                "source": row["source"],
                "reason": reason,
                "amount_gap": row["amount_gap"],
                "confidence": row["confidence"],
                "disposition": "route_to_human",
                "priority": "high" if CONF_RANK.get(row["confidence"], 1) >= 3 else "normal",
            })
        return queue

    def _build_draft(
        self,
        payload: dict[str, Any],
        diffs: list[dict[str, Any]],
        human_queue: list[dict[str, Any]],
        adjudications: list[dict[str, Any]],
        feedback_log: list[dict[str, Any]],
        human_review_required: bool,
    ) -> dict[str, Any]:
        recoverable = round(sum(
            d["amount_gap"] for d in diffs
            if d["amount_gap"] is not None
            and d["amount_gap"] > 0
            and d["disposition"] in ACTIONABLE_DISPOSITIONS
        ), 2)
        undercharge = round(sum(
            abs(d["amount_gap"]) for d in diffs
            if d["amount_gap"] is not None and d["amount_gap"] < 0
        ), 2)

        note = "本文件为结算建议草稿，未确认、未发送承运商；请人工复核后另行处理"
        if human_review_required:
            note += "；本批存在无法裁决的同口径矛盾，已整批转人工，不含可主张金额"

        return {
            "status": "DRAFT",
            "note": note,
            "batch_id": payload.get("batch_id"),
            "diff_count": len(diffs),
            "recoverable_amount": recoverable,
            "suspected_undercharge": undercharge,
            "human_queue_size": len(human_queue),
            "human_review_required": human_review_required,
            "summary": {
                "by_source": dict(Counter(d["source"] for d in diffs)),
                "by_disposition": dict(Counter(d["disposition"] for d in diffs)),
                "by_confidence": dict(Counter(d["confidence"] for d in diffs)),
                "adjudication_count": len(adjudications),
                "feedback_applied_count": len(feedback_log),
            },
            "adjudications": adjudications,
            "human_feedback": feedback_log,
            "diffs": diffs,
        }
