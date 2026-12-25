# 贡献指南

## 分工边界

每名成员只修改自己负责的 `agents/<agent>.py` 和对应测试。`core/`、`data/`、工作流和分支保护由组长维护。需要修改公共接口时，先在 PR 描述中说明影响范围。

## 分支

从最新 `main` 创建功能分支，分支名使用 `feat/<功能>-<账号>`，例如 `feat/price-check-zzh-127`。

```bash
git switch main
git pull --ff-only origin main
git switch -c feat/price-check-zzh-127
```

## 提交前检查

```bash
py -3 -m unittest discover -s tests -t . -v
git diff --check
```

提交信息使用动词开头，例如 `feat: 完善单价核对 Agent` 或 `test: 增加报价版本回归用例`。

## PR 要求

- 说明对应的组员分工和修改文件。
- 写明测试命令和结果。
- 说明输入、输出、失败处理和人工复核路径。
- 不把令牌、密码、真实业务数据或个人隐私提交到仓库。
- PR 必须通过 CI，并由组长或指定成员审核后才能合并。
