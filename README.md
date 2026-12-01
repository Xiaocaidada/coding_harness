# coding_harness

以评测为起点的 coding agent harness：先建立可复现的测量仪器，再迭代运行时。

当前阶段：M0、M1、M3、M4 已完成；M2 A/B 未达退出标准；M5 已完成（planner 未保留，未打 tag）；v0.2 已完成（tag `v0.2.0`，仅源码发布）。M3 能力结论限于 6 题 DeepSeek probe。阶段规划见 [docs/roadmap.md](docs/roadmap.md)，M1 记录见 [docs/plans/m1.md](docs/plans/m1.md)，M2 记录见 [docs/plans/m2.md](docs/plans/m2.md)，M3 记录见 [docs/plans/m3.md](docs/plans/m3.md)，M4 记录见 [docs/plans/m4.md](docs/plans/m4.md)，M5 记录见 [docs/plans/m5.md](docs/plans/m5.md)，v0.2 计划见 [docs/plans/v0.2.md](docs/plans/v0.2.md)。

## 目录

```text
docs/          规范、schema、阶段规划
tasks/         30 道不可变评测任务（20 dev + 10 holdout）
docker/        评测镜像
src/           runtime 与 eval
tests/         单元与契约测试
runs/          本地运行产物（gitignored）
state/         会话注册、租约与 daemon 状态（gitignored）
```

## 快速开始

需要 Python 3.12+ 与 Docker（Windows 通过 WSL 调用）。

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e ".[dev]"     # Windows
# source .venv/bin/activate && pip install -e ".[dev]"  # Linux/macOS

docker build -t coding-harness-eval-py312:m0 -f docker/eval-py312.Dockerfile .
docker image inspect coding-harness-eval-py312:m0 --format '{{.Id}}'
```

任务 manifest 中的镜像 digest 需与本机一致；换机器时更新 `tasks/*/task.yaml` 的 `image` 字段。

```bash
# 校验任务
python -m coding_harness.eval validate

# 仪器自检：应全部失败 / 全部通过
python -m coding_harness.eval run --agent noop --out runs
python -m coding_harness.eval run --agent reference --out runs

# holdout 只在阶段验收运行
python -m coding_harness.eval run --agent reference --split holdout

# 恢复被中断的 run（云端模型需同时传 --api-key-env）
python -m coding_harness.eval run --resume runs/<run_id> --api-key-env ALIYUN_API_KEY

# 工具策略：默认 full_auto；交互询问用 ask；严格拒绝用 deny
python -m coding_harness.eval run --agent baseline --approval-mode ask

# 工具插件（可选；插件是宿主可信代码，模型不能安装）
export HARNESS_TOOL_PLUGINS=demo_tools              # entry point allowlist
export HARNESS_TOOL_PLUGIN_PATH=/path/to/plugin.py  # 显式路径兜底

# 本地 daemon（FastAPI + SSE，默认只绑 127.0.0.1）
export HARNESS_API_TOKEN=change-me
python -m coding_harness.daemon --state-dir state --port 8765

# 另一个终端
curl -H "Authorization: Bearer $HARNESS_API_TOKEN" \
  http://127.0.0.1:8765/v1/sessions
curl -H "Authorization: Bearer $HARNESS_API_TOKEN" \
  http://127.0.0.1:8765/metrics

# 单元与契约测试（含 80% 覆盖率门禁）
python -m pytest --cov=coding_harness --cov-report=term-missing
```

预期：dev 上 `noop` 0/20、`reference` 20/20；holdout 仅在显式 `--split holdout` 时运行。

## 模型策略

| 场景 | 模型 |
|---|---|
| 简单测试、链路冒烟、提示迭代 | 本地 qwen3-8b（`192.168.29.100:8003`） |
| 复杂测试、能力 baseline、`k=3` | 云端模型（以 `CLAUDE.md` 为准，使用前询问） |

## 运行产物

输出在 `runs/<run_id>/`：

```text
config.json      # 任务集版本、模型、harness commit、seed
results.jsonl    # 每题每次重复一行
report.md        # 汇总、分类、失败原因
traces/          # 事件与 blob
workspaces/      # 求解工作区
grade/           # 评分工作区
```

`runs/` 不提交；仓库只保留规范、任务与代码。

## 文档

- [阶段规划](docs/roadmap.md)
- [M1 实施计划](docs/plans/m1.md)
- [M2 实施计划](docs/plans/m2.md)
- [M3 实施计划](docs/plans/m3.md)
- [v0.2.0 发布说明](docs/releases/v0.2.0.md)
- [架构与边界](docs/architecture.md)
- [ADR 0002：v0.2 质量重构](docs/adr/0002-v0.2-internal-quality-refactor.md)
- [评测规范](docs/specs/eval.md)
- [ContextEnvelope](docs/specs/context-envelope.md)
- [Trace Schema](docs/specs/trace-schema.md)
- [机器契约](docs/schemas/)