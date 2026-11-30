# ADR 0001: 不保留 planner 子 Agent（M5）

- 状态：Accepted
- 日期：2026-11-30
- 决策者：项目维护者

## 背景

M5 的唯一能力假设是：只读 planner 产出的结构化计划，能减少 executor 的无效探索，在相同总预算下提升跨文件、多步调试与 feature 任务的解决率。

预先冻结的协议：

- 6 题：`py-bugfix-0007`、`py-bugfix-cross-0001`、`py-bugfix-local-0002`、`py-debug-0001`、`py-feature-0002`、`py-test-0001`
- 每题 3 次；A 单 Agent，B planner+executor
- 模型 `deepseek-v4.1-flash-1017`，temperature 0，max_output 4096，max_steps 18，context 65536
- 两臂总预算相同；planner 消耗从题目预算扣除
- 成功门槛：McNemar `p<0.1` 且 bootstrap 95% CI 下界 > 0

## 结果

第一次 A/B 中 B 臂 planner 有 12/18 次回退，全部为 “no JSON object”，输出恰好 2048 tokens（2 次 × 1024）。根因是 planner 的 1024 输出上限被 thinking 占满，计划 JSON 被截断；该次 B 结果判为无效。

修复（`a892ea3`）：planner `max_output_tokens=4096` 且强制 `no_think`。其余 executor 行为不变。

修复后 B 臂重跑（A 保持 `721409e`，A 不执行 planner 路径）：

| 指标 | A | B |
|---|---|---|
| resolved | 12/18 | 10/18 |
| resolved rate | 66.7% | 55.6% |
| pass@3 | 1/6 | 2/6 |
| tokens in / out | 455,985 / 65,568 | 451,686 / 97,856 |
| planner valid | n/a | 18/18 |
| infra_error | 0 | 0 |

配对比较：

- delta（B-A）：`-0.111`
- discordant：A-only 5，B-only 3，both 7，neither 3
- McNemar 精确 p：`0.7266`
- bootstrap 95% CI：`[-0.389, +0.167]`

## 决策

**不保留 planner 作为默认能力。**

- 未达到 `p<0.1` 且 CI 下界 > 0 的门槛
- 主终点 resolved rate 下降；`pass@3` 的 +1/6 不足以抵消
- 6 题样本与 4–5/6 flaky 使小效应不可分辨；但即使按方向性结果，也没有“值得默认开启”的证据
- `--planner` 保留为显式实验选项，默认关闭，用于复现与后续研究
- 不打 `m5` tag；按 M2 先例，负结果不伪装成通过阶段

## 备选方案

| 方案 | 未采用原因 |
|---|---|
| 重跑 A+B 同 commit | 成本更高；A 不执行 planner 路径，修复仅影响 B 的 planner 配置 |
| 增大样本到 10 题 ×3 | 预算更高；当前方向性结果不支持继续投入 |
| 改为带只读工具的 planner | 复杂度更高；先验证计划本身，当前计划已 18/18 有效却未提升 |
| 加 reviewer 子 Agent | 超出本轮“只做一个能力”的范围 |

## 影响

- planner 代码保留在 `runtime/planner.py`，由 `--planner` 显式启用；默认路径不加载
- `plan` 分区保留在 ContextEnvelope 中，无计划时为空，A 臂行为不变
- M5 以负结果收尾；不创建 `m5` tag
- 后续若重试，应优先：更大且稳定的任务子集、工具型 planner、或计划质量度量（而不是只测端到端）

## 证据

- A：`runs/m5_ab/run_20261130_141835_0f37`（commit `721409e`）
- B（修复后）：`runs/m5_ab/run_20261130_144907_8c47`（commit `a892ea3`）
- 对比：`runs/m5_ab/comparison.md`
- 原始 run 数据在 `runs/`，不提交