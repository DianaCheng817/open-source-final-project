"""编排底座：扇出、超时、重试、幂等、汇合、兜底。

组长的交付物就是本文件 + graph + governance。
规则：
- 契约不合规，整批不跑（宁可不干活，也不越权干活）。
- 同一批单据重复提交，返回上次结果（幂等），不重复扣款式重跑。
- 单路失败只影响自己那一路，其余照常汇合，失败按「可重试 / 需人工 / 拒绕」三类分流。
- 过半失败整批转人工，不硬凑一个看着像结果的结果。
"""

from __future__ import annotations

import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Any, Protocol

from .contract import CONTRACTS, PARALLEL_AFTER_INTAKE, REDUCER_AGENT, DelegationContract
from .governance import Guardrail
from .graph import ExecutionGraph


# ---------------------------------------------------------------- 失败分类

class AgentError(Exception):
    """Agent 主动抛出的业务异常。"""
    retryable = False
    needs_human = True
    kind = "agent_error"


class TransientError(AgentError):
    """临时性故障（网络抖、上游限流）——可以重试。"""
    retryable = True
    needs_human = False
    kind = "transient"


class DataError(AgentError):
    """数据本身有问题（缺字段、版本对不上）——重试无用，转人工。"""
    retryable = False
    needs_human = True
    kind = "bad_data"


class PolicyError(AgentError):
    """触到红线——直接拒绕，连人工都不用问。"""
    retryable = False
    needs_human = False
    kind = "policy"


# ---------------------------------------------------------------- Agent 协议

class Agent(Protocol):
    agent_id: str
    owner: str

    def handle(self, payload: dict[str, Any]) -> dict[str, Any]:
        ...


@dataclass
class AgentResult:
    agent_id: str
    owner: str
    status: str                     # OK / FAILED / TIMEOUT / ESCALATED
    payload: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    error_kind: str | None = None
    attempts: int = 1
    duration_ms: int = 0

    def summary(self) -> dict[str, Any]:
        """只进图的摘要，别把大对象塞进去。"""
        counts = {k: (len(v) if isinstance(v, list) else v) for k, v in self.payload.items()}
        return {"status": self.status, "counts": counts}


@dataclass
class RunResult:
    run_id: str
    status: str                     # DONE / PARTIAL / HALTED
    results: dict[str, AgentResult]
    draft: dict[str, Any]
    human_queue: list[dict[str, Any]]
    diffs: list[dict[str, Any]]
    graph: ExecutionGraph
    guardrail: Guardrail
    idempotent_hit: bool = False


# ---------------------------------------------------------------- 底座本体

