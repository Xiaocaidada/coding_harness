# 文档索引

本目录只放设计、契约与阶段规划。可执行数据在仓库根的 `tasks/`。

| 文档 | 内容 | 何时读 |
|---|---|---|
| [`roadmap.md`](roadmap.md) | M0–M5 阶段范围、交付物、退出标准 | 开始任何新工作前 |
| [`plans/m1.md`](plans/m1.md) | M1 切片划分、验收标准、实施顺序 | 开始 M1 工作前 |
| [`plans/m2.md`](plans/m2.md) | M2 上下文工程切片、指标定义、A/B 方案 | 开始 M2 工作前 |
| [`plans/m3.md`](plans/m3.md) | M3 安全基线、30 题与 holdout、flaky 方案 | 开始 M3 工作前 |
| [`plans/m4.md`](plans/m4.md) | M4 服务化、多会话、API/daemon、可观测性 | 开始 M4 工作前 |
| [`plans/m5.md`](plans/m5.md) | M5 子 Agent 分解、消融协议与统计门槛 | 开始 M5 工作前 |
| [`adr/0001-m5-planner-not-retained.md`](adr/0001-m5-planner-not-retained.md) | M5 planner 未通过门槛的决策记录 | 讨论 planner/子 Agent 时 |
| [`plans/v0.2.md`](plans/v0.2.md) | v0.2 内部质量、拆分、CI 与门禁 | 开始 v0.2 工作前 |
| [`security/threat-model.md`](security/threat-model.md) | 信任边界、威胁与控制、容器基线 | 改沙箱/工具/策略时 |
| [`architecture.md`](architecture.md) | v0.1 四层边界与目标态参考 | 判断新功能属于哪一层 |
| [`specs/eval.md`](specs/eval.md) | 任务模型、评分协议、统计口径、run 产物 | 改评测或任务时 |
| [`specs/context-envelope.md`](specs/context-envelope.md) | 13 分区 envelope、预算、缓存哈希 | 改上下文构造时 |
| [`specs/trace-schema.md`](specs/trace-schema.md) | 只追加事件、blob、回放 | 改运行时或归因时 |
| [`schemas/task.schema.json`](schemas/task.schema.json) | 任务 manifest 契约 | 新增/修改任务时 |
| [`schemas/envelope.schema.json`](schemas/envelope.schema.json) | envelope 契约 | 改 envelope 输出时 |
| [`schemas/trace.schema.json`](schemas/trace.schema.json) | trace 单事件契约 | 改 trace 写入时 |
| [`assets/agent-platform-architecture.svg`](assets/agent-platform-architecture.svg) | 8 层目标态参考架构 | 做长期取舍时 |

## 约定

1. 规范是唯一事实源；代码与规范冲突时先改规范。
2. `tasks/` 中的任务按 `task_version` 不可变。
3. `runs/` 是本地输出，不入库；文档只写结论，不写原始数据。
4. 每份阶段结论必须带模型版本、参数、任务集版本与 harness commit。