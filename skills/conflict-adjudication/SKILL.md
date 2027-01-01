---
name: conflict-adjudication
description: 汇合四路核对结论并裁决冲突，生成结算建议草稿与人工复核清单。用于单价、计量、重复计费与脏数据结论相互并存或矛盾时，按证据强弱排序、同单去重防重复累计金额、关联同运单疑点，只产出 DRAFT 建议而不出具正式结算单。当需要对多路核对结果做冲突裁决、汇总可追回金额或组织人工复核时使用。
---

# conflict-adjudication · 冲突裁决与结算建议

汇合与结算建议 Agent（MergeAgent，Skill ⑤）对应的自研 Skill。
负责人：高嘉忆（GitHub: gaojiayi0625）｜案例：CASE 06 运费对账与争议处理

## 何时使用

- 单价、计量、重复计费三路核对已产出差异清单，且 intake 已产出脏数据清单，需要统一汇合裁决时；
- 同一张账单被多路判出多条可主张差异，需要避免重复累计追回金额时；
- 同一运单出现不同口径的疑点，需要建立关联并交复核员合并核定时；
- 复核人员给出人工反馈，需要把确认或收紧意见回流到草稿时。

不适用：字段标准化与脏数据识别（data-normalization）、单价锁价核对、里程/重量口径比对、
同票重复计费识别（duplicate-billing-scan）。本 Skill 不重新判定上游差异，只做汇合裁决。

## 输入与输出

| 项 | 内容 |
|---|---|
| 读 | [委托契约](../../core/contract.py)定义的四路输出 `price_diffs`、`measurement_diffs`、`duplicate_flags`、`dirty_list`；可选 `human_feedback`、`batch_id` |
| 写 | `draft_settlement`、`human_queue`（红线：不得写 settlement / carrier_outbox，不触碰任何对外动作） |
| 输出 | `{"draft": {status, note, batch_id, diff_count, recoverable_amount, suspected_undercharge, human_queue_size, human_review_required, summary, adjudications, human_feedback, diffs}, "human_queue": [...]}` |

`draft.status` 恒为 `DRAFT`，`note` 显式注明「未确认、未发送承运商」；每条差异都必须有去向
（`disposition` 为可采纳动作或 `route_to_human`），否则完整性护栏不放行。

## 裁决规则

四路结论先归一成统一行结构（source / bill_id / waybill_no / kind / detail / confidence /
amount_gap / route_to_human / rule_id / disposition / linked_sources），缺字段不猜、不崩。

**1. 证据强弱排序**

`confidence`：high > medium > low；同等级按来源硬证据排序：
`price_check`（报价表锁价）> `measurement`（台账里程/重量）> `duplicate`（时间窗与数量推断）> `intake`（脏数据，不参与金额）。
输出先按稳定键（source / bill_id / waybill_no / kind）升序，再按证据主序降序，保证同分结果可复现。

**2. 可采纳去向与金额口径**

| 来源 | 可采纳条件 | 去向 |
|---|---|---|
| `price_check` | `verdict == "diff"`、`amount_gap > 0`、`route_to_human` 为假 | `reject_bill_line` |
| `measurement` | `amount_gap > 0`、`route_to_human` 为假 | `reject_bill_line` |
| `duplicate` | `confidence == "high"`、`amount_gap > 0`、`route_to_human` 为假 | `reject_duplicate` |
| `intake` | 永远不参与金额 | 仅 `human_queue` |

只有 `reject_bill_line` 与 `reject_duplicate` 计入 `recoverable_amount`；
`amount_gap < 0` 表示账单低于应计口径，不计入可追回金额，汇总为 `suspected_undercharge` 并转人工确认补收或改单；
`amount_gap` 缺失（`None`、布尔、非数字、NaN、Inf）一律视为缺失并转人工，避免脏数值污染草稿或产出非法 JSON。

**3. 冲突裁决（命中即记录 `adjudications` 依据）**

| 类型 | 触发条件 | 处理 |
|---|---|---|
| `UNRESOLVED_BATCH` | 同单、同 `kind`、金额方向相反且证据等级相同 | 整批转人工，`recoverable_amount = 0`，`human_review_required = True`，不硬裁 |
| `AMOUNT_DEDUP` | 同单（按 `bill_id`，缺则退到 `waybill_no`）出现多条可采纳差异 | 只保留 `_evidence_key` 最强的一条计入金额，其余降级为佐证并转人工，附 `AMOUNT_DEDUP` 依据 |
| `CROSS_SOURCE_LINK` | 同单存在多条不同口径的核对结论 | 建立 `linked_sources` 与复核提示，不互相否定；脏数据不参与口径关联，保留原始异常原因 |
| `WAYBILL_LINK` | 同一运单跨账单出现重复计费与单价/计量结论 | 记录跨账单关联，提示人工合并核定，不盲目去重 |

**4. 人工反馈回流**

`human_feedback` 支持三种 `decision`：`confirm_action`（确认高置信度正向结论）、
`confirm_human`、`override_to_human`（收紧为人工）。每条反馈必须提供至少一个定位字段
（`bill_id` / `waybill_no` / `kind` / `rule_id` / `source`），拒绝无定位条件的全批套用；
定位不到目标时静默不改动任何行，也不虚记 `feedback_applied_count`。
反馈只能收紧为转人工或确认 `high` 且 `amount_gap > 0` 的结论，不能把低置信度或负向差异放大为可采纳。
反馈之后会再执行一次同单「只计一条」守门，防止人工确认第二条时绕开金额去重。

## 失败分类与红线

- `DataError`：输入非字典、缺少四路输入键、某路不是列表或含非字典项、`human_feedback` 结构与决策非法、反馈缺少定位字段；
- `PolicyError`：四路结论或 `human_feedback` 中夹带 [红线动作](../../core/governance.py)（`auto_settle` / `issue_invoice` / `send_to_carrier` / `adjust_ledger`）或越权表述（「结算已完成」「已自动结算」「已发送给承运商」「已开票」）；
- [编排器](../../core/runner.py)按 `on_failure` 将失败整批转人工，不输出残缺草稿。

红线：只出带依据的建议草稿与人工队列，**不做定性结论、不出正式结算单、不开票、不改台账、
不自动向承运商发送任何消息**；证据不足或同口径直接矛盾时一律转人工，不硬凑金额。

## 测试

```bash
python -m unittest tests.test_merge -v               # 本 Skill 24 项专项测试
python -m unittest discover -s tests -t . -q         # 全量回归 130 项
python main.py                                        # 样例主流程
```

24 项专项覆盖：同单金额去重、证据等级胜过金额、跨口径关联、不可裁决整批转人工、少收方向、
重复计费置信度处置、脏数据分流与同单不串扰、报价无规则、人工反馈确认/收紧/越权拦截/无定位拒绝/
目标不存在/反馈后防双计、NaN 与 Inf 金额、空输入、`route_to_human` 优先、跨账单关联、
DataError/PolicyError 失败分类、护栏三道闸与排序确定性。

样例主流程保持基线：10 条差异、可追回 318.00 元、6 条转人工，三项护栏全部通过。

## 实现位置

- Agent 实现：[agents/merge.py](../../agents/merge.py)（MergeAgent）
- 专项测试：[tests/test_merge.py](../../tests/test_merge.py)
- 契约与护栏：[core/contract.py](../../core/contract.py)、[core/governance.py](../../core/governance.py)、[docs/contracts.md](../../docs/contracts.md)
