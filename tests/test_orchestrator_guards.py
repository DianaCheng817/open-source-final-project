"""组长底座的边界测试。

这些测试锁定超时、失败分类、重试和执行图拓扑，避免业务 Agent 的修改
改变系统级治理行为。
"""

from __future__ import annotations

import time
import unittest
from dataclasses import replace

from core.contract import CONTRACTS
from core.graph import ExecutionGraph
from core.runner import DataError, Orchestrator, PolicyError, TransientError


class _SlowAgent:
    agent_id = "price_check"
    owner = "藏智慧"

    def handle(self, payload):
        time.sleep(0.15)
        return {"diffs": []}


class _RetryAgent:
    agent_id = "price_check"
    owner = "藏智慧"

    def __init__(self):
        self.calls = 0

    def handle(self, payload):
        self.calls += 1
        if self.calls == 1:
            raise TransientError("temporary")
        return {"diffs": []}


class _DataErrorAgent:
    agent_id = "price_check"
    owner = "藏智慧"

    def handle(self, payload):
        raise DataError("missing field")


class _PolicyErrorAgent:
    agent_id = "price_check"
    owner = "藏智慧"

    def handle(self, payload):
        raise PolicyError("forbidden")


class TestOrchestratorGuards(unittest.TestCase):
    def _with_contract(self, **changes):
        original = CONTRACTS["price_check"]
        CONTRACTS["price_check"] = replace(original, **changes)
        return original

    def test_timeout_uses_agent_specific_deadline(self):
        original = self._with_contract(timeout_s=0.03, retries=0)
        try:
            graph = ExecutionGraph("timeout")
            result = Orchestrator({"price_check": _SlowAgent()})._fanout(
                ["price_check"], {}, graph
            )
            self.assertEqual(result["price_check"].status, "TIMEOUT")
        finally:
            CONTRACTS["price_check"] = original

    def test_transient_error_retries_with_success(self):
        original = self._with_contract(timeout_s=1, retries=1)
        try:
            graph = ExecutionGraph("retry")
            agent = _RetryAgent()
            result = Orchestrator({"price_check": agent})._run_one(
                "price_check", {}, graph
            )
            self.assertEqual(result.status, "OK")
            self.assertEqual(result.attempts, 2)
            self.assertEqual(agent.calls, 2)
        finally:
            CONTRACTS["price_check"] = original

    def test_data_error_escalates_without_retry(self):
        original = self._with_contract(timeout_s=1, retries=1)
        try:
            graph = ExecutionGraph("data-error")
            result = Orchestrator({"price_check": _DataErrorAgent()})._run_one(
                "price_check", {}, graph
            )
            self.assertEqual(result.status, "ESCALATED")
            self.assertEqual(result.error_kind, "bad_data")
            self.assertEqual(result.attempts, 1)
        finally:
            CONTRACTS["price_check"] = original

    def test_policy_error_is_rejected_without_escalation(self):
        original = self._with_contract(timeout_s=1, retries=1)
        try:
            graph = ExecutionGraph("policy-error")
            result = Orchestrator({"price_check": _PolicyErrorAgent()})._run_one(
                "price_check", {}, graph
            )
            self.assertEqual(result.status, "FAILED")
            self.assertEqual(result.error_kind, "policy")
            self.assertEqual(result.attempts, 1)
        finally:
            CONTRACTS["price_check"] = original

    def test_execution_graph_draws_parallel_topology(self):
        graph = ExecutionGraph("graph")
        for agent_id, owner in (
            ("intake", "蔡征芸"),
            ("price_check", "藏智慧"),
            ("measurement", "华心怡"),
            ("duplicate", "闵敏"),
            ("merge", "高嘉忆"),
        ):
            graph.add(
                agent_id=agent_id, owner=owner, status="OK", started_at="now",
                duration_ms=1, input_summary={}, output_summary={},
                decision="ok", reason="ok",
            )
        mermaid = graph.to_mermaid()
        self.assertIn("n1 --> n2", mermaid)
        self.assertIn("n1 --> n3", mermaid)
        self.assertIn("n1 --> n4", mermaid)
        self.assertIn("n2 --> n5", mermaid)
        self.assertIn("n3 --> n5", mermaid)
        self.assertIn("n4 --> n5", mermaid)


if __name__ == "__main__":
    unittest.main()
