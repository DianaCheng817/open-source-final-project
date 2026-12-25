# 受理与标准化 Agent 产物包 · 蔡征芸

对应分工：**受理与标准化 Agent**，Skill：**字段映射与脏数据识别**
分支：`feat/intake-caizhengyun`，提交：`bda56b8`（基于 `main@bfe7fe9`）

## 目录

| 路径 | 说明 |
|---|---|
| `agents/intake.py` | 受理与标准化 Agent 完整实现（四步流水线：字段映射 → 单位换算 → 交叉校验 → 脏数据识别） |
| `core/contract.py` | 仅在 `intake` 契约的 `output_schema` 追加 `stats` 与 `issues`（组长维护文件，需组长确认） |
| `tests/test_intake.py` | 34 项专项单元测试（内存构造，不依赖 `data/` 共享样例） |
| `intake-changes-bda56b8.patch` | 本次全部改动的 git 补丁（3 个文件） |
| `PR_BODY.md` | PR 说明：分工、修改文件、输入输出、失败处理、验证命令 |
| `run/main_output.txt` | `python main.py` 完整输出（DONE / 5 条差异 / 276.00 元 / 3 条转人工） |
| `run/unittest_intake.txt` | `test_intake` 34 项明细 |
| `run/unittest_all.txt` | 全量 55 项测试明细（55 passed） |

## 与仓库的关系

- 产物即 `git show bda56b8:` 的原样副本，可直接对照或贴回对应路径。
- 改动实际位于同级工作树 `../wt-intake-caizhengyun`（同一分支），**原仓库 `main` 与已有文件未被改动**。
- `intake-changes-bda56b8.patch` 可在干净的工作树/分支上 `git apply` 恢复本次提交内容。

## 验证命令（在含本分支完整仓库内运行）

```bash
python -m unittest discover -s tests -t . -v   # Ran 55 tests ... OK
python main.py                                  # status DONE
```

> 样例数据下 `intake` 仅将 B007（`qty 缺失`，csv 第 8 行）记入 `dirty`，与基线差异清单一致。
