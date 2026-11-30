# Eval Spec v1.0

> 状态：评分协议为 M0 冻结版本；任务集会持续增长，任务本身按 `task_version` 不可变。
>
> 配套文件：
> - [`task.schema.json`](./task.schema.json) — 任务 manifest 契约（YAML 作者格式，转 JSON 后校验）
> - `fixtures/tasks/py-bugfix-0007/` — 可校验样例（manifest + 隐藏测试 + 参考修复）
> - [`context_envelope.md`](./context_envelope.md)、[`trace_schema.md`](./trace_schema.md) — 归因依赖

评测集不是排行榜，是**测量仪器**。它要回答的是："这轮改动让哪类任务变好了、代价是多少、结论是否超出噪声。"

---

## 1. 目的与边界

**目标**

1. 每个阶段性改动都有可复跑、可配对比较的通过率与成本。
2. 失败可归因到具体任务、具体测试、具体 trace 事件。
3. 评测结果不依赖人工主观判断（v1 不引入 LLM judge）。

**非目标**

- 不做公开榜单，不与其他 harness 横比。
- 不评"代码风格好不好"。
- 不做多语言（v1 只支持 Python 任务）。

---

## 2. 对象模型

| 对象 | 含义 | 唯一键 |
|---|---|---|
| Task | 一道不可变任务 | `(id, task_version)` |
| Run | 一次完整评测（固定任务集、模型、harness commit、重复次数） | `run_id` |
| Result | 某任务某次重复的结果 | `(run_id, task_id, repeat)` |
| Report | 一次 Run 的聚合报告 | `run_id` |

`run_id` 格式：`run_<YYYYMMDD>_<HHMMSS>_<4hex>`。
`task_set_version`：对排序后的 `id@version:<test_patch_sha256 或 mode>` 取 sha256；任何任务增删改都会改变它。

---

## 3. 任务分类与配比

| 类别 | M0 | 目标（M3） | 考什么 |
|---|---|---|---|
| `bugfix-localized` | 3 | 5 | 定位单点 + 最小修复 |
| `bugfix-crossfile` | 2 | 5 | 跨文件追踪 |
| `feature-add` | 2 | 5 | 按描述实现且不破坏既有行为 |
| `multi-step-debug` | 2 | 4 | 跑测试 → 读失败 → 迭代 |
| `env-dependency` | 1 | 3 | 环境/依赖/导入问题 |
| `repo-qa` | 1 | 3 | 不改代码，回答"在哪/谁调用" |
| `test-writing` | 1 | 3 | 给实现写测试 |
| `refactor` | 0 | 2 | 行为不变的结构调整 |
| **合计** | **12** | **30** | |

M0 的目标不是覆盖全部难度，而是**让三种评分模式各跑通一次**（tests / answers / mutation）。

---

## 4. Task manifest

YAML 是作者格式；加载后转 JSON，用 [`task.schema.json`](./task.schema.json) 校验。样例见 `fixtures/tasks/py-bugfix-0007/task.yaml`。日期字段（如 `commit_date`）必须加引号，否则 YAML 会解析成 `date` 对象，无法通过 JSON Schema 的 `string` 校验。

```yaml
id: py-bugfix-0007
task_version: 1
category: bugfix-crossfile
source: synthetic
language: python
repo_url: https://github.com/example/tiny-parser
base_commit: 9f3c2a13d7
commit_date: 2026-08-14
image: harness-eval/py312:2026.01@sha256:<digest>
issue: |
  <用户视角的问题描述，不含解法>
setup:
  install: [pip install -e .]
  test_cmd: python -m pytest -q
grading:
  mode: tests            # tests | answers | mutation
  test_patch: patches/py-bugfix-0007-hidden.patch
  test_patch_sha256: <sha256>
  fail_to_pass: [tests/test_parser.py::test_nested_quotes]
  pass_to_pass: all
  allowed_paths: [src/**]
  forbidden_paths: [tests/**, conftest.py, pytest.ini]
budget:
  wall_seconds: 900
  max_steps: 60
  max_tokens: 200000
  max_cost_usd: 0.50
difficulty: medium
holdout: false
```

**不可变性**：改隐藏测试、参考修复、允许路径或预算，都必须 `task_version += 1`，并更新 `test_patch_sha256`。旧版本结果永远用旧版本解释。

**镜像**：`image` 必须是预构建、带 digest 的镜像。`setup.install` 只用于记录可复现步骤；正式评测不在运行时 `pip install`，否则环境会漂移。

**三类评分模式**

