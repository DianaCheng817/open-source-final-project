"""Agent 基类：组员只关心 handle()，别管调度。

组长把契约、超时、重试、留痕都做在底座里了，你继承本类只写业务判断。
"""

from __future__ import annotations

from typing import Any

from core.contract import CONTRACTS


class BaseAgent:
    agent_id: str = ""

    @property
    def owner(self) -> str:
        return CONTRACTS[self.agent_id].owner

    def handle(self, payload: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    # ---- 组员可直接用的小工具 ----

    @staticmethod
    def require(payload: dict[str, Any], key: str) -> Any:
        """缺字段就抛 DataError，让底座把它分流到人工，不要自己吞掉。"""
        from core.runner import DataError
        if key not in payload or payload[key] in (None, "", []):
            raise DataError(f"缺少必要输入：{key}")
        return payload[key]
