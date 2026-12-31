---
name: data-normalization
description: 在衡途运费对账项目中受理承运商账单、运单台账和报价表。用于将中英文列名映射为标准字段，按运单号关联台账，统一里程、重量与金额单位，定位缺值、重复编号和金额异常，并把不宜直接核对的账单交给人工复核。适用于三路核对前的数据准备和导入问题排查。
---

# 字段映射与脏数据识别

调用 [IntakeAgent.handle](../../agents/intake.py) 完成受理。先检查数据来源和表格结构，再处理账单。对每一条输入账单保留一个去向，便于财务人员回查。

## 准备输入

在项目根目录运行 Python 3.10 或更高版本。将每张表转换为字典列表，表头作键，每个字典代表一行。按字符串保留编号和前导零。

| 输入键与模板 | 标准字段 |
| --- | --- |
| [carrier_bill](../../data/carrier_bill.csv) | `bill_id`、`waybill_no`、`charge_item`、`billing_date`、`qty`、`unit_price`、`amount`、`charged_distance` |
| [waybill_ledger](../../data/waybill_ledger.csv) | `waybill_no`、`order_date`、`actual_weight_t`、`billable_weight_t`、`system_distance_km` |
| [price_book](../../data/price_book.csv) | `effective_from`、`effective_to`、`unit_price_per_km`、`fuel_rate`、`min_charge` |

**区分样例和业务数据。** 直接调用 Python 接口时，缺少某张表或传入空列表都会读取对应样例。处理实际批次前，先确认三张表均存在且非空，缺表时暂停并索取原表，避免混入样例。通过[网站](../../server.py)导入时使用 UTF-8 CSV，表头与模板一致，每表 1 至 3000 行。

## 执行规则

1. **映射字段。** 为账单和台账匹配别名，忽略大小写、空白、短横线和下划线。同一字段命中多列时保留第一个非空值。例如“单号”映射到 `bill_id`。可通过 `aliases={"bill_id": ["结算流水号"]}` 临时增加别名。报价表沿用原字段。
2. **关联台账。** 按运单号查找对应记录。账单在台账中找不到运单时，将该账单标为异常。台账缺运单号时跳过该台账行并记录问题。台账运单号重复时保留首行，同时提示人工确认。
3. **统一口径。** 将合法账单日期转为 `YYYY-MM-DD`，将里程、重量、金额分别换算为公里、吨、元。例如 `1500m` 得到 1.5 公里，`2500kg` 得到 2.5 吨。数值未带单位时，可用 `units={"waybill_ledger": {"actual_weight_t": "kg"}}` 指明台账实重单位。无注解的裸数字按默认口径处理。编号不参与换算。
4. **识别异常。** 检查缺值、未知费用项、非法账单日期、重复账单号、外币、单位冲突、负值和数值溢出。运费行的数量与单价都为正时，将二者乘积按原规则舍入到分，再以十进制比较账单金额。差额恰好 0.01 元可通过，超过则转人工。燃料或燃油附加费行不应出现正的计费里程。
5. **核对数量。** 验证 `len(documents) + len(dirty) == stats["bills"]`，并分别核对 `clean` 和 `dirty` 计数。出现不一致时暂停后续核对，保留原始数据供排查。

## 读取结果与处理失败

| 返回字段 | 检查内容与去向 |
| --- | --- |
| `documents` | 合格账单及对应台账字段。计费里程输出为 `charged_distance_km`。供单价、计量和重复计费三路核对。 |
| `dirty` | 每条异常账单含 `row`、`bill_id`、`waybill_no` 和 `problems`。按表头占第 1 行定位，同一行的多个原因放在一起。编排器以 `dirty_list` 传给汇合模块，进入人工队列。 |
| `issues` | 查看台账空号、重复运单、非法下单日期，以及报价起止日期均已提供时的非法或倒置区间。单独核对这些提示，它们不会自动进入人工队列。 |
| `price_book` | 透传报价表。交给单价核对模块按日期选价。 |
| `stats` | 核对账单总数 `bills`、合格数 `clean` 和异常数 `dirty`。 |

只读三张来源表，按[委托契约](../../core/contract.py)产出标准化数据与异常清单。遇到无法读取的输入时停止受理并反馈原因。若受理节点执行失败，[编排器](../../core/runner.py)将整批转人工。不要猜测缺失值、改写台账、认定重复扣款、发起付款、开票或联系承运商。

## 复现样例

在仓库根目录执行下列命令。第一条只读取脱敏样例，第二条运行[基础测试](../../tests/test_intake.py)和[边界测试](../../tests/test_intake_boundaries.py)。

```sh
python -X utf8 -c "import sys; sys.path.insert(0, '.'); from agents.intake import IntakeAgent; r = IntakeAgent().handle({}); print(r['stats']); print(r['dirty'])"
python -X utf8 -m unittest discover -s tests -t . -p "test_intake*.py"
```

预期共 14 条账单，13 条合格，1 条进入人工队列。检查 [原始账单第 8 行](../../data/carrier_bill.csv#L8)，账单 `B007`、运单 `WB1006` 的数量为空，应显示 `qty 缺失`。保留原行并请经办人核对数量，不能自行补成零。
