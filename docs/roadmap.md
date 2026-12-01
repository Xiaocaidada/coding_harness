# 阶段规划（Roadmap）

> 状态：M0、M1、M3、M4 已完成；M2 A/B 未达退出标准、未打 tag；M5 已完成（planner 未保留，未打 tag）；v0.2 已完成（tag v0.2.0）。本文件是阶段范围与退出标准的唯一事实源；README 只做摘要。

## 规划原则

1. **每个阶段交付一个可演示的纵向切片**，不是一组按架构图切好的空目录。
2. **每个阶段以可评测收尾**：有固定任务集、有数字、有失败归因，否则不进入下一阶段。
3. **原始 run 数据只落 `runs/`**（gitignored），不提交；阶段结论写回本文件或规范。
4. **没有评测证据的功能不进入下一阶段**；多 Agent、RAG 等能力必须先证明增量。
5. 规范与代码冲突时，先改规范，再改代码。

## 总览

| 阶段 | 目标 | 状态 | 核心交付 |
|---|---|---|---|
| M0 | 测量基础 | 已完成 | 规范、schema、12 题、Docker 评分、trace、假 agent、baseline 运行时 |
| M1 | 单机闭环 | 已完成 | 状态恢复、审批/策略、预算/成本、grade 容器 patch、`k=3` baseline |
| M2 | 上下文工程 | A/B 完成，未达退出标准 | 真 tokenizer、检索、压缩、缓存命中度量 |
| M3 | 可靠与安全 | 已完成（能力结论限于 6 题 probe） | 安全基线、沙箱加固、20 dev + 10 holdout、flaky 隔离 |
| M4 | 平台化 | 已完成 | 多会话、API/daemon、可观测性 |
| M5 | 差异化 | 已完成（planner 未保留，未打 tag） | 子 Agent、RAG、模型路由，逐项做消融 |
| v0.2 | 内部质量 | 已完成（tag v0.2.0） | 模块拆分、CI、覆盖率、lint/type、Docker smoke |

---

## M0 — 测量基础（已完成）

**目标**：先证明评分器能正确区分全错与全对，再相信任何中间分数。

**交付**

- 三份规范：`docs/specs/eval.md`、`context-envelope.md`、`trace-schema.md`
- 三份机器契约：`docs/schemas/task.schema.json`、`envelope.schema.json`、`trace.schema.json`
- 12 道不可变任务：`tasks/`，覆盖 7 类、3 种评分模式
- Docker 求解/评分流水线、确定性假 agent、trace recorder、baseline 运行时

**退出标准（已验证）**

- `noop` 假 agent：0/12 resolved
- `reference` 假 agent：12/12 resolved
- 12 份 manifest 全部通过 `task.schema.json`
- 单元测试通过
- 历史模型 run 数据已清除，不作为 M1 的起点数字

---

## M1 — 单机闭环（已完成）

**目标**：一个可中断、可恢复、可审批、可归因的单 Agent 运行时，仍由同一套评测仪器度量。

详细切片、验收标准与实施顺序见 [`plans/m1.md`](plans/m1.md)。

### M1.0 基线重置与测量闭环

- 用本地 qwen3-8b 做单题 smoke（链路、工具调用、trace、评分）
- 经用户批准后，用 `CLAUDE.md` 指定的云端模型跑 `k=3` 全量 baseline
- 输出只写 `runs/`；仓库只保留结论与配置摘要，不保留原始 trace
- 退出：`config.json` / `results.jsonl` / `report.md` 齐全，`infra_error = 0`，报告 `pass@1` 与 `pass^3`

### M1.1 状态与恢复

- 会话目录与 SQLite checkpoint（每步落盘）
- 进程中断后 `resume`，从最后确认的 step 继续
- 已执行工具调用的幂等保护，避免恢复时重复副作用
- 退出：运行中 kill 后可恢复完成；trace 的 `seq` 连续或有显式分段标记

### M1.2 审批与策略

- `allow` / `ask` / `deny` 三档决策
- 路径与命令规则：只允许任务 `allowed_paths` 内写入；危险命令默认询问
- 审批事件写入 trace：`policy.decision`、`approval.requested`、`approval.resolved`
- 退出：越界写入被拒绝且 trace 可查；策略单元测试覆盖 allow/ask/deny

### M1.3 可靠性与成本

- 模型调用重试与错误分类：429/5xx/超时可重试，其余进 `infra_error`
- 预算余量检查与截断告警（质量型上下文压缩放到 M2）
- patch 应用移入 grade 容器，去掉宿主机准备步骤
- `pricing_version` 与成本字段
- 退出：评分阶段不再在宿主机改工作区；成本可聚合；无未分类 `infra_error`

### M1 退出闸门

- M1.0–M1.5 全部满足
- `k=3` 全量 baseline 有 `pass@1` / `pass^3`，并记录模型版本与参数
- 单元测试与一次端到端 self-check 通过
- 文档更新，打 tag `m1`

**M1 明确不做**：多 Agent、RAG、Web UI、多语言任务、平台化部署。

---

## M2 — 上下文工程

**目标**：让上下文构造从“能拼出来”变成“可度量地更好”。

