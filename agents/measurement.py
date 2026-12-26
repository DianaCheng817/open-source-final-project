"""计量口径核对 Agent —— 负责人：华心怡

职责：比对账单与台账的里程、重量口径，输出可追溯的逐票结论。

规则：
- 里程默认允许 0.5km 绝对误差，可按运单配置绝对/相对容差；
- 重量默认按 0.5t 向上进位，使用 Decimal 避免二进制浮点边界误判；
- 文档带体积重、体积或长宽高时，按可配置除数计算体积重，并取实重与
  体积重的较大值作为计费重进位基数；没有体积字段时不启用该分支；
- 缺值、非法数值和不完整体积信息只标 insufficient 转人工，不猜测；
- 只输出核对建议，不改台账、不结算、不对承运商执行写入动作。

可选配置通过 payload["measurement_rules"] 传入，不修改组长的共享配置。
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
from typing import Any

from agents.base import BaseAgent
from core.runner import DataError

# 默认规则只描述本 Agent 的业务口径；调用方可按承运商契约覆盖。
DEFAULT_RULES: dict[str, dict[str, Any]] = {
    "distance": {
        "absolute_tolerance_km": 0.5,
        "relative_tolerance": 0.0,
    },
    "weight": {
        "step_t": 0.5,
        "mode": "up",
        "tolerance_t": 1e-6,
        "volumetric_divisor_cm3_kg": 6000,
    },
}

_ROUNDING = {
    "up": ROUND_CEILING,
    "down": ROUND_FLOOR,
    "nearest": ROUND_HALF_UP,
}
_NUMERIC_RULES = {
    "distance": ("absolute_tolerance_km", "relative_tolerance"),
    "weight": ("step_t", "tolerance_t", "volumetric_divisor_cm3_kg"),
}
_VOLUME_FIELDS = (
    "volumetric_weight_t",
    "volume_m3",
    "length_cm",
    "width_cm",
    "height_cm",
)


def _decimal(value: Any) -> Decimal | None:
    """把输入安全转换为有限 Decimal；空值、布尔值和非法数值返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None
    return number if number.is_finite() else None


