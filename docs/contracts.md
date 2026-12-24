# 委托契约

组长（成御萌）维护。组员新增或修改自己的 Agent，只改 `core/contract.py` 里 `CONTRACTS` 对应那一条，不改数据结构。

## 六件事，缺一不可

| 项 | 字段 | 说明 | 缺了会怎样 |
|---|---|---|---|
| ① 目标 | `goal` | 这个 Agent 为什么存在，一句话 | 调度器拒绕启动 |
| ② 上下文 | `context` | 它允许依赖哪些数据源 | 调度器拒绕启动 |
| ③ 权限 | `read_scope` / `write_scope` | 能读什么、能写什么（只读也要显式写 `[]`） | 调度器拒绕启动 |
| ④ 产出格式 | `output_schema` | 字段名 → 类型 | 调度器拒绕启动 |
| ⑤ 完成判定 | `done_criteria` | 什么叫做完了，可验证 | 调度器拒绕启动 |
| ⑥ 失败处理 | `on_failure` | 坏了算谁的、往哪退 | 调度器拒绕启动 |

## 三条规定

**1. 写权限不得碰结算与对外动作。**
`write_scope` 里出现 `settlement`、`carrier_outbox`、`invoice` 任一，契约校验直接报越界。所有 Agent 只能产出草稿，对外动作由人工确认。

**2. 失败必须自己分类，不要装作成功。**
- 网络抖、上游限流 → 抛 `TransientError`，底座会自动退避重试；
- 数据缺字段、报价期对不上 → 抛 `DataError`，底座转人工，重试没用；
- 触碰红线 → 抛 `PolicyError`，直接拒绕，不重试也不转人工。

**3. 不许丢单。**
`intake` 的产出必须满足：每张单据要么进 `documents`（干净），要么进 `dirty`（有问题）。两边都不在的，视为违反完成判定。

## 现有六份契约

| agent_id | 负责人 | 目标 |
|---|---|---|
| `orchestrator` | 成御萌 | 扇出与汇合，不判断业务对错 |
| `intake` | 蔡征芸 | 统一字段与单位，挑出脏数据 |
| `price_check` | 藏智慧 | 按日期选报价版本，核单价/燃油/最低收费 |
| `measurement` | 华心怡 | 比对里程与重量两套口径 |
| `duplicate` | 闵敏 | 识别同票、拆单、跳月重计 |
| `merge` | 高嘉忆 | 裁决冲突，出结算建议草稿 |

## 改契约的正确姿势

```python
# core/contract.py 里找到自己那条，改完跑：
python -m unittest discover -s tests -t . -v
```

`TestContract.test_all_contracts_valid` 会替全组把关——契约有缺项，测试红，别人也没法提交。
