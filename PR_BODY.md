# 受理与标准化 Agent · 字段映射与脏数据识别（蔡征芸）

## 分工
- 成员：蔡征芸（ZhengyunCai）
- 模块：`agents/intake.py`（受理与标准化 Agent）
- 对应 Skill：字段映射与脏数据识别

## 修改文件
- `agents/intake.py` — 四步流水线重写：字段别名映射 → 单位换算 → 交叉校验 → 脏数据识别
- `core/contract.py` — 仅在 `intake` 契约的 `output_schema` 追加 `stats` 与 `issues`（组长维护文件，需组长确认）
- `tests/test_intake.py` — 新增 34 项专项测试（不依赖 `data/` 共享样例）
- 未改动 `data/`、`main.py`、`tests/eval_cases.json`、其他 Agent

## 输入
- `carrier_bill`（承运商账单，必需 `bill_id / waybill_no / charge_item / billing_date`）
- `waybill_ledger`（运单台账，`waybill_no` 关联）
- `price_book`（报价表，用于覆盖期体检）
- 可选：`units`（表头单位注解，如 `{"carrier_bill": {"charged_distance": "m"}}`）、`aliases`（额外列名别名）

## 输出
- `documents` — 统一字段与单位后的单据（里程 km / 重量 t / 金额 元 / 数量 件；日期规范为 `YYYY-MM-DD`）
- `dirty` — 脏数据清单，每条带 `row`（csv 行号）、`bill_id`、`waybill_no`、`problems`
- `stats` — `{bills, clean, dirty}`，满足 `clean + dirty == bills`，不丢单
- `issues` — 表级问题（台账运单号重复、订单日期非法、报价表覆盖期颠倒）

## 字段映射与单位换算
- 别名表同时支持中英文列名，列名归一化忽略大小写、空格、下划线；未知列原样保留
- 单位支持表头注解与值内联（`1500m` / `2.5t` / `1.68万元` / `¥168`）；含千分位
- 编号 / 日期 / 费用项列不参与单位换算（避免 `WB1000` 被当成数字）
- 外币（`USD` / `$` / `HKD` 等）直接拒绝并标「币种不明」

## 脏数据规则（全部进 dirty，不丢单、不猜）
- 必填字段缺失、字段非数字、单位无法识别、注解单位与值内单位冲突
- `charge_item` 不在已知费用项内
- 日期不合法（`2026-13-40`）；`2026/12/10` 会归一为 `2026-12-10` 并在 `notes` 留痕
- 运单号在台账中不存在；同批 `bill_id` 重复；台账字段缺失
- 负数（数量 / 单价 / 金额 / 里程 / 重量）
- 运费行 `amount ≠ qty × unit_price`（误差 > 0.01）
- 燃料附加费行出现非零计费里程

## 失败处理与人工复核路径
- 数据问题进入 `dirty`，由汇合 Agent 汇入 `human_queue`（`source: intake`）
- 不抛 `DataError`，避免整批 HALTED；单行脏数据只影响该行
- 不产出定性结论，不做结算、不上报

## 验证
```bash
python -m unittest discover -s tests -t . -v   # 55 passed（含 intake 34 项于内）
python main.py                                  # status DONE，差异 5 条，可追回 276.00 元，转人工 3 条
```
样例数据：`dirty` 只有 B007（`qty 缺失`，行 8），与基线输出完全一致。