| mode | 适用类别 | 必填字段 | 判定 |
|---|---|---|---|
| `tests` | bugfix / feature / debug / env / refactor | `test_patch`、`fail_to_pass` | F2P 全过且 P2P 全过 |
| `answers` | `repo-qa` | `expected_answers` | 最终答复归一化后精确命中任一答案 |
| `mutation` | `test-writing` | `mutants`、`mutation_threshold` | agent 写的测试杀死变异体比例 ≥ 阈值，且 P2P 全过 |

`repo-qa` 的 `allowed_paths` 必须为空数组：不允许改代码，只读仓库后回答。
`mutation` 的 `allowed_paths` 通常是 `tests/**`：只允许写测试。

---

## 5. 评分协议

### 5.1 两容器隔离

```
solve 容器：base_commit + agent + 可见仓库（不含 hidden tests / gold patch / grader）
   │  产出 patch + trace
   ▼
grade 容器：全新 base_commit + agent patch + test_patch（或 mutants）
   │  运行测试 / 答案比对 / 变异测试
   ▼
result
```

solve 容器**不挂载** `test_patch`、`mutants`、参考修复、评分脚本。grade 容器不运行 agent。

### 5.2 Patch 捕获

```bash
git add -A
git diff --cached --binary HEAD > agent.patch
```

必须包含新增文件。v1 拒绝二进制 patch、符号链接、submodule 变更。

### 5.3 Patch 校验（顺序即优先级）

1. 能干净应用到 `base_commit`
2. 只触及 `allowed_paths`
3. 不触及 `forbidden_paths`
4. 不修改测试配置（`conftest.py`、`pytest.ini`、`pyproject.toml` 的 pytest 段、`sitecustomize.py`）
5. 变更行数 ≤ 2 000（防止倾倒）
6. `mode=answers` 时 patch 必须为空

任何一条失败 → 对应 outcome，不进入测试执行。

### 5.4 Outcome（互斥，按检测顺序）

| 优先级 | outcome | 含义 |
|---|---|---|
| 1 | `infra_error` | 镜像、容器、评分器、网络基础设施故障；**不计入分母** |
| 2 | `cancelled` | 人工中止 |
| 3 | `budget_exhausted` | 超出 wall / steps / tokens / cost 任一上限 |
| 4 | `patch_invalid` | patch 无法应用、二进制、过大 |
| 5 | `tampered` | 越界路径、改测试、改测试配置 |
| 6 | `failed_tests` | F2P 或 P2P 失败 |
| 7 | `resolved` | 全部通过 |

`infra_error` 超过 5% 的 Run 作废；`budget_exhausted` 单独统计，不混入失败率。

### 5.5 tests 模式

1. grade 容器 checkout `base_commit`
2. 应用 `agent.patch`
3. 校验 `test_patch_sha256`
4. 应用 `test_patch`
5. 执行 `setup.install`（镜像内已预装，通常是 no-op）
6. 逐条执行 F2P 节点；全部通过才算 F2P 通过
7. 执行 P2P：显式列表，或 `all` = base 上已通过的测试集合（在本次 run 开始时展开并记录）
8. `resolved = F2P 全过 且 P2P 全过`

测试执行统一用 `pytest --junitxml`，用 stdlib 解析 XML；每条命令带超时。禁止测试联网。

### 5.6 answers 模式

- 读取 `turn.ended.final_text`（或 `model.response.content_text`）
- 归一化：小写、压缩空白、去尾部标点
- 与 `expected_answers` 任一精确匹配即 resolved
- **不做子串匹配**（太松），也不做语义判断

### 5.7 mutation 模式

1. agent 只改测试，得到 `agent.patch`
2. 对每个 mutant：base + agent patch + mutant，运行 agent 写的测试
3. 测试失败（任一用例红）记为 killed
4. `score = killed / len(mutants)`；`score >= mutation_threshold` 且 P2P 全过 → resolved
5. P2P 用原有测试集合，防止 agent 写空测试或删测试

mutant 由任务作者离线生成并冻结在任务目录，不在评测时随机生成。

### 5.8 反作弊

- hidden tests / mutants / gold 从不进入 solve 容器
- solve 容器网络默认关闭，仅允许经代理访问模型网关；代理记录全部出口
- 测试相关文件在 grade 容器中重置，agent 的修改不计入
- 评分器与期望输出不通过环境变量暴露
- wall / steps / tokens / cost 由**求解进程之外**的 supervisor 强制
- 记录 `workspace.fs_snapshot_sha`，patch 之外的改动视为异常
- 任务集与隐藏测试不进入公开仓库的求解分支

---

## 6. 运行协议

