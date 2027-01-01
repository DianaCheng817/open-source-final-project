---
name: duplicate-billing-scan
description: 同票/拆单/跳月重计识别——扫描 intake 标准化后的承运商账单单据流，识别纯重复、改单重计、拆单、跨月重计四类重复计费，输出附判定依据与置信度的疑似清单；证据不足转人工，不做定性结论、不触碰结算。当需要对承运商账单做重复计费排查、或账单中出现同票号多笔费用行需要判重时使用。
---

# duplicate-billing-scan · 同票/拆单/跳月重计识别

重复计费排查 Agent（DuplicateAgent）对应的自研 Skill。
负责人：闵敏（Mireya-mm）　|　案例：CASE 06 运费对账与争议处理

## 何时使用

- 收到承运商月度账单，需要与自家运单台账判重时；
- 同一运单号出现多笔同费用项计费行，需要判断是正常开单还是重复计费时；
- 汇合路（merge）需要重复计费维度的差异清单参与裁决时。

不适用：单价版本核对（price_check）、里程/重量口径比对（measurement）、字段标准化（intake）。

## 输入与输出

| 项 | 内容 |
|---|---|
| 读 | `normalized_docs`（intake 产物：bill_id / waybill_no / charge_item / billing_date / order_date / qty / amount / system_distance_km 等字段） |
| 写 | `duplicate_flags`（仅此一项；红线：不得写 settlement / carrier_outbox） |
| 输出 | `{"flags": [{waybill_no, charge_item, kind, rule_id, bill_ids, times, detail, evidence, amount_gap, confidence, route_to_human}]}` |

## 判定规则（命中即停，一桶只出一条结论）

按（票号 waybill_no + 费用项 charge_item）分桶，费用项不同不互判，避免把正常的
「运费 + 燃料附加费」误杀。桶内按以下优先级依次判定：

| 优先级 | 规则 | 触发条件 | 置信度 | 去向 |
|---|---|---|---|---|
| 1 | D1 纯重复 | 金额与计费日完全一致 | high | 直接进差异清单 |
| 2 | D2 改单重计 | 金额不同且计费日相差 ≤3 天 | medium | 转人工 |
| 3 | D3 拆单 | 金额相同且每笔 qty ≈ 台账口径（容差 5%） | medium | 转人工 |
| 4 | D4 跨月重计 | 同票跨计费月份且台账仅一次发运 | medium | 转人工 |
| 5 | 兜底 | 同桶多笔但以上规则均不命中 | low | 转人工 |

- 多收金额口径：`amount_gap = 全部金额之和 − 最大一笔`，正数表示承运商多收、应追回；
- 每条 flag 必须附 `rule_id` 与结构化 `evidence`（金额对、日期对、台账口径、parent_id 关联标记），这是契约写死的完成判定；
- 真实系统接入改单流水后，D2 优先用 `parent_id` 关联新旧两笔；标准化文档无该字段时退回复合键（票号+费用项+时间窗）匹配。

## 红线

1. 只出疑似清单与判定依据，**不做定性结论**；
2. 证据不足一律标 low_confidence 转人工，**不硬凑结果**；
3. 只读标准化单据、只写 duplicate_flags，**不触碰任何结算或对外发送动作**。

## 测试

```bash
python -m unittest tests.test_duplicate -v   # 本 Skill 17 项（单元 13 + 集成 4）
python -m unittest discover -s tests -t .    # 全量回归
```

覆盖：四判定器正例、D2 三天窗口边界（3 天命中 / 4 天兜底）、D3 容差边界（5% 内命中 / 超出兜底）、
干净数据零误报、跨费用项不误判、每条 flag 证据齐全、真实样例端到端检出（WB1004/WB1008/WB1009/WB1010）。

## 实现位置

- Agent 实现：`agents/duplicate.py`（DuplicateAgent）
- 方案调研：`docs/方案调研-重复计费排查.md`
- 评测用例：`tests/eval_cases.json` E05–E07