详细切片、指标定义与验收标准见 [`plans/m2.md`](plans/m2.md)。

已确认决策：精确 tokenizer + 校准回退；Python AST + 词法 BM25；规则化抽取压缩；A/B 用 DeepSeek（待 `CLAUDE.md` 配置）。

- 接入模型对应 tokenizer，替换 `heuristic:chars4`
- 检索与 repo map 的真实排序信号
- history / tool_results 的抽取式压缩与失效策略
- 缓存命中率、截断率、压缩次数进入报告
- 退出：在同一任务集上做 A/B，配对比较显示至少一个类别的可复现提升；否则回退

---

## M3 — 可靠与安全

**目标**：从单机 demo 变成可长期运行的评测与运行时。

详细切片、安全清单与 holdout 纪律见 [`plans/m3.md`](plans/m3.md)。

已确认决策：安全基线优先；20 dev + 10 holdout；合成 + 少量 OSS；本地为主，云端最多一次 `k=3`。

- 任务集扩到 30 题（20 dev + 10 holdout）
- flaky 隔离与重跑规则
- 策略引擎独立于 loop；沙箱网络与文件边界加固
- 安全审查：路径穿越、命令注入、密钥落盘、trace 脱敏
- 退出：30 题 + holdout 报告；安全审查无 CRITICAL；`infra_error` 低于 5%

**收尾记录（2026-11-30）**：按用户决定，不补跑全量 dev `k=3` 与 holdout 模型 run；M3 以安全审查、30 题任务集、6 题 DeepSeek probe（`run_20261130_124451_d7df`）收尾，打 tag `m3`。holdout 仅做 `reference` 自检，因此本阶段没有 holdout 能力数字。详见 [`plans/m3.md`](plans/m3.md) 的 M3.3 记录。

---

## M4 — 平台化

**目标**：多会话、可观测、可被其他客户端调用。

详细切片、API 契约与安全默认值见 [`plans/m4.md`](plans/m4.md)。

已确认决策：daemon + API 优先；HTTP 层用 FastAPI + uvicorn；工具只做本地 ToolRegistry，MCP 留 M5；只做单机本地平台化。

- 会话存储与多会话隔离
- 本地 API / daemon 入口（CLI 仍是一等公民）
- 指标导出：每步延迟、token、工具错误、审批次数
- 插件式工具注册
- 退出：两个客户端共用同一运行时；会话互不污染；指标可查询

**完成记录（2026-11-30）**：M4.0–M4.5 全部完成。dev `noop` 0/20、`reference` 20/20；真实 daemon 双客户端并发、`/metrics` 对账、重启 `resume`、真实审批与取消均通过。详见 [`plans/m4.md`](plans/m4.md) 的 M4.5 验收记录。

---

## M5 — 差异化

**目标**：在评测证明有效的前提下增加能力，而不是堆组件。

详细切片、消融协议与统计门槛见 [`plans/m5.md`](plans/m5.md)。

已确认决策：第一能力为子 Agent 分解；6 题 ×3/臂；成功门槛为 McNemar p<0.1 且 bootstrap 95% CI 不跨 0；本轮只做一个能力。

- 子 Agent 与任务分解
- 代码检索增强（RAG）
- 模型路由（简单任务本地、复杂任务云端）
- 每项能力必须有同任务集消融；无提升则记录 ADR 并砍掉

**收尾记录（2026-11-30）**：planner+executor 消融未通过门槛（delta `-0.111`，McNemar `p=0.7266`，95% CI `[-0.389,+0.167]`）；planner 仅保留为显式 `--planner` 实验选项，默认关闭，不创建 `m5` tag。详见 [`adr/0001-m5-planner-not-retained.md`](adr/0001-m5-planner-not-retained.md)。

---

## v0.2 — 内部质量

**目标**：把 v0.1 整理成可维护、可持续验证的代码库，不新增 Agent 能力、不跑模型。

详细切片、CI 设计与门禁见 [`plans/v0.2.md`](plans/v0.2.md)。

- 质量基线：pytest-cov、ruff、mypy、覆盖率
- Loop / Service / Runner / Trace 拆分，行为保持
- CI：pytest + schema + Docker 单题 `noop`/`reference`
- 收尾：覆盖率/lint/type 门禁，tag `v0.2.0`（仅源码）

---

## 阶段门禁清单

每个阶段收尾时必须逐项确认：

- [ ] 交付物在仓库中可定位（代码、任务、文档）
- [ ] 单元/集成测试通过
- [ ] 一次端到端评测通过，`infra_error` 可解释
- [ ] 结论写明模型版本、参数、任务集版本、harness commit
- [ ] 规范与 README 已同步
- [ ] 打阶段 tag

## 数据纪律

- 任务按 `task_version` 不可变；改隐藏测试、参考修复、允许路径或预算必须升版本。
- `runs/` 只存本地产物，不提交；需要长期保留的证据先脱敏，再决定是否入库。
- 模型版本与参数写入 run config；跨模型结论只作描述，除非同任务集、同 harness commit。
- 云端模型只在复杂测试使用，且使用前询问。