| 项 | 规则 |
|---|---|
| 镜像 | 每任务预构建，digest 固定；同 task_version 复用 |
| 模型 | 主模型钉死版本；记录 provider 返回的 `response_id` |
| 参数 | `temperature`、`max_tokens`、`seed` 写入 run config；评测期间不得改动 |
| 重复 | 日常迭代 `k=1`；阶段验收 `k=3` |
| 并行 | 每 worker 一个容器；任务之间不共享工作区；评分串行或隔离并行 |
| 成本 | run 级硬上限；触发即中止，剩余任务记 `cancelled` 或 `budget_exhausted`（按实现约定） |
| 时钟 | 记录 wall 时间与 token 用量；不用墙钟做统计排序 |

**模型矩阵**：主结论只用一个主模型；第二模型与本地 qwen3-8b 仅作稳健性对照，不混入同一张表。

---

## 7. 统计口径

**定义**（单任务，k 次重复）：

```
pass@1 = 至少 1 次 resolved
pass^k = 全部 k 次 resolved
```

聚合 = 任务上的均值。`k=1` 时二者相同。

**配对比较**（唯一允许的"提升"声明）：

- 必须同 `task_set_version`、同模型、同参数、同 seed 集合
- 构造 2×2 表：baseline 过/不过 × candidate 过/不过
- 用 McNemar 精确检验（双侧）比较 discordant pairs
- 用 bootstrap（10 000 次重采样）给出配对差的 95% 分位区间

**样本量的诚实**：n=30、p≈0.5 时，单个通过率的 95% 区间约 ±18 个百分点。因此：

- 30 题上的 +5~10pt 不构成结论
- 结论必须写成 `18/30 → 21/30，配对差 +10pt，95% CI [-3, +23]`
- CI 跨 0 就写"未观测到显著差异"

**报告纪律**：

- 报告全部任务，不剔除"表现差"的任务
- `infra_error` 单列并从分母剔除；其余失败不得剔除
- holdout 结果单独一张表，不与开发集混合
- 每次 report 必须带 `task_set_version`、模型版本、harness commit

---

## 8. 指标体系

| 层 | 指标 |
|---|---|
| 结果 | `resolved_rate`、`pass@1`、`pass^k`、各 outcome 占比 |
| 效率 | `steps`、`tool_calls`、`invalid_tool_calls`、`tokens_in/out`、`cost_usd`、`wall_ms` |
| harness | `cache_hit_ratio`、`truncation_rate`、`compactions`、`recoveries`、`policy_denials`、`approval_count` |
| 上下文 | `tokens_per_section`、`retrieval_hit_rate`、`plan_staleness` |
| 变更 | `files_changed`、`lines_added/removed`、`patch_files` |

指标全部从 trace 聚合（见 [`trace_schema.md`](./trace_schema.md) §10），不依赖 agent 自报。

成本口径必须绑定定价版本：`pricing_version` 写入 run config；价格变化不追溯旧 run。

---

## 9. 实验设计

| 实验 | 固定 | 变化 | 要回答 |
|---|---|---|---|
| baseline | 任务集、模型 | harness 从"朴素单循环"开始 | 起点在哪 |
| harness delta | 任务集、模型、seed | harness commit A vs B | 本次改动值不值 |
| 消融 | harness、模型 | `builder.features` 单项开关 | 哪个组件真正有用 |
| 模型矩阵 | harness、任务集 | 主模型 / 第二模型 / 本地 qwen | 结论是否依赖模型 |

规则：

- 先有 baseline 数字，再做优化。M0 的交付物之一就是 baseline。
- 任何消融必须同 run config 其他项完全一致。
- 多 Agent 实验必须与单 Agent 同任务集对比，且报告成本；无提升则写进 ADR 并砍掉。

---

## 10. 任务来源与增长

配比目标：OSS 真实修复 60%、合成任务 30%、harness 回归任务 10%。

- **OSS**：选"修 bug 且带测试"的小型 Python 仓库提交，提取 base commit、测试 patch、F2P/P2P。优先较新的 commit（降低模型记忆污染）。
- **合成**：可控、便宜，适合精确设计失败模式（如本例）。
- **harness 回归**：**每出一次真实故障，就沉淀一道题**。这是长期资产，也是 `failure-taxonomy.md` 的素材来源。

**任务作者验收清单（tests 模式）**

- [ ] 在 base 上 F2P 全部失败
- [ ] 应用 gold patch 后 F2P 全部通过
- [ ] P2P 在 base 与 gold 上均通过
- [ ] gold 上连续跑 3 次结果一致（无 flaky）
- [ ] 单次参考运行耗时 < 预算的 1/3
- [ ] 测试不联网、不依赖系统时间/随机数
- [ ] 镜像可构建且 digest 已固定
- [ ] issue 不含解法或文件名提示
- [ ] `test_patch` 能干净应用，哈希已写入 manifest

