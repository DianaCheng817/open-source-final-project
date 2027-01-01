"""受理与标准化 Agent —— 负责人：蔡征芸
Skill ① 字段映射与脏数据识别

职责：把三张表统一成一套字段和单位，挑出脏数据。

四步固定流水线（步骤可追溯，失败必归因）：
  ① 字段映射：按别名表把三张表的原始列名对到统一字段名；缺列值记 dirty；
     未知费用项不强行归类。
  ② 单位换算：「单位优先、数值兜底」，把 1000kg / 1500m / 1.2t 这类混写值
     换算成统一口径（km / t / 元）。编号、日期、费用项列不参与换算，避免
     把 WB1000 误算成 WB1。
  ③ 交叉校验：账单 ↔ 台账 按运单号关联；单值成算式、非负、费用项口径可疑
     这些能在采集侧判死的当场判死（记 dirty），不留到下游。
  ④ 脏数据识别：缺字段 / 错类型 / 单位不明 / 台账无此运单 / 重复编号 /
     日期非法，全部进 dirty（带行号、字段、原因），绝不丢单、不猜。

红线：只读 carrier_bill / waybill_ledger / price_book 三张表，只写
normalized_docs 与 dirty_list；不做结算、不上报、不替下游下结论。
"""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path
from typing import Any

from agents.base import BaseAgent

DATA = Path(__file__).resolve().parent.parent / "data"

# ---------------------------------------------------------------- ① 字段别名表
# 各家承运商列名互不相同，进门前统一对到同一套字段名。别名用列表，
# 命中任一即可；未命中的键原样保留，不吞字段。
ALIASES: dict[str, list[str]] = {
    "bill_id": ["bill_id", "bill_no", "bill_code", "invoice_id", "statement_id", "账单编号", "对账单号", "单号"],
    "waybill_no": ["waybill_no", "waybill", "wb_no", "order_no", "shipment_no", "运单号", "运单编号"],
    "charge_item": ["charge_item", "charge_type", "fee_item", "fee_type", "item", "费用项", "费用类型", "计费项"],
    "billing_date": ["billing_date", "bill_date", "charge_date", "账单日期", "计费日期", "结算日"],
    "qty": ["qty", "quantity", "billed_qty", "charge_qty", "数量", "件数", "计费量"],
    "unit_price": ["unit_price", "unit_rate", "price_per_km", "rate", "rate_per_km", "单价", "计费单价"],
    "amount": ["amount", "amt", "total_fee", "charge_amount", "bill_amount", "金额", "费用", "费用金额"],
    "charged_distance": ["charged_distance", "charged_distance_km", "billed_distance", "bill_distance", "计费里程", "账单里程"],
    "order_date": ["order_date", "ship_date", "dispatch_date", "发运日", "下单日期", "运单日期"],
    "actual_weight_t": ["actual_weight_t", "actual_weight", "gross_weight", "实重", "实际重量"],
    "billable_weight_t": ["billable_weight_t", "billable_weight", "chargeable_weight", "计费重", "计费重量"],
    "system_distance_km": ["system_distance_km", "system_distance", "route_km", "system_km", "系统里程"],
    "parent_id": ["parent_id", "amend_ref", "amend_id", "source_bill_id", "改单流水号", "改单依据", "原单号"],
}

REQUIRED = ["bill_id", "waybill_no", "charge_item", "billing_date"]

# ---------------------------------------------------------------- ② 单位换算表
# factor = 换算到统一单位的乘数。统一口径：里程 km、重量 t、金额 元、数量 件。
UNIT_TABLE: dict[str, dict[str, Any]] = {
    "distance": {
        "target": "km",
        "default": 1.0,          # 裸数字按 km（台账与报价表的既定口径）
        "factors": {"km": 1.0, "公里": 1.0, "千米": 1.0, "m": 0.001, "米": 0.001},
    },
    "weight": {
        "target": "t",
        "default": 1.0,          # 裸数字按 t
        "factors": {"t": 1.0, "吨": 1.0, "kg": 0.001, "千克": 0.001, "公斤": 0.001, "g": 1e-6, "克": 1e-6},
    },
    "money": {
        "target": "元",
        "default": 1.0,          # 裸数字按元
        "factors": {"元": 1.0, "rmb": 1.0, "¥": 1.0, "分": 0.01, "角": 0.1, "万": 10000.0, "万元": 10000.0},
    },
    "count": {                    # 数量：只允许件 / 票 / 箱，不做乘法
        "target": "件",
        "default": 1.0,
        "factors": {"件": 1.0, "pcs": 1.0, "pc": 1.0, "票": 1.0, "箱": 1.0},
    },
}

