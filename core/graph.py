"""执行图：每一步的输入、输出、决定、责任人，都要留痕。

这是「可观测性」那块的落点：出问题时不是问"谁干的"，而是查图。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds")


@dataclass
class Step:
    """执行图上的一个节点。"""

    seq: int
    agent_id: str
    owner: str                  # 责任人（契约里带的，不是猜的）
    status: str                 # OK / FAILED / TIMEOUT / ESCALATED / SKIPPED
    started_at: str
    finished_at: str
    duration_ms: int
    input_summary: dict[str, Any]    # 输入摘要（不存原始大对象，存指纹与计数）
    output_summary: dict[str, Any]   # 输出摘要
    decision: str                    # 这一步做了什么决定
    reason: str                      # 为什么这么决定
    attempts: int = 1
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ExecutionGraph:
    """一次 run 的完整执行图。"""

    run_id: str
    started_at: str = field(default_factory=_now)
    steps: list[Step] = field(default_factory=list)
    finished_at: str | None = None

    # ------------------------------------------------------------ 记录

    def add(
        self,
        *,
        agent_id: str,
        owner: str,
        status: str,
        started_at: str,
        duration_ms: int,
        input_summary: dict[str, Any],
        output_summary: dict[str, Any],
        decision: str,
        reason: str,
        attempts: int = 1,
        error: str | None = None,
    ) -> Step:
        step = Step(
            seq=len(self.steps) + 1,
            agent_id=agent_id,
            owner=owner,
            status=status,
            started_at=started_at,
            finished_at=_now(),
            duration_ms=duration_ms,
            input_summary=input_summary,
            output_summary=output_summary,
            decision=decision,
            reason=reason,
            attempts=attempts,
            error=error,
        )
        self.steps.append(step)
        return step

    def close(self) -> None:
        self.finished_at = _now()

    # ------------------------------------------------------------ 导出

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "step_count": len(self.steps),
            "steps": [s.as_dict() for s in self.steps],
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    def to_mermaid(self) -> str:
        """给答辩 PPT 直接用：谁在什么状态下做了什么。"""
        lines = ["flowchart TD"]
        for step in self.steps:
            label = f"{step.seq}. {step.agent_id}<br/>{step.owner}<br/>{step.status}"
            lines.append(f'    n{step.seq}["{label}"]')
        by_agent = {step.agent_id: step for step in self.steps}
        parallel_ids = ("price_check", "measurement", "duplicate")
        if "intake" in by_agent and "merge" in by_agent:
            intake = by_agent["intake"]
            merge = by_agent["merge"]
            for agent_id in parallel_ids:
                step = by_agent.get(agent_id)
                if step is not None:
                    lines.append(f"    n{intake.seq} --> n{step.seq}")
                    lines.append(f"    n{step.seq} --> n{merge.seq}")
            leftovers = [
                step for step in self.steps
                if step.agent_id not in {"intake", "merge", *parallel_ids}
            ]
            for prev, cur in zip(leftovers, leftovers[1:]):
                lines.append(f"    n{prev.seq} --> n{cur.seq}")
        else:
            for prev, cur in zip(self.steps, self.steps[1:]):
                lines.append(f"    n{prev.seq} --> n{cur.seq}")
        return "\n".join(lines)

    def failed_steps(self) -> list[Step]:
        return [s for s in self.steps if s.status in {"FAILED", "TIMEOUT", "ESCALATED"}]
