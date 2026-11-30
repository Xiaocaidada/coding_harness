# 架构与边界

本项目是 **coding agent harness**，不是完整 Agent 平台。目标态参考图见
[`assets/agent-platform-architecture.svg`](assets/agent-platform-architecture.svg)（8 层、50+ 组件）；
它用于长期取舍，**不是 v0.1 的施工图**。

v0.1 只做一条纵向切片：需求 → 读代码 → 计划 → 改文件 → 跑测试 → 修 → diff → 审批后应用。

## v0.1 四层

| 层 | 职责 | 当前代码 |
|---|---|---|
| 入口 | CLI、命令解析、运行参数 | `src/coding_harness/eval/cli.py` |
| Agent 运行时 | 循环、状态、上下文构造、模型网关 | `src/coding_harness/runtime/` |
| 工具与沙箱 | 文件/补丁/测试/命令工具，注册表与插件，Docker 隔离 | `runtime/tool_registry.py`、`runtime/tools.py`、`eval/sandbox.py` |
| 状态与数据 | 任务、workspace、trace、run 产物 | `eval/workspace.py`、`runtime/trace.py`、`runs/` |

> M4.1 起，`service/` 提供会话服务边界（注册表、workspace 租约、事件回放）；M4.2 起 `daemon/` 通过 FastAPI 暴露同一服务，评测与 daemon 共用执行路径。它们不改变上述四层的依赖方向。

两条横切面：

- **评测面**：`src/coding_harness/eval/`。任务加载、求解、评分、报告都在这里，独立于运行时实现。
- **可观测面**：trace。运行时每一步都写只追加事件，评测结果从 trace 聚合，不依赖 agent 自报。

## 数据流

```
tasks/<id>/task.yaml
        │
        ▼
  copy_repo → solve 容器 / baseline loop
        │              │
        │              ├── patch（文件改动）
        │              └── trace（events.jsonl + blobs）
        ▼
  grade 容器（全新 base + patch + hidden tests/mutants）
        │
        ▼
  results.jsonl → report.md
```

## 有意的缺口

以下能力在目标态图里有，但 v0.1 明确不做；过早引入会让项目变成半成品集合：

- SSO、多租户、计费
- Kubernetes、服务网格
- Vault / 自研密钥服务
- 自研实时网关、向量数据库
- Web UI、IDE 插件

## 生长规则

1. 包按依赖逆向生长，不按架构图预先切目录。
2. 新能力先问：属于哪一层？能否独立演示？是否有评测证明其价值？
3. 跨层捷径只允许在 M1 前存在，并记录在 `specs/eval.md` 的“已知偏差”中。