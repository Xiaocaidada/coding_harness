# 评测任务

每个子目录是一道**不可变任务**。目录名即 `task.id`。

## 目录结构

```
tasks/<task_id>/
├── task.yaml              # manifest（契约见 docs/schemas/task.schema.json）
├── patches/
│   ├── <id>-hidden.patch  # 评分阶段才应用的隐藏测试
│   ├── <id>-gold.patch    # 参考修复（仅 reference 假 agent 使用）
│   └── mutants/           # mode=mutation 时的变异体
├── repo/                  # base 仓库快照（不含 .git）
└── reference_tests/       # mode=mutation 时的参考测试
```

`mode=answers` 的任务没有 patches，只要求 `expected_answers`。

## 规则

1. 改隐藏测试、参考修复、允许路径或预算，必须 `task_version += 1`，并更新 `test_patch_sha256`。
2. `repo/` 是快照，不提交 `.git`；评测时由 `copy_repo()` 重新初始化。
3. issue 只描述用户可见现象，不写文件名或解法。
4. 新增任务后运行 `python -m coding_harness.eval validate` 校验全部 manifest。
5. 原始求解结果不写回任务目录；run 产物统一落在仓库根的 `runs/`。
6. 任务分 `dev`（20 题）与 `holdout`（10 题）；`run` 默认 `--split dev`，holdout 只在阶段验收显式运行。
7. `holdout` 结果不参与调参；用 holdout 调过一次即作废并替换。