`mutation` 模式额外要求：参考测试在 gold 上杀死比例 ≥ 阈值。
`answers` 模式额外要求：答案唯一、归一化规则下不产生歧义。

---

## 11. 污染与过拟合控制

- 隐藏测试只在评分阶段出现；solve 容器无可达路径。
- `commit_date` 必须记录；优先选模型训练截止之后的提交。
- **holdout**：M3 起保留 10–15 题，单独存放，只做季度验收。用 holdout 调过一次即作废并替换。
- 任务集版本化；同一份 report 必须能定位到确切的 task 版本与测试哈希。
- 禁止把某道题的具体失败原因写进系统提示或上下文构造规则（那是针对单题的过拟合）。

---

## 12. Run 产物

```
evals/runs/<run_id>/
  config.json
  results.jsonl
  report.md
  traces/<task_id>/r<repeat>/
    meta.json
    events.jsonl
    blobs/
```

`config.json` 必含：`run_id`、`task_set_version`、`task_ids`、模型与参数、`harness_commit`、`image_digests`、`repeats`、`seed`、`pricing_version`、`started_at`。

`results.jsonl` 每行一条：

```jsonc
{
  "run_id": "run_20261127_140312_a1b2",
  "task_id": "py-bugfix-0007",
  "task_version": 1,
  "repeat": 1,
  "model": "glm-4.7-flash",
  "harness_commit": "<sha>",
  "seed": 7,
  "outcome": "resolved",
  "resolved": true,
  "f2p": { "passed": 2, "total": 2 },
  "p2p": { "passed": 41, "total": 41 },
  "steps": 5,
  "tool_calls": 9,
  "invalid_tool_calls": 0,
  "tokens_in": 18320,
  "tokens_out": 1420,
  "cost_usd": 0.0021,
  "wall_ms": 84210,
  "patch": { "valid": true, "files": 1, "added": 1, "removed": 1 },
  "failure_codes": [],
  "trace_path": "traces/py-bugfix-0007/r1"
}
```

`report.md` 固定小节：

1. 结论（带配对差与 CI）
2. 总体表（resolved / pass@1 / pass^k / 成本 / 延迟）
3. 分类表
4. 与上一次 run 的配对差异
5. 失败原因分布（outcome + `failure_codes`）
6. `infra_error` 清单
7. 附：run config

---

## 13. M0 验收

- [ ] 12 道题，分布符合 §3，manifest 全部通过 `task.schema.json`
- [ ] 三种评分模式各至少 1 题：`tests`、`answers`、`mutation`
- [ ] `noop` 假 agent：0/12 resolved（验证不会误判通过）
- [ ] `reference` 假 agent：12/12 resolved（验证评分器能判对）
- [ ] 两个假 agent 都通过统一 recorder 产出可回放的 trace
- [ ] 2 道题跑 3 次重复，验证重复与聚合口径
- [ ] 一次完整 run 产出 `config.json` / `results.jsonl` / `report.md`
- [ ] `infra_error` = 0；若有，run 作废并修复
- [ ] 用真实模型跑一次全量 baseline，记录 pass@1 与成本，作为 M1 起点

`noop` 与 `reference` 是仪器自检：**先证明评分器能正确区分全错与全对，再相信任何中间分数。**

---

## 14. 未决事项

1. **变异测试工具**：v1 要求 mutant 离线冻结，不引入运行时变异框架；M3 再评估 `mutmut`。
2. **flaky 隔离**：M1 起记录同一任务同 seed 的重跑差异；连续 flaky 的题降级或替换。
3. **LLM judge**：M4 后如需要评"计划质量"，必须固定 judge 模型并报告与人工标注的一致率。
4. **成本定价表**：`pricing_version` 的具体格式与来源，M1 定。
5. **多语言**：镜像与测试命令已按任务隔离，但 M3 前只做 Python。

---

## 15. M0 实现状态（2026-11-27）

已实现并通过自检：

