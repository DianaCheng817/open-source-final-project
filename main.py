"""第 11 组 · 运费对账与争议处理（CASE 06 · 并行扇出）

组长（成御萌）交付物：编排底座 + 治理与可观测性。
运行：python main.py
"""

from __future__ import annotations

import json
from pathlib import Path

from agents.duplicate import DuplicateAgent
from agents.intake import IntakeAgent
from agents.measurement import MeasurementAgent
from agents.merge import MergeAgent
from agents.price_check import PriceCheckAgent
from core.contract import CONTRACTS, validate_all
from core.runner import Orchestrator

OUT = Path(__file__).resolve().parent / "out"


def main() -> None:
    OUT.mkdir(exist_ok=True)

    # ① 契约自检：有问题的契约直接把问题打出来，不许带病上线
    problems = validate_all()
    print("=" * 62)
    print("契约自检")
    print("=" * 62)
    if problems:
        for p in problems:
            print("  ×", p)
        raise SystemExit("契约不合规，拒绕启动")
    print(f"  ✓ {len(CONTRACTS)} 份委托契约全部合规")

    orchestrator = Orchestrator({
        "intake": IntakeAgent(),
        "price_check": PriceCheckAgent(),
        "measurement": MeasurementAgent(),
        "duplicate": DuplicateAgent(),
        "merge": MergeAgent(),
    })

    payload = {"batch_id": "2026-12-承运商月结", "documents": []}

    # ② 第一次跑
    result = orchestrator.run(payload)
    # ③ 第二次跑同一批，验证幂等
    again = orchestrator.run(payload)

    print("\n" + "=" * 62)
    print("执行结果")
    print("=" * 62)
    print(f"  run_id        : {result.run_id}")
    print(f"  status        : {result.status}")
    print(f"  差异条数      : {len(result.diffs)}")
    print(f"  可追回金额    : {result.draft.get('recoverable_amount')} 元")
    print(f"  转人工条数    : {len(result.human_queue)}")
    print(f"  幂等复跑      : {'命中缓存，未重复执行' if again.idempotent_hit else '未命中'}")

    print("\n" + "=" * 62)
    print("差异清单（按证据强弱排序）")
    print("=" * 62)
    for i, d in enumerate(result.diffs, 1):
        gap = d.get("amount_gap")
        head = f"{i:>2}. [{d['source']}] {d.get('waybill_no', d.get('bill_id', ''))}｜{d.get('kind', d.get('charge_item', ''))}"
        print(head)
        print(f"      {d.get('detail', '')}")
        if gap is not None:
            print(f"      涉及金额：{gap:+.2f} 元｜去向：{d.get('disposition')}")
        else:
            print(f"      去向：{d.get('disposition')}")

    print("\n" + "=" * 62)
    print("转人工队列")
    print("=" * 62)
    for q in result.human_queue:
        key = q.get("bill_id") or q.get("waybill_no")
        print(f"  - {key}｜{q['reason']}（来自 {q['source']}）")

    print("\n" + "=" * 62)
    print("执行图（每步的 input / output / decision / 责任人）")
    print("=" * 62)
    for s in result.graph.steps:
        print(f"  {s.seq}. {s.agent_id:<12} {s.owner:<4} {s.status:<9} {s.duration_ms:>4}ms  {s.decision}")

    print("\n" + "=" * 62)
    print("护栏")
    print("=" * 62)
    for decision in result.guardrail.log:
        mark = "✓" if decision.allowed else "×"
        print(f"  {mark} {decision.rule:<18} {decision.reason}")

    # ④ 落盘：给答辩用的两样东西
    (OUT / "execution_graph.json").write_text(result.graph.to_json(), encoding="utf-8")
    (OUT / "execution_graph.mmd").write_text(result.graph.to_mermaid(), encoding="utf-8")
    (OUT / "draft_settlement.json").write_text(
        json.dumps({"draft": result.draft, "human_queue": result.human_queue}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\n已写出：out/execution_graph.json、out/execution_graph.mmd、out/draft_settlement.json")


if __name__ == "__main__":
    main()