def _money(value: Decimal) -> float:
    """金额按分四舍五入，返回可 JSON 序列化的 float。"""
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _fmt(value: Decimal, places: int = 6) -> str:
    """格式化计算值，去掉无意义尾零，便于人工复核计算过程。"""
    quantum = Decimal(1).scaleb(-places)
    rounded = value.quantize(quantum, rounding=ROUND_HALF_UP)
    text = format(rounded, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _round_to_step(value: Decimal, step: Decimal, mode: str) -> Decimal:
    """按指定步长和方向进位，不用 float 的 round 处理业务边界。"""
    units = (value / step).quantize(Decimal("1"), rounding=_ROUNDING[mode])
    return units * step


def _load_rules(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """读取并校验本批次规则；配置错误明确抛 DataError，不带错运行。"""
    raw = payload.get("measurement_rules", {})
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise DataError("measurement_rules 必须是字典")

    unknown_sections = set(raw) - set(DEFAULT_RULES)
    if unknown_sections:
        raise DataError(f"未知计量规则分组：{sorted(unknown_sections)}")

    rules: dict[str, dict[str, Any]] = {}
    for section, defaults in DEFAULT_RULES.items():
        override = raw.get(section, {})
        if not isinstance(override, dict):
            raise DataError(f"measurement_rules.{section} 必须是字典")
        allowed = set(defaults)
        unknown_keys = set(override) - allowed
        if unknown_keys:
            raise DataError(f"{section} 存在未知规则：{sorted(unknown_keys)}")

        merged: dict[str, Any] = dict(defaults)
        merged.update(override)
        parsed: dict[str, Any] = {}
        for key in _NUMERIC_RULES[section]:
            value = _decimal(merged[key])
            if value is None:
                raise DataError(f"规则 {section}.{key} 不是有效数值")
            parsed[key] = value
        if section == "weight":
            mode = str(merged["mode"]).strip().lower()
            if mode not in _ROUNDING:
                raise DataError("weight.mode 只支持 up / down / nearest")
            parsed["mode"] = mode
        rules[section] = parsed

    distance = rules["distance"]
    if distance["absolute_tolerance_km"] < 0 or distance["relative_tolerance"] < 0:
        raise DataError("里程容差不能为负数")

    weight = rules["weight"]
    if weight["step_t"] <= 0 or weight["volumetric_divisor_cm3_kg"] <= 0:
        raise DataError("重量进位步长和体积重除数必须大于 0")
    if weight["tolerance_t"] < 0:
        raise DataError("重量容差不能为负数")
    return rules


def _result(
    doc: dict[str, Any],
    kind: str,
    verdict: str,
    detail: str,
    evidence: dict[str, Any],
    *,
    route_to_human: bool,
    confidence: str,
) -> dict[str, Any]:
    """生成统一的逐票结论，保证汇合 Agent 所需字段始终存在。"""
    return {
        "bill_id": str(doc.get("bill_id", "")),
        "waybill_no": str(doc.get("waybill_no", "")),
        "kind": kind,
        "verdict": verdict,
        "detail": detail,
        "route_to_human": route_to_human,
        "confidence": confidence,
        "evidence": evidence,
    }


def _check_distance(doc: dict[str, Any], rules: dict[str, Any]) -> dict[str, Any]:
    """核对账单里程与系统里程，并给出容差和金额估算过程。"""
    billed = _decimal(doc.get("charged_distance_km"))
    system = _decimal(doc.get("system_distance_km"))
    if billed is None or system is None or billed < 0 or system < 0:
        return _result(
            doc,
            "里程",
            "insufficient",
            "账单里程或系统里程缺失、非法或为负数，无法判断，转人工补证",
            {
                "charged_distance_km": doc.get("charged_distance_km"),
                "system_distance_km": doc.get("system_distance_km"),
                "reason": "missing_or_invalid",
            },
            route_to_human=True,
            confidence="low",
        )

    delta = billed - system
    tolerance = max(
        rules["absolute_tolerance_km"],
        abs(system) * rules["relative_tolerance"],
    )
    evidence: dict[str, Any] = {
        "charged_distance_km": float(billed),
        "system_distance_km": float(system),
        "delta_km": float(delta),
        "tolerance_km": float(tolerance),
        "formula": "容差 = max(绝对容差, |系统里程| × 相对容差)",
    }
    if abs(delta) <= tolerance:
        return _result(
            doc,
            "里程",
            "matched",
            f"账单里程 {_fmt(billed)}km 与系统里程 {_fmt(system)}km 在容差 {_fmt(tolerance)}km 内",
            evidence,
            route_to_human=False,
            confidence="high",
        )

    detail = (
        f"账单里程 {_fmt(billed)}km，系统里程 {_fmt(system)}km，"
        f"差值 {_fmt(delta)}km，超过容差 {_fmt(tolerance)}km"
    )
    unit_price = _decimal(doc.get("unit_price"))
    result = _result(
        doc,
        "里程",
        "diff",
        detail,
        evidence,
        route_to_human=False,
        confidence="high",
    )
    if unit_price is not None and unit_price >= 0:
        amount_gap = delta * unit_price
        result["amount_gap"] = _money(amount_gap)
        evidence["amount_formula"] = "里程差值 × 账单单价；未计最低收费及其他费用"
        evidence["unit_price"] = float(unit_price)
    return result


def _volumetric_weight(doc: dict[str, Any], divisor: Decimal) -> tuple[Decimal | None, str]:
    """按可选输入计算体积重（吨）；无体积字段时返回 None。

    支持三类上游表达：直接给 volumetric_weight_t、给 volume_m3，或给
    length_cm / width_cm / height_cm。尺寸只给一部分属于证据不足。
    """
    direct = doc.get("volumetric_weight_t")
    if direct not in (None, ""):
        value = _decimal(direct)
        if value is None or value < 0:
            raise ValueError("volumetric_weight_t 非法")
        return value, "直接采用标准化文档中的体积重"

    dimension_keys = ("length_cm", "width_cm", "height_cm")
    present_dimensions = [key for key in dimension_keys if doc.get(key) not in (None, "")]
    if present_dimensions and len(present_dimensions) != len(dimension_keys):
        raise ValueError("长宽高不完整")

    if len(present_dimensions) == len(dimension_keys):
        dimensions = [_decimal(doc.get(key)) for key in dimension_keys]
        if any(value is None or value <= 0 for value in dimensions):
            raise ValueError("长宽高必须为正数")
        length, width, height = (value for value in dimensions if value is not None)
        volume_cm3 = length * width * height
        value = volume_cm3 / divisor / Decimal("1000")
        return value, f"长×宽×高(cm) ÷ {_fmt(divisor)} ÷ 1000"

    if doc.get("volume_m3") not in (None, ""):
        volume = _decimal(doc.get("volume_m3"))
        if volume is None or volume < 0:
            raise ValueError("volume_m3 非法")
        value = volume * Decimal("1000000") / divisor / Decimal("1000")
        return value, f"体积(m³) × 1000000 ÷ {_fmt(divisor)} ÷ 1000"

    return None, ""


def _check_weight(doc: dict[str, Any], rules: dict[str, Any]) -> dict[str, Any]:
    """核对实重/体积重、进位规则与台账计费重。"""
    actual = _decimal(doc.get("actual_weight_t"))
    billed = _decimal(doc.get("billable_weight_t"))
    if actual is None or billed is None or actual < 0 or billed < 0:
        return _result(
            doc,
            "重量",
            "insufficient",
            "实重或计费重缺失、非法或为负数，无法判断，转人工补证",
            {
                "actual_weight_t": doc.get("actual_weight_t"),
                "billable_weight_t": doc.get("billable_weight_t"),
                "reason": "missing_or_invalid",
            },
            route_to_human=True,
            confidence="low",
        )

    try:
        volumetric, volume_formula = _volumetric_weight(
            doc, rules["volumetric_divisor_cm3_kg"]
        )
    except ValueError as exc:
        return _result(
            doc,
            "重量",
            "insufficient",
            f"体积重证据不完整或非法：{exc}，转人工补证",
            {
                "actual_weight_t": float(actual),
                "billable_weight_t": float(billed),
                "reason": str(exc),
            },
            route_to_human=True,
            confidence="low",
        )

    # 有体积证据时取实重与体积重较大值；没有时仍只按实重进位。
    basis = max(actual, volumetric) if volumetric is not None else actual
    expected = _round_to_step(basis, rules["step_t"], rules["mode"])
    tolerance = rules["tolerance_t"]
    delta = billed - expected
    evidence: dict[str, Any] = {
        "actual_weight_t": float(actual),
        "billable_weight_t": float(billed),
        "charge_weight_basis_t": float(basis),
        "expected_billable_weight_t": float(expected),
        "delta_t": float(delta),
        "step_t": float(rules["step_t"]),
        "mode": rules["mode"],
        "tolerance_t": float(tolerance),
        "formula": f"计费重基数按 {rules['step_t']}t {rules['mode']} 进位",
    }
    if volumetric is not None:
        evidence["volumetric_weight_t"] = float(volumetric)
        evidence["volume_formula"] = volume_formula
        evidence["formula"] = "max(实重, 体积重) 后再按步长进位"

    if abs(delta) <= tolerance:
        return _result(
            doc,
            "重量",
            "matched",
            f"计费重 {_fmt(billed)}t 与按规则计算的 {_fmt(expected)}t 一致",
            evidence,
            route_to_human=False,
            confidence="high",
        )

    volume_note = f"，体积重 {_fmt(volumetric)}t" if volumetric is not None else ""
    return _result(
        doc,
        "重量",
        "diff",
        (
            f"实重 {_fmt(actual)}t{volume_note}，计费重基数 {_fmt(basis)}t，"
            f"按 {_fmt(rules['step_t'])}t {rules['mode']} 进位应为 "
            f"{_fmt(expected)}t，台账计费重 {_fmt(billed)}t"
        ),
        evidence,
        route_to_human=True,
        confidence="medium",
    )


class MeasurementAgent(BaseAgent):
    """逐票输出里程与重量两类结论，异常清单兼容现有汇合接口。"""

    agent_id = "measurement"

    def handle(self, payload: dict[str, Any]) -> dict[str, Any]:
        documents = self.require(payload, "documents")
        if not isinstance(documents, list):
            raise DataError("documents 必须是单据列表")
        rules = _load_rules(payload)

        checks: list[dict[str, Any]] = []
        diffs: list[dict[str, Any]] = []
        checked = 0
        seen: set[tuple[str, str]] = set()

        for doc in documents:
            if not isinstance(doc, dict):
                raise DataError("documents 中存在非字典单据")
            if doc.get("charge_item") != "运费":
                continue
            checked += 1
            results = (
                _check_distance(doc, rules["distance"]),
                _check_weight(doc, rules["weight"]),
            )
            for result in results:
                checks.append(result)
                if result["verdict"] == "matched":
                    continue
                # 同票同口径只向汇合送一次，避免重复计费被重复估算金额；
                # 完整逐票结论仍保留在 checks 中供测试与审计使用。
                identity = result["waybill_no"] or result["bill_id"]
                key = (identity, result["kind"])
                if key in seen:
                    continue
                seen.add(key)
                diffs.append(result)

        stats = {
            "documents": checked,
            "checks": len(checks),
            "matched": sum(item["verdict"] == "matched" for item in checks),
            "flagged": len(diffs),
            "insufficient": sum(item["verdict"] == "insufficient" for item in diffs),
        }
        return {"diffs": diffs, "checked": checked, "checks": checks, "stats": stats}
