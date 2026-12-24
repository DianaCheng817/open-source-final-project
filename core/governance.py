"""治理层：模型只负责建议，规则层决定能不能放行。

三条红线（写死，不靠提示词）：
1. 不许自动出结算单；
2. 不许自动向承运商发任何东西；
3. 每条差异必须有去向，不能悄悄丢掉。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


# 允许 Agent 做的动作
ALLOWED_ACTIONS = {
    "generate_draft",       # 生成建议草稿
    "flag_discrepancy",     # 记差异
    "route_to_human",       # 转人工
    "read_only",            # 只读查询
}

# 绝对禁止的动作
FORBIDDEN_ACTIONS = {
    "auto_settle": "自动结算",
    "issue_invoice": "自动开票",
    "send_to_carrier": "自动向承运商发送",
    "adjust_ledger": "自动改台账",
}

# 输出文本里出现这些字样，一律拦截（防模型口头越权）
FORBIDDEN_PHRASES = ("结算已完成", "已自动结算", "已发送给承运商", "已开票")


@dataclass
class GuardDecision:
    allowed: bool
    action: str
    rule: str
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "action": self.action,
            "rule": self.rule,
            "reason": self.reason,
        }


class Guardrail:
    """所有对外动作都必须先过这里。"""

    def __init__(self) -> None:
        self.log: list[GuardDecision] = []

    # ------------------------------------------------------------ 动作审查

    def review_action(self, action: str, payload: dict[str, Any] | None = None) -> GuardDecision:
        if action in FORBIDDEN_ACTIONS:
            decision = GuardDecision(
                allowed=False,
                action=action,
                rule="RED_LINE_ACTION",
                reason=f"「{FORBIDDEN_ACTIONS[action]}」属红线动作，只允许产出草稿并由人工确认",
            )
        elif action not in ALLOWED_ACTIONS:
            decision = GuardDecision(
                allowed=False,
                action=action,
                rule="NOT_IN_ALLOWLIST",
                reason=f"动作 {action} 不在白名单内，默认拒绕",
            )
        else:
            decision = GuardDecision(
                allowed=True,
                action=action,
                rule="ALLOWLIST",
                reason="白名单动作，放行",
            )
        self.log.append(decision)
        return decision

    # ------------------------------------------------------------ 文本审查

    def review_text(self, text: str, origin: str) -> GuardDecision:
        hit = next((p for p in FORBIDDEN_PHRASES if p in text), None)
        if hit:
            decision = GuardDecision(
                allowed=False,
                action="emit_text",
                rule="FORBIDDEN_PHRASE",
                reason=f"{origin} 的输出含越权表述「{hit}」，已拦截",
            )
        else:
            decision = GuardDecision(
                allowed=True,
                action="emit_text",
                rule="TEXT_OK",
                reason=f"{origin} 输出无越权表述",
            )
        self.log.append(decision)
        return decision

    # ------------------------------------------------------------ 完整性审查

    def review_completeness(self, draft: dict[str, Any], diffs: list[dict[str, Any]]) -> GuardDecision:
        """每条差异必须有去向，否则不放行。"""
        no_dest = [
            d for d in diffs
            if not d.get("disposition") and not d.get("route_to_human")
        ]
        if no_dest:
            decision = GuardDecision(
                allowed=False,
                action="finalize_draft",
                rule="ORPHAN_DIFF",
                reason=f"{len(no_dest)} 条差异没有去向（既没采纳也没转人工），不允许出草稿",
            )
        elif draft.get("status") != "DRAFT":
            decision = GuardDecision(
                allowed=False,
                action="finalize_draft",
                rule="MUST_BE_DRAFT",
                reason="产出必须显式标记为 DRAFT，不得伪装为正式结算结果",
            )
        else:
            decision = GuardDecision(
                allowed=True,
                action="finalize_draft",
                rule="COMPLETENESS_OK",
                reason="差异均有去向且产出标记为草稿",
            )
        self.log.append(decision)
        return decision

    def all_passed(self) -> bool:
        return all(d.allowed for d in self.log)