# 数值字段 -> 单位族
FIELD_FAMILY: dict[str, str] = {
    "qty": "count",
    "unit_price": "money",
    "amount": "money",
    "charged_distance": "distance",
    "system_distance_km": "distance",
    "actual_weight_t": "weight",
    "billable_weight_t": "weight",
    "min_charge": "money",
}

# 值里出现这些字符/字样就是外币，不做换算，直接标「币种不明」转人工
FOREIGN_CURRENCY = ("$", "usd", "美元", "hkd", "港币", "eur", "欧元", "£", "gbp")

# 编号 / 日期列不参与单位换算：避免把 WB1000 之类的编号当数字
NON_CONVERTIBLE = set(REQUIRED) | {"order_date", "charge_item"}

# 已知费用项；不在表里不强行归类 → dirty
KNOWN_CHARGE_ITEMS = ("运费", "燃料附加费", "燃油附加费", "保费", "装卸费", "仓储费", "其他费用")


# ---------------------------------------------------------------- 小工具
def _read(name: str) -> list[dict[str, str]]:
    with open(DATA / name, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _norm_key(key: str) -> str:
    return "".join(str(key).split()).lower().replace("-", "_")


def _parse_date(raw: str) -> date | None:
    """容错解析 2026-12-03 / 2026/12/3 / 2026.12.3；不合法返回 None。"""
    s = str(raw or "").strip().replace("/", "-").replace(".", "-")
    if not s:
        return None
    try:
        y, m, d = s.split("-")
        if len(y) == 2:
            y = "20" + y
        return date(int(y), int(m), int(d))
    except (TypeError, ValueError):
        return None


def _canon_date(raw: str) -> str | None:
    d = _parse_date(raw)
    return d.isoformat() if d else None


def map_row(row: dict[str, Any], extra_aliases: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """① 字段映射：把一行原始列名对到统一字段名；未命中的键原样保留。

    extra_aliases 允许在外层（如不同承运商模板）追加别名，不写进全局表。
    """
    aliases = {k: list(v) for k, v in ALIASES.items()}
    if extra_aliases:
        for canonical, names in extra_aliases.items():
            aliases.setdefault(canonical, []).extend(names)

    lookup: dict[str, str] = {}
    for canonical, names in aliases.items():
        for n in (canonical, *names):
            lookup[_norm_key(n).replace("_", "")] = canonical   # 下划线/空格/大小写都归一

    out: dict[str, Any] = {}
    for key, value in row.items():
        canonical = lookup.get(_norm_key(key).replace("_", ""))
        if canonical is None:
            out[key] = "" if value is None else value
            continue
        # 同一 canonical 已有非空值时不覆盖（重复列名取首个）
        if canonical in out and str(out[canonical]).strip() != "":
            continue
        out[canonical] = "" if value is None else value
    return out


def _split_unit(text: str) -> tuple[str, str] | None:
    """把 "1500m" / "2.5t" / "1.2万元" 拆成 (数字部分, 单位)。整体是数字时返回 None。"""
    s = text.strip()
    i = 0
    while i < len(s) and (s[i].isdigit() or s[i] in "+-.eE"):
        i += 1
    if i == 0:
        return "", s                       # 纯单位，如 "kg"
    if i == len(s):
        return None                        # 纯数字
    return s[:i], s[i:].strip()


def convert_value(field: str, raw: Any, unit_hint: str = "") -> tuple[float | None, str | None]:
    """② 单位换算：返回 (换到统一口径后的数值, 无法换算的原因)。

    识别顺序：① 表头单位注解（unit_hint，如 "kg"）→ ② 值内联单位（"1500m"）
    → ③ 裸数字按该字段的既定口径（里程 km、重量 t、金额 元）。
    编号 / 日期列不走这里。
    """
    if field in NON_CONVERTIBLE:
        return None, f"{field} 不做单位换算"

    fam = FIELD_FAMILY.get(field)
    if fam is None:
        return None, f"{field} 无单位口径定义"

    table = UNIT_TABLE[fam]
    factors: dict[str, float] = table["factors"]
    target: str = table["target"]

    text = str(raw if raw is not None else "").strip()
    if text == "":
        return None, "缺失"
    text = text.replace(",", "").replace("，", "")

    # 货币符号前缀（¥168 / $168）：只有人民币符号可以剥掉，外币直接拒绝
    CURRENCY_SIGNS = {"¥": 1.0, "￥": 1.0, "$": None, "€": None, "£": None}
    if text and text[0] in CURRENCY_SIGNS:
        sign, text = text[0], text[1:].strip()
        if CURRENCY_SIGNS[sign] is None:
            return None, f"币种符号「{sign}」为外币，不参与单位归一"

    # 外币识别：只要出现外币字样就不换，直接转人工
    low = text.lower()
    for cur in FOREIGN_CURRENCY:
        if cur in low:
            return None, f"币种「{cur}」为外币，不参与单位归一"

    hint = str(unit_hint or "").strip()
    hint_key = hint.lower()

    # ① 表头注解优先：整体是数字时用注解；带内联单位时若两者冲突也要报
    parts = _split_unit(text)
    if parts is None:                      # text 是纯数字
        if hint:
            if hint_key not in factors:
                return None, f"单位「{hint}」无法识别（应为 {target}）"
            try:
                return float(text) * factors[hint_key], None
            except (TypeError, ValueError):
                return None, "不是数字"
        try:
            return float(text) * table["default"], None
        except (TypeError, ValueError):
            return None, "不是数字"

    number_text, inline_unit = parts
    if inline_unit == "" and not number_text:
        return None, "缺失"

    # 非数字（含合法单位）：纯中文字符串之类先判「不是数字」，再谈单位
    try:
        base = float(number_text)
    except (TypeError, ValueError):
        return None, "不是数字"

    if inline_unit:
        if inline_unit.lower() not in factors:
            return None, f"单位「{inline_unit}」无法识别（应为 {target}）"
        if hint and hint_key in factors and hint_key != inline_unit.lower():
            return None, f"注解单位「{hint}」与值内单位「{inline_unit}」冲突"
        return base * factors[inline_unit.lower()], None

    # 只有数字部分（例如 "-" 之类符号）
    return base * table["default"], None


# ---------------------------------------------------------------- 主流程
class IntakeAgent(BaseAgent):
    agent_id = "intake"

    def handle(self, payload: dict[str, Any]) -> dict[str, Any]:
        # 三张表：优先用 payload 传入（便于测试），缺省读 data/ 样例
        bills = payload.get("carrier_bill") or _read("carrier_bill.csv")
        ledger = payload.get("waybill_ledger") or _read("waybill_ledger.csv")
        books = payload.get("price_book") or _read("price_book.csv")

        # 表头单位注解：如 {"carrier_bill": {"charged_distance": "m"}} 或
        # 直接 {"charged_distance": "m"}；未给则按字段默认口径 + 值内联单位。
        units_cfg = payload.get("units") or {}
        bill_units = dict(units_cfg.get("carrier_bill", units_cfg) or {})
        ledger_units = dict(units_cfg.get("waybill_ledger", {}) or {})
        extra_aliases = payload.get("aliases") or {}

        issues: list[str] = []

        # ① 字段映射 + 台账索引
        mapped_ledger = [map_row(r, extra_aliases) for r in ledger]
        mapped_bills = [map_row(r, extra_aliases) for r in bills]

        ledger_by_wb: dict[str, dict[str, Any]] = {}
        dup_ledger_wb: set[str] = set()
        for i, led in enumerate(mapped_ledger):
            wb = str(led.get("waybill_no", "")).strip()
            if not wb:
                issues.append(f"台账第 {i + 2} 行 waybill_no 为空")
                continue
            if wb in ledger_by_wb:
                dup_ledger_wb.add(wb)
                continue
            ledger_by_wb[wb] = led
        if dup_ledger_wb:
            issues.append(f"台账运单号重复：{sorted(dup_ledger_wb)}（仅取首行）")

        # 报价表覆盖期体检：颠倒的覆盖期下游永远选不中
        for i, book in enumerate(books):
            f, t = str(book.get("effective_from", "")).strip(), str(book.get("effective_to", "")).strip()
            df, dt = _parse_date(f), _parse_date(t)
            if f and t and (df is None or dt is None or df > dt):
                issues.append(f"报价表第 {i + 2} 行覆盖期非法：{f} ~ {t}")

        documents: list[dict[str, Any]] = []
        dirty: list[dict[str, Any]] = []
        seen_bill_ids: set[str] = set()

        for idx, bill in enumerate(mapped_bills):
            row_no = idx + 2               # csv 行号（表头占第 1 行），方便人工回查
            problems: list[str] = []
            notes: dict[str, str] = {}

            # ---- ③ 必填字段与编号 ----
            for key in REQUIRED:
                if not str(bill.get(key, "")).strip():
                    problems.append(f"{key} 缺失")

            bill_id = str(bill.get("bill_id", "")).strip()
            wb = str(bill.get("waybill_no", "")).strip()
            charge_item = str(bill.get("charge_item", "")).strip()
            bill_date_raw = str(bill.get("billing_date", "")).strip()

            if bill_id:
                if bill_id in seen_bill_ids:
                    problems.append(f"bill_id「{bill_id}」在账单中重复")
                else:
                    seen_bill_ids.add(bill_id)

            # 费用项必须在已知清单内，不能瞎归类
            if charge_item and charge_item not in KNOWN_CHARGE_ITEMS:
                problems.append(f"charge_item「{charge_item}」不在已知费用项内")

            # 日期非法
            bill_date = _canon_date(bill_date_raw) if bill_date_raw else None
            if bill_date_raw and bill_date is None:
                problems.append(f"billing_date「{bill_date_raw}」不是合法日期")
            elif bill_date and bill_date != bill_date_raw:
                notes["billing_date"] = f"日期归一：{bill_date_raw} → {bill_date}"

            # 运单必须在台账里
            led = ledger_by_wb.get(wb) if wb else None
            if wb and led is None:
                problems.append(f"运单 {wb} 在台账中不存在")

            # ---- ② 台账侧数值（单位换算）----
            order_date = ""
            if led is not None:
                raw_order = str(led.get("order_date", "")).strip()
                order_date = _canon_date(raw_order) or ""
                if raw_order and not order_date:
                    issues.append(f"台账运单 {wb} 的 order_date「{raw_order}」不是合法日期")

            ledger_numeric: dict[str, Any] = {
                "system_distance_km": led.get("system_distance_km") if led else None,
                "actual_weight_t": led.get("actual_weight_t") if led else None,
                "billable_weight_t": led.get("billable_weight_t") if led else None,
            }

            converted: dict[str, float] = {}

            bill_numeric: dict[str, Any] = {
                "qty": bill.get("qty"),
                "unit_price": bill.get("unit_price"),
                "amount": bill.get("amount"),
                "charged_distance": bill.get("charged_distance"),
            }
            for field, value in bill_numeric.items():
                val, reason = convert_value(field, value, bill_units.get(field, ""))
                if reason:
                    problems.append(f"{field} {reason}")
                    continue
                converted[field] = round(float(val), 6)
                raw_text = str(value).strip()
                if raw_text and not raw_text.replace(".", "", 1).replace("-", "", 1).isdigit():
                    notes[field] = f"归一：{raw_text} → {converted[field]}"

            for field, value in ledger_numeric.items():
                if value in (None, ""):
                    if led is not None:
                        problems.append(f"台账 {field} 缺失")
                    continue
                val, reason = convert_value(field, value, ledger_units.get(field, ""))
                if reason:
                    problems.append(f"台账 {field} {reason}")
                    continue
                converted[field] = round(float(val), 6)

            # ---- ③ 交叉校验：能在采集侧判死的当场判死 ----
            if not problems:
                qty = converted["qty"]
                price = converted["unit_price"]
                amount = converted["amount"]
                dist = converted["charged_distance"]
                sys_dist = converted["system_distance_km"]
                actual = converted["actual_weight_t"]
                billable = converted["billable_weight_t"]

                if qty < 0 or price < 0 or amount < 0:
                    problems.append("数量 / 单价 / 金额存在负数")
                if dist < 0 or sys_dist < 0:
                    problems.append("里程存在负数")
                if actual < 0 or billable < 0:
                    problems.append("重量存在负数")

                # 运费行：金额应等于 数量 × 单价（误差容许 1 分）
                if charge_item == "运费" and qty > 0 and price > 0:
                    expect = round(qty * price, 2)
                    if abs(amount - expect) > 0.01:
                        problems.append(
                            f"金额与数量×单价不符：{amount} ≠ {qty}×{price}={expect}"
                        )

                # 燃料附加费行不应有非零计费里程
                if charge_item in ("燃料附加费", "燃油附加费") and dist > 0:
                    problems.append(f"燃料附加费行出现非零计费里程 {dist} km（口径可疑）")

            if problems:
                dirty.append({
                    "row": row_no,
                    "bill_id": bill_id,
                    "waybill_no": wb,
                    "problems": problems,
                })
                continue

            # 改单流水号：非强制字段，有则原样透传给下游判重（DuplicateAgent
            # 用它把改单前后的两笔关联起来）；为空不进文档，保持 schema 干净。
            parent_id = str(bill.get("parent_id", "")).strip()

            documents.append({
                "bill_id": bill_id,
                "waybill_no": wb,
                "charge_item": charge_item,
                "billing_date": bill_date,
                "order_date": order_date,
                "qty": converted["qty"],
                "unit_price": converted["unit_price"],
                "amount": converted["amount"],
                "charged_distance_km": converted["charged_distance"],
                "system_distance_km": converted["system_distance_km"],
                "actual_weight_t": converted["actual_weight_t"],
                "billable_weight_t": converted["billable_weight_t"],
                **({"parent_id": parent_id} if parent_id else {}),
                **({"notes": notes} if notes else {}),
            })

        return {
            "documents": documents,
            "dirty": dirty,
            "price_book": books,
            "stats": {
                "bills": len(bills),
                "clean": len(documents),
                "dirty": len(dirty),
            },
            "issues": issues,
        }