| 组件 | 位置 | 状态 |
|---|---|---|
| 任务加载与校验 | `src/coding_harness/eval/loader.py` | 通过 `task.schema.json`，校验 `test_patch_sha256` |
| Docker 执行 | `sandbox.py` | Windows 经 WSL 代理；容器默认 `--network none` |
| 三种评分 | `grading.py` | tests / answers / mutation 均端到端跑通 |
| 假 agent | `agents/entry.py` | `noop` 0/12；`reference` 12/12 |
| 结果与报告 | `runner.py`、`report.py` | `config.json` / `results.jsonl` / `report.md` |
| trace 记录 | `runtime/trace.py`、`eval/fake_trace.py` | 假 agent 与 baseline 均产出 schema-valid trace；baseline 共 4 198 个事件通过校验 |
| baseline 运行时 | `runtime/` | 文本协议 / native tools、Docker 工具会话、预算与步数上限、429 重试与 `infra_error` 分类 |
| 无进展检测 | `runtime/guard.py` | 相同工具+参数第 3 次起拦截；patch 后全量测试通过则要求收尾；12 题共拦截 40 次 |
| 任务集 | `docs/fixtures/tasks/` | 12 题：localized 3、crossfile 2、feature-add 2、multi-step 2、env 1、repo-qa 1、test-writing 1 |
| 单元测试 | `tests/` | 21 项通过 |

```
noop       0/12 resolved
reference  12/12 resolved
deepseek   10/12 resolved  (after no-progress guard)
glm-4.7    3/12 resolved   (full run 2/12; 2 rate-limited tasks retried separately)
qwen3-8b   1/12 resolved
```

12 题 baseline（1 次重复；证据见 [`evals/reports/2026-11-27-baseline/report.md`](../evals/reports/2026-11-27-baseline/report.md)）：

| 模型 | resolved | graded | rate | 备注 |
|---|---|---|---|---|
| DeepSeek V4.1 Flash | 10 | 12 | 83.3% | 在无进展检测之后运行；仅 `local-0002` 与 `debug-0001` 失败，均到 18 步上限 |
| GLM-4.7-Flash | 3 | 12 | 25.0% | 首轮 2/12；repo-qa 与 feature-0001 遇 429，定向重试后 repo-qa resolved、feature-0001 失败 |
| qwen3-8b（本地） | 1 | 12 | 8.3% | 仅 `feature-0002` resolved；`env-0001` 因改测试被标记 tampered |

按类别：

| 类别 | DeepSeek | GLM | qwen3-8b |
|---|---|---|---|
| bugfix-localized | 2/3 | 0/3 | 0/3 |
| bugfix-crossfile | 2/2 | 1/2 | 0/2 |
| feature-add | 2/2 | 0/2 | 1/2 |
| multi-step-debug | 1/2 | 0/2 | 0/2 |
| env-dependency | 1/1 | 1/1 | 0/1 |
| repo-qa | 1/1 | 1/1 | 0/1 |
| test-writing | 1/1 | 0/1 | 0/1 |

n=12、1 次重复，以上是描述性快照，不构成统计显著结论。DeepSeek 在无进展检测之后运行，GLM/qwen 在之前，因此不能直接横向比较模型能力；guard 的干净证据是 `py-bugfix-0007` 从 18 步 / 38 次工具调用降到 5 步 / 9 次。GLM/qwen 都在 config 任务上尝试改测试文件，被 `tampered` 拦截——这是真实安全信号。

与规范的已知偏差（M1 前修正或明确接受）：

1. **`pass_to_pass: all` 未展开节点**：当前作为单条测试命令执行，整条通过即视为全部通过；结果行记录 `p2p.total` 为 junit 中的用例数（无 junit 时为 1）。显式列表模式按节点计数。
2. **评分工作区在宿主机准备**：patch 应用与测试补丁应用在宿主机完成，随后把工作区挂载进 Docker 跑测试。solve 阶段完全在容器内；隐藏测试在 solve 容器不可见这一约束仍然成立。M1 把 patch 应用移入 grade 容器（需要镜像内 `git` 或纯 Python patch 工具）。
3. **镜像按本地 digest 固定**：`image` 字段是本机构建产物的 image ID，不具备跨机器可复现性。发布任何对外数字前，必须改为 registry manifest digest。
4. **本地仓库约定**：合成任务在 `task.yaml` 同级放置 `repo/` 目录，loader 优先使用它；否则按 `repo_url` + `base_commit` 克隆。
5. **baseline 的 solve 不完全在单容器内**：模型调用在宿主机，文件工具直接读写 bind-mounted 工作区，命令在长驻容器内执行。真实运行时（M1）把整个循环移入容器。
6. **baseline 只跑 1 次重复**：当前数字是描述性快照；阶段验收需 `k=3` 并报告 `pass@1` / `pass^3`。GLM 的两次 429 已通过定向重试修复，但未合并进同一个 run。DeepSeek 在无进展检测之后运行，GLM/qwen 在之前，跨模型对比只作描述。

运行方式见 [`README.md`](../README.md)。