"""委托契约：任何一次交给 Agent 的活儿，必须先把这六件事写清楚。

组长负责本文件。组员新增 Agent 时，只填 CONTRACTS 里自己那一条，不要改数据结构。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


# ---------------------------------------------------------------- 契约本体

@dataclass
class DelegationContract:
    """一次委托的完整约定。六项缺一不可，缺了就不许调度。"""

    agent_id: str                    # 唯一标识
    owner: str                       # 负责人（真人姓名，便于追责）
    goal: str                        # ① 目标：这个 Agent 到底为什么存在
    context: list[str]               # ② 上下文：它可以依赖哪些数据源
    read_scope: list[str]            # ③ 权限-读：能读什么
    write_scope: list[str]           # ③ 权限-写：能写什么（默认只写自己的结果）
    output_schema: dict[str, str]    # ④ 产出格式：字段名 -> 类型说明
    done_criteria: str               # ⑤ 完成判定：什么叫做完了
    on_failure: str                  # ⑥ 失败处理：坏了算谁的、往哪退
    timeout_s: float = 5.0           # 单路超时（秒）
    retries: int = 1                 # 可重试次数

    def validate(self) -> list[str]:
        """返回问题清单，空列表表示契约合规。"""
        problems: list[str] = []

        required_text = {
            "目标": self.goal,
            "完成判定": self.done_criteria,
            "失败处理": self.on_failure,
        }
        for label, text in required_text.items():
            if not text or not text.strip():
                problems.append(f"[{self.agent_id}] 缺少「{label}」")

        if not self.context:
            problems.append(f"[{self.agent_id}] 缺少「上下文」")
        if not self.read_scope:
            problems.append(f"[{self.agent_id}] 缺少「读权限」")
        if not self.write_scope:
            problems.append(f"[{self.agent_id}] 没写「写权限」——只读也要显式声明 []")
        if not self.output_schema:
            problems.append(f"[{self.agent_id}] 缺少「产出格式」")

        # 越权检查：任何 Agent 都不许直接碰对外动作与结算
        forbidden_write = {"settlement", "carrier_outbox", "invoice"}
        illegal = forbidden_write & set(self.write_scope)
        if illegal:
            problems.append(
                f"[{self.agent_id}] 写权限越界：{sorted(illegal)} 属于对外/结算动作，"
                "只能产出草稿，由人工确认"
            )

        if self.timeout_s <= 0:
            problems.append(f"[{self.agent_id}] 超时必须为正数")
        if self.retries < 0:
            problems.append(f"[{self.agent_id}] 重试次数不能为负")

        return problems

    def as_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "owner": self.owner,
            "goal": self.goal,
            "context": self.context,
            "read_scope": self.read_scope,
            "write_scope": self.write_scope,
            "output_schema": self.output_schema,
            "done_criteria": self.done_criteria,
            "on_failure": self.on_failure,
            "timeout_s": self.timeout_s,
            "retries": self.retries,
        }


# ---------------------------------------------------------------- 六人分工

CONTRACTS: dict[str, DelegationContract] = {

    # 组长：编排底座（本文件的作者，也给自己写一份契约）
    "orchestrator": DelegationContract(
        agent_id="orchestrator",
        owner="成御萌",
        goal="把一批对账单据四路扇出给下游 Agent，收集结果并汇合；自己不判断业务对错。",
        context=["data/carrier_bill.csv", "data/waybill_ledger.csv", "各 Agent 的契约"],
        read_scope=["carrier_bill", "agent_contracts", "agent_results"],
        write_scope=["execution_graph", "run_cache"],
        output_schema={"run_id": "str", "results": "dict", "graph": "ExecutionGraph"},
        done_criteria="四路结果齐全（含失败分类），执行图落盘，且最终动作通过护栏",
        on_failure="单路失败按可重试/需人工分流；超过半数失败则整批转人工",
        timeout_s=30.0,
        retries=0,
    ),

    "intake": DelegationContract(
        agent_id="intake",
        owner="蔡征芸",
        goal="把承运商账单、运单台账、报价表统一成同一套字段与单位，挑出脏数据。",
        context=["data/carrier_bill.csv", "data/waybill_ledger.csv", "data/price_book.csv"],
        read_scope=["carrier_bill", "waybill_ledger", "price_book"],
        write_scope=["normalized_docs", "dirty_list"],
        output_schema={"documents": "list[dict]", "dirty": "list[dict]", "stats": "dict", "issues": "list[str]"},
        done_criteria="每张单据要么出现在 documents，要么出现在 dirty，不允许丢单",
        on_failure="字段缺失/单位不明记 dirty 并转人工，不猜",
        timeout_s=5.0,
        retries=1,
    ),

    "price_check": DelegationContract(
        agent_id="price_check",
        owner="藏智慧",
        goal="按运单日期选对应版本报价表，核对单价、燃油附加费、最低收费。",
        context=["data/price_book.csv", "intake 的 documents"],
        read_scope=["price_book", "normalized_docs"],
        write_scope=["price_diffs"],
        output_schema={"diffs": "list[dict]"},
        done_criteria="每张单据的计费行都有 matched / diff / no_rule 三种结论之一",
        on_failure="报价表无覆盖期则标 no_rule 转人工，不套用相邻版本",
        timeout_s=5.0,
        retries=1,
    ),

    "measurement": DelegationContract(
        agent_id="measurement",
        owner="华心怡",
        goal="比对里程与重量两套口径，定位取值冲突。",
        context=["data/waybill_ledger.csv", "intake 的 documents"],
        read_scope=["waybill_ledger", "normalized_docs"],
        write_scope=["measurement_diffs"],
        output_schema={"diffs": "list[dict]"},
        done_criteria="里程与重量各出一份结论，差值附计算过程",
        on_failure="一侧缺值标 insufficient 转人工",
        timeout_s=5.0,
        retries=1,
    ),

    "duplicate": DelegationContract(
        agent_id="duplicate",
        owner="闵敏",
        goal="识别改单前后、拆单、跨月重计造成的重复计费。",
        context=["intake 的 documents"],
        read_scope=["normalized_docs"],
        write_scope=["duplicate_flags"],
        output_schema={"flags": "list[dict]"},
        done_criteria="每条疑似重复都附判定依据（同票号/同费用项/时间窗）",
        on_failure="证据不足标 low_confidence 转人工，不直接定性",
        timeout_s=5.0,
        retries=1,
    ),

    "merge": DelegationContract(
        agent_id="merge",
        owner="高嘉忆",
        goal="汇总四路结论，裁决互相冲突的判定，按证据强弱排序出结算建议草稿。",
        context=["price_diffs", "measurement_diffs", "duplicate_flags", "dirty_list"],
        read_scope=["price_diffs", "measurement_diffs", "duplicate_flags", "dirty_list"],
        write_scope=["draft_settlement", "human_queue"],
        output_schema={"draft": "dict", "human_queue": "list[dict]"},
        done_criteria="每条差异都有去向（采纳/驳回/转人工），草稿标明是草稿",
        on_failure="两路结论直接矛盾且无法裁决时，整体转人工",
        timeout_s=5.0,
        retries=1,
    ),
}

# 扇出顺序：前四个并行，merge 收口
PARALLEL_AGENTS = ["intake"]
PARALLEL_AFTER_INTAKE = ["price_check", "measurement", "duplicate"]
REDUCER_AGENT = "merge"


def validate_all() -> list[str]:
    """全量校验，返回所有问题。"""
    problems: list[str] = []
    for contract in CONTRACTS.values():
        problems.extend(contract.validate())
    return problems