class Orchestrator:
    def __init__(self, agents: dict[str, Agent], *, max_workers: int = 4) -> None:
        self.agents = agents
        self.max_workers = max_workers
        self._cache: dict[str, RunResult] = {}
        self._contract_problems = self._validate_contracts()

    # ------------------------------------------------------------ 启动自检

    def _validate_contracts(self) -> list[str]:
        problems: list[str] = []
        for agent_id in self.agents:
            contract = CONTRACTS.get(agent_id)
            if contract is None:
                problems.append(f"[{agent_id}] 没有登记委托契约，禁止调度")
                continue
            problems.extend(contract.validate())
        return problems

    @property
    def contract_problems(self) -> list[str]:
        return list(self._contract_problems)

    # ------------------------------------------------------------ 幂等键

    @staticmethod
    def _run_key(payload: dict[str, Any]) -> str:
        doc_ids = sorted(
            str(d.get("bill_id") or d.get("waybill_no") or "")
            for d in payload.get("documents", [])
        )
        raw = json.dumps({"batch": payload.get("batch_id"), "docs": doc_ids}, sort_keys=True)
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    # ------------------------------------------------------------ 单路执行

    def _run_one(
        self,
        agent_id: str,
        payload: dict[str, Any],
        graph: ExecutionGraph,
    ) -> AgentResult:
        contract: DelegationContract = CONTRACTS[agent_id]
        agent = self.agents[agent_id]
        start_wall = time.time()
        last_error: str | None = None
        last_exc: Exception | None = None
        attempts = 0

        for attempt in range(1, contract.retries + 2):
            attempts = attempt
            try:
                out = agent.handle(payload)
                duration = int((time.time() - start_wall) * 1000)
                graph.add(
                    agent_id=agent_id,
                    owner=contract.owner,
                    status="OK",
                    started_at=_iso(start_wall),
                    duration_ms=duration,
                    input_summary=_fingerprint(payload),
                    output_summary=_out_fingerprint(out),
                    decision="按契约产出结果",
                    reason=contract.done_criteria,
                    attempts=attempt,
                )
                return AgentResult(
                    agent_id=agent_id,
                    owner=contract.owner,
                    status="OK",
                    payload=out,
                    attempts=attempt,
                    duration_ms=duration,
                )
            except PolicyError as exc:
                # 红线：不重试、不转人工，直接拒
                duration = int((time.time() - start_wall) * 1000)
                graph.add(
                    agent_id=agent_id, owner=contract.owner, status="FAILED",
                    started_at=_iso(start_wall), duration_ms=duration,
                    input_summary=_fingerprint(payload), output_summary={},
                    decision="拒绕执行", reason=str(exc), attempts=attempt, error=str(exc),
                )
                return AgentResult(
                    agent_id=agent_id, owner=contract.owner, status="FAILED",
                    error=str(exc), error_kind="policy", attempts=attempt, duration_ms=duration,
                )
            except Exception as exc:  # noqa: BLE001 —— 兜底必须宽
                last_exc = exc
                last_error = f"{type(exc).__name__}: {exc}"
                retryable = getattr(exc, "retryable", False)
                if retryable and attempt <= contract.retries:
                    delay = min(0.05 * (2 ** (attempt - 1)), 1.0)
                    time.sleep(delay)
                    continue            # 退避后重试
                break                   # 不可重试，走分流

        # 到这里说明没成功
        duration = int((time.time() - start_wall) * 1000)
        needs_human = getattr(last_exc, "needs_human", True)
        status = "ESCALATED" if needs_human else "FAILED"
        graph.add(
            agent_id=agent_id, owner=contract.owner, status=status,
            started_at=_iso(start_wall), duration_ms=duration,
            input_summary=_fingerprint(payload), output_summary={},
            decision="转人工" if needs_human else "标记失败",
            reason=f"{contract.on_failure}｜{last_error}",
            attempts=attempts, error=last_error,
        )
        return AgentResult(
            agent_id=agent_id, owner=contract.owner, status=status,
            error=last_error, error_kind="bad_data" if needs_human else "transient",
            attempts=attempts, duration_ms=duration,
        )

    # ------------------------------------------------------------ 阶段扇出

    def _fanout(
        self,
        agent_ids: list[str],
        payload: dict[str, Any],
        graph: ExecutionGraph,
    ) -> dict[str, AgentResult]:
        """并行跑一路，超时按各自契约算。"""
        out: dict[str, AgentResult] = {}
        if not agent_ids:
            return out

        pool = ThreadPoolExecutor(max_workers=min(self.max_workers, len(agent_ids)))
        futures = {
            pool.submit(self._run_one, aid, payload, graph): aid
            for aid in agent_ids
        }
        started = {future: time.monotonic() for future in futures}
        pending = set(futures)
        try:
            while pending:
                now = time.monotonic()
                expired = {
                    future for future in pending
                    if now - started[future] >= CONTRACTS[futures[future]].timeout_s
                }
                for future in expired:
                    aid = futures[future]
                    contract = CONTRACTS[aid]
                    future.cancel()
                    graph.add(
                        agent_id=aid, owner=contract.owner, status="TIMEOUT",
                        started_at=_iso(time.time()),
                        duration_ms=int(contract.timeout_s * 1000),
                        input_summary=_fingerprint(payload), output_summary={},
                        decision="超时转人工",
                        reason=f"超过 {contract.timeout_s}s 未返回｜{contract.on_failure}",
                    )
                    out[aid] = AgentResult(
                        agent_id=aid, owner=contract.owner, status="TIMEOUT",
                        error=f"timeout after {contract.timeout_s}s",
                        error_kind="transient",
                    )
                    pending.remove(future)

                if not pending:
                    break
                remaining = min(
                    CONTRACTS[futures[future]].timeout_s - (now - started[future])
                    for future in pending
                )
                done, _ = wait(pending, timeout=max(0.0, remaining))
                for future in done:
                    if future not in pending:
                        continue
                    aid = futures[future]
                    out[aid] = future.result()
                    pending.remove(future)
        finally:
            # 取消尚未开始的任务。已经运行的线程由 Agent 自己的协作取消机制负责。
            pool.shutdown(wait=False, cancel_futures=True)
        return out

    # ------------------------------------------------------------ 主流程

    def run(self, payload: dict[str, Any]) -> RunResult:
        run_id = self._run_key(payload)

        # 契约不合规，一步都不许跑
        if self._contract_problems:
            graph = ExecutionGraph(run_id=run_id)
            graph.close()
            raise RuntimeError(
                "委托契约不合规，拒绕调度：\n" + "\n".join(f"  - {p}" for p in self._contract_problems)
            )

        # 幂等命中
        if run_id in self._cache:
            cached = self._cache[run_id]
            cached.idempotent_hit = True
            return cached

        graph = ExecutionGraph(run_id=run_id)
        guard = Guardrail()
        results: dict[str, AgentResult] = {}

        # 阶段 1：受理与标准化（下游全靠它的输出）
        stage1 = self._fanout(["intake"], payload, graph)
        results.update(stage1)
        intake = stage1.get("intake")
        if intake is None or intake.status != "OK":
            graph.close()
            return RunResult(
                run_id=run_id, status="HALTED", results=results,
                draft={"status": "HALTED", "reason": "受理环节失败，整批转人工"},
                human_queue=[{"reason": "intake_failed", "detail": intake.error if intake else "无结果"}],
                diffs=[], graph=graph, guardrail=guard,
            )

        # 阶段 2：三路并行
        stage2_payload = {
            "batch_id": payload.get("batch_id"),
            "documents": intake.payload.get("documents", []),
            "price_book": intake.payload.get("price_book", []),
        }
        stage2 = self._fanout(PARALLEL_AFTER_INTAKE, stage2_payload, graph)
        results.update(stage2)

        # 过半失败 → 整批转人工，不硬凑
        failed = [r for r in stage2.values() if r.status != "OK"]
        if len(failed) > len(PARALLEL_AFTER_INTAKE) / 2:
            graph.close()
            return RunResult(
                run_id=run_id, status="HALTED", results=results,
                draft={"status": "HALTED", "reason": "并行环节过半失败"},
                human_queue=[{"reason": "majority_failed", "agents": [r.agent_id for r in failed]}],
                diffs=[], graph=graph, guardrail=guard,
            )

        # 阶段 3：汇合
        merge_payload = {
            "batch_id": payload.get("batch_id"),
            "price_diffs": stage2.get("price_check", AgentResult("price_check", "", "FAILED")).payload.get("diffs", []),
            "measurement_diffs": stage2.get("measurement", AgentResult("measurement", "", "FAILED")).payload.get("diffs", []),
            "duplicate_flags": stage2.get("duplicate", AgentResult("duplicate", "", "FAILED")).payload.get("flags", []),
            "dirty_list": intake.payload.get("dirty", []),
        }
        stage3 = self._fanout([REDUCER_AGENT], merge_payload, graph)
        results.update(stage3)

        merge = stage3[REDUCER_AGENT]
        if merge.status != "OK":
            graph.close()
            return RunResult(
                run_id=run_id, status="HALTED", results=results,
                draft={"status": "HALTED", "reason": "汇合失败"},
                human_queue=[{"reason": "merge_failed", "detail": merge.error}],
                diffs=[], graph=graph, guardrail=guard,
            )

        draft = merge.payload.get("draft", {})
        human_queue = merge.payload.get("human_queue", [])
        diffs = draft.get("diffs", [])

        # 阶段 4：出草稿前的三道闸
        action_check = guard.review_action("generate_draft")
        text_check = guard.review_text(json.dumps(draft, ensure_ascii=False), "merge")
        final_check = guard.review_completeness(draft, diffs)

        blocked = next(
            (check for check in (action_check, text_check, final_check) if not check.allowed),
            None,
        )
        if blocked is not None:
            graph.add(
                agent_id="governance", owner="成御萌", status="FAILED",
                started_at=_iso(time.time()), duration_ms=0,
                input_summary={"diffs": len(diffs)}, output_summary={},
                decision="拦下草稿", reason=blocked.reason,
            )
            graph.close()
            return RunResult(
                run_id=run_id, status="PARTIAL", results=results,
                draft={"status": "REJECTED", "reason": blocked.reason},
                human_queue=human_queue + [{"reason": "guardrail_block", "detail": blocked.reason}],
                diffs=diffs, graph=graph, guardrail=guard,
            )

        partial = any(r.status != "OK" for r in results.values())
        graph.close()
        result = RunResult(
            run_id=run_id,
            status="PARTIAL" if partial else "DONE",
            results=results, draft=draft, human_queue=human_queue,
            diffs=diffs, graph=graph, guardrail=guard,
        )
        self._cache[run_id] = result
        return result


# ---------------------------------------------------------------- 小工具

def _iso(ts: float) -> str:
    from datetime import datetime
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="milliseconds")


def _fingerprint(payload: dict[str, Any]) -> dict[str, Any]:
    """输入指纹：只记形状不记内容，免得图里塞满原始数据。"""
    return {
        "keys": sorted(payload.keys()),
        "sizes": {
            k: (len(v) if isinstance(v, (list, dict)) else 1)
            for k, v in payload.items()
        },
    }


def _out_fingerprint(out: dict[str, Any]) -> dict[str, Any]:
    return {
        k: (len(v) if isinstance(v, list) else type(v).__name__)
        for k, v in out.items()
    }
