# Trace Schema v1.0

> 状态：结构冻结（1.x 只允许向后兼容的增量）。破坏性变更升 2.0。
>
> 配套文件：
> - [`trace.schema.json`](./trace.schema.json) — 单事件的机器契约（draft 2020-12）
> - [`fixtures/generate.py`](./fixtures/generate.py) — 确定性生成器
> - `fixtures/trace.turn1.jsonl` — 黄金 trace（28 个事件）
> - `fixtures/blobs/` — 内容寻址的 blob

Trace 是**只追加的可执行历史**：日志给人看，trace 要能让运行时带着记录重跑一遍。因此它记录完整输入，而不是结果摘要。

---

## 1. 目标与非目标

**目标**

1. 一次会话的全部关键决策可审计：模型看到了什么、决定做什么、策略是否放行、工具实际返回什么。
2. 支持三种回放：确定性回放、重新采样、从任意步骤分叉。
3. 评测归因：任何失败都能定位到具体事件与上下文分区。
4. 崩溃后可恢复：事件流不会因进程被杀而损坏到不可读。

**非目标**

- 不做分布式追踪后端。`span_id` / `parent_span_id` 已预留，M4 再接 OpenTelemetry。
- 不替代状态存储。续跑以 SQLite 为准，trace 只负责审计与回放。
- 不记录密钥原文。

---

## 2. 事件信封

```jsonc
{
  "schema_version": "1.0",
  "session_id": "s_20261127_140312_ab12",
  "seq": 42,
  "ts": "2026-11-27T14:03:21.512Z",
  "monotonic_ms": 18342,
  "type": "tool.completed",
  "span_id": "sp_tool3",
  "parent_span_id": "sp_turn1",
  "turn": 1,
  "step": 2,
  "actor": { "kind": "tool", "id": "run_tests" },
  "data": { },
  "annotations": []
}
```

| 字段 | 规则 |
|---|---|
| `schema_version` | `1.x`；每个事件自带，便于混读历史 |
| `session_id` | 会话唯一标识；一个会话一个 JSONL 文件 |
| `seq` | 会话内从 1 开始连续递增，**不允许空洞** |
| `ts` | UTC，毫秒精度，`...Z`；仅用于展示 |
| `monotonic_ms` | 单调时钟；排序以它为准，防止 NTP 回拨 |
| `type` | 见 §4 |
| `span_id` | 逻辑执行单元；约定见 §3 |
| `parent_span_id` | 可为 null |
| `turn` | 用户轮次；会话级事件在首轮前为 0 |
| `step` | 轮内模型调用序号；会话级事件可为 0 |
| `actor` | `harness` / `agent` / `user` / `tool` / `model` + 具体 id |
| `data` | 按 `type` 定型的对象，见 §5 |
| `annotations` | 写入时附带的标签；事后标注走 `annotation.added` |

---

## 3. 语义约定

**turn / step**

- `turn` 从 1 开始，用户每发一条消息 +1。
- `step` 从 1 开始，一轮内每调用一次模型 +1。一次模型调用可能产生多个工具调用，它们共享同一个 `step`。
- 会话开始前的事件（`session.started`）`turn=0, step=0`；`session.ended` 携带最后一个 `turn/step`。

**span 约定（非强制，但建议统一）**

| span | 含义 |
|---|---|
| `sp_session` | 整个会话 |
| `sp_turn<N>` | 第 N 轮 |
| `sp_step<N>` | 第 N 次模型调用（含其上下文装配） |
| `sp_tool<k>` | 单个工具调用 |

**actor**

| kind | 典型 id | 用途 |
|---|---|---|
| `harness` | `runtime` / `context-builder` / `policy` / `model-gateway` / `annotator` | 框架自身动作 |
| `agent` | `main` / `reviewer` | Agent 决策（工具请求） |
| `user` | `local` | 人类输入 |
| `tool` | 工具名 | 工具执行结果 |
| `model` | 模型 id | 模型响应 |

---

## 4. 事件类型

共 24 类。v1 不再新增；新类型走 1.x 增量（读取端忽略未知类型，写入端不得静默跳过）。

### 4.1 生命周期

| type | 何时写 | 关键 data |
|---|---|---|
| `session.started` | 会话首次启动 | harness、model、workspace、runtime、sandbox |
| `session.resumed` | 从 checkpoint 续跑 | checkpoint_id、from_seq |
| `session.ended` | 正常结束或终止 | reason、metrics |
| `turn.started` | 收到用户输入 | input_text、input_sha |
| `turn.ended` | 本轮结束 | outcome、final_text |
| `state.transition` | 运行时状态机迁移 | from、to |
| `checkpoint.saved` | 持久化检查点 | checkpoint_id、state_blob、at_seq |
| `checkpoint.loaded` | 恢复检查点 | checkpoint_id、at_seq |

状态机取值：`idle` → `thinking` → `acting` → `observing` →（下一 step）→ `done` / `failed`；等待审批时为 `waiting_approval`。

### 4.2 上下文

| type | 何时写 | 关键 data |
|---|---|---|
| `context.assembled` | 每次模型调用前 | envelope 引用与摘要（见 §6） |
| `context.compacted` | 预算触发压缩 | reason、before_envelope_id、tokens_before/after、operations |

### 4.3 模型

| type | 何时写 | 关键 data |
|---|---|---|
| `model.request` | 发出请求前 | envelope_id、provider、model、params、messages_sha、cache_prefix_sha、attempt |
| `model.response` | 收到完整响应后 | response_id、finish_reason、usage、latency_ms、raw_blob、content_text、tool_calls |
| `model.error` | 请求失败 | code、message、retryable、attempt、provider |
| `model.retry` | 重试前 | attempt、delay_ms、reason |

`model.response.usage.cached_tokens` 与 `context.assembled.expected_hit_tokens` 的比值就是缓存命中率。

### 4.4 工具、策略与审批

| type | 何时写 | 关键 data |
|---|---|---|
| `tool.requested` | 解析出工具调用后、执行前 | call_id、name、args、args_sha、schema_valid |
| `policy.decision` | 授权判定后 | call_id、action、risk_tier、mode、decision、rule_id、reason |
| `approval.requested` | 判定为 `ask` 时 | approval_id、call_id、risk_tier、summary、diff_blob |
| `approval.resolved` | 人类答复后 | approval_id、decision、scope、latency_ms |
| `tool.completed` | 工具正常返回 | call_id、name、status、exit_code、duration_ms、stdout/stderr blob、truncated |
| `tool.failed` | 工具执行失败 | call_id、name、error_code、message、duration_ms |
| `fs.patch.applied` | 工作区写入落地 | patch_sha、files、diff_blob |

风险级：`read` / `write_workspace` / `exec` / `network` / `write_outside` / `destructive`。
运行模式：`suggest` / `auto_edit` / `full_auto`。

### 4.5 运行保障

| type | 何时写 | 关键 data |
|---|---|---|
| `budget.updated` | 每次模型或工具消耗后 | tokens、cost、steps、剩余与上限 |
| `error` | 非模型/工具的框架错误 | component、code、message、fatal、stack_sha |
| `annotation.added` | 事后标注 | target_seq、code、note、source |

`annotations`（信封字段）用于**写入时**已知的标签；`annotation.added` 用于**事后**追加，二者不合并、不互改。

---

## 5. 定型 data（摘要）

完整约束以 [`trace.schema.json`](./trace.schema.json) 为准。几个易错点：

- `session.started.workspace.fs_snapshot_sha`：工作区快照哈希，回放时校验文件系统是否漂移。
- `model.request.params`：必须包含 `temperature`、`max_tokens`、`seed`、`tools_sha`。缺一项则该次运行不可复现。
- `model.response.raw_blob`：**原始响应字节**。解析后的 `tool_calls` 只是投影；解析 bug 只能靠原文定位。
- `tool.completed.stdout_blob`：完整输出；envelope 里放的是截断视图。`truncated=true` 表示 envelope 侧发生了截断。
- `policy.decision` 必须在工具执行前写入；`decision=ask` 时还必须先有 `approval.resolved` 才能执行。
- `context.assembled.envelope_blob`：完整 envelope JSON；`section_summary` 只是便于查询的摘要。

---

## 6. 与 ContextEnvelope 的接口

`context.assembled` 是 envelope 与 trace 的唯一连接点：

```jsonc
{
  "envelope_id": "<sha256>",
  "parent_envelope_sha": "<sha256|null>",
  "envelope_blob": "sha256:<hex>",      // 完整 envelope JSON
  "builder_version": "ctx-1.0",
  "renderer_version": "ctx-render-1.0",
  "rendered_sha": "<sha256>",            // 实际发给 provider 的字节
  "rendered_blob": "sha256:<hex>",
  "estimated_input": 1500,
  "prefix_tokens": 925,
  "expected_hit_tokens": 665,
  "section_summary": [
    { "name": "task", "rendered_tokens": 109, "rendered_sha": "<sha256>", "item_count": 1 }
  ],
  "warnings": ["tool_result_truncated:tool:call_3"]
}
```

设计取舍：

- **存摘要 + 完整 blob**，不把整个 envelope 内联进事件行。事件行保持可读、可 grep；完整结构按需取 blob。
- `rendered_sha` 与 `rendered_blob` 必须对应**同一次渲染**。回放时直接用 blob，不重新渲染——重新渲染会掩盖 renderer 版本差异。
- `parent_envelope_sha` 与 envelope 内部的同名字段必须一致；不一致视为 trace 损坏。

---

## 7. 内容寻址与存储布局

生产布局：

```
.harness/sessions/<session_id>/
  meta.json              # 环境快照：harness commit、模型、镜像 digest、开始时间
  events.jsonl           # 只追加
  blobs/<sha[:2]>/<sha256>
```

fixture 布局为便于阅读而扁平化：

```
docs/fixtures/
  trace.turn1.jsonl
  blobs/<sha256>.txt
```

规则：

1. `blob` 一律写作 `sha256:<hex>`；`<hex>` 必须等于内容 UTF-8 字节的 sha256。
2. 内联阈值 2 KB；超过写 blob，事件里只留引用与 `bytes`。
3. 同一内容只存一份（内容寻址天然去重）。
4. blob 只增不改；删除走保留策略，不做就地覆盖。
5. 禁止在事件或 blob 中写入密钥、`.env` 值、token。脱敏发生在**落盘前**，替换为 `«redacted:sha256:<hex>»`，保留哈希以便关联。

---

## 8. 落盘与崩溃恢复

- 以 `O_APPEND` 打开，每行一个 JSON 对象，以 `\n` 结尾。
- 每个事件写入后 `flush`；`fsync` 在 turn 边界与关键事件（`fs.patch.applied`、`approval.resolved`）后执行。崩溃窗口以"最近一个未 fsync 的事件"为上限。
- 读取端规则：
  1. 最后一行不完整或 JSON 解析失败 → 丢弃该行，标记 `torn_tail`，从最后一个合法 `seq` 继续。
  2. 非尾部解析失败、`seq` 空洞、`seq` 回退 → **直接失败**，视为损坏，不允许"尽量读"。
- 不允许改写历史行。修正错误用 `annotation.added`。

**trace 与状态的分工**

| 问题 | 以谁为准 |
|---|---|
| 进程被杀后从哪继续 | SQLite 中的 checkpoint |
| 当时模型看到了什么 | trace 的 `context.assembled` + blob |
| 当时策略为何放行 | trace 的 `policy.decision` |
| 当时工具返回了什么 | trace 的 `tool.completed` + stdout blob |

M1 不要求从 trace 重建状态；但事件字段已足够，后续可加。

---

## 9. 回放

| 模式 | 输入 | 行为 | 用途 |
|---|---|---|---|
| `replay` | 录制的 `model.response` + `tool.completed` | 不调用模型、不执行工具，重跑控制流 | 回归测试运行时与上下文构造 |
| `re-simulate` | 录制的 `context.assembled` | 重新调用模型 | 测不稳定度（flake） |
| `fork --at-seq k` | 前 k 个事件 | 回放到 k，替换一个输入，继续实时执行 | 调试交互体验 |

回放所需的字段：

- 模型：`model.request.params`、`messages_sha`、`raw_blob`、`content_text`、`tool_calls`
- 工具：`tool.requested.args`、`tool.completed.stdout_blob` / `stderr_blob`、`exit_code`
- 策略：`policy.decision`、`approval.*`（回放时按记录重放，不重新询问）
- 文件系统：`session.started.workspace.fs_snapshot_sha`；不一致时告警而不是静默继续

`replay` 的价值在于：**历史会话变成不需要 API 的回归测试集**。改上下文构造逻辑时，先跑 replay 看事件序列差异，再花钱跑真实评测。

---

## 10. 与评测的接口

- 一次评测 run 的外键是 `session_id`；结果行保存 trace 路径。评分与 run 产物规范见 [`eval.md`](./eval.md)。
- 直接从 trace 聚合的指标：

| 指标 | 来源 |
|---|---|
| `steps` / `tool_calls` | 事件计数 |
| `invalid_tool_calls` | `tool.requested.schema_valid=false` |
| `tool_errors` | `tool.failed` 计数 |
| `truncation_rate` | `tool.completed.truncated` 比例 |
| `cache_hit_ratio` | `usage.cached_tokens / expected_hit_tokens` |
| `cost_per_resolved` | `session.ended.metrics` |
| `policy_denials` | `policy.decision.decision=deny` |

- 失败归因：事后给目标事件加 `annotation.added`，`code` 汇总成 `failure-taxonomy.md`。
- 常用查询：`harness trace grep --type model.response --finish-reason length`（判断是否上下文爆掉）。

---

## 11. 不变量（实现必须逐条测试）

1. 同一会话 `seq` 从 1 连续递增，无空洞、无回退。
2. `ts` 与 `monotonic_ms` 非递减；排序以 `monotonic_ms` 为准。
3. 每个 `context.assembled` 的 `envelope_id` 在其 step 内唯一；`parent_envelope_sha` 指向同一会话的上一次调用。
4. 每个 `model.response` 必有同 `envelope_id` 的前置 `model.request`。
5. 每个 `tool.completed` / `tool.failed` 必有同 `call_id` 的前置 `tool.requested`。
6. 工具执行前必有 `policy.decision`；`decision=ask` 时还必须先有 `approval.resolved=approved`。
7. 所有 blob 引用可解析，且文件字节哈希等于引用中的 `<hex>`。
8. 密钥在落盘前已脱敏。
9. 事件不可变；修正只能追加 `annotation.added`。
10. `session.ended` 是最后一条事件，或被判定为 `torn_tail` 的残缺行除外。

---

## 12. 版本策略

| 版本 | 何时升 |
|---|---|
| `schema_version` | 事件字段增删改；1.x 只允许新增可选字段 |
| `builder_version` | 上下文构造策略变化，写入 `context.assembled` |
| `renderer_version` | 渲染格式变化，写入 `context.assembled` |

读取端必须容忍未知的 1.x 字段；写入端不得省略必填字段。新增事件类型视为 1.x 增量，读取端遇到未知类型应保留原文而不是丢弃。

---

## 13. 黄金 trace

生成：`python docs/fixtures/generate.py`（stdlib，无时钟、无随机；重复运行字节一致）。

- 文件：`fixtures/trace.turn1.jsonl`，**28 个事件**，13 种类型，10 个 blob
- 会话：`s_20261127_140312_ab12`，一轮两次模型调用
- 事件序列：

```
session.started
turn.started
state.transition            idle → thinking
context.assembled           step 1（envelope 10290b5f…）
model.request               step 1
model.response              step 1，4 个工具调用
state.transition            thinking → acting
4 × (tool.requested → policy.decision → tool.completed)
budget.updated
state.transition            acting → observing
context.assembled           step 2（envelope 51dd96ad…）
model.request               step 2
model.response              step 2，最终答复
state.transition            observing → done
annotation.added            target = call_3 完成事件
turn.ended
session.ended
```

关键断言（生成器内置）：

| 断言 | 值 |
|---|---|
| `context.assembled` 引用的 envelope | step 1 `10290b5f…`，step 2 `51dd96ad…` |
| step 2 `model.request.messages_sha` | 等于 step 2 `context.assembled.rendered_sha` |
| step 2 `usage.cached_tokens` | 665，等于 envelope 的 `expected_hit_tokens` |
| `tool:call_3` | `truncated=true`，stdout blob 为完整 13 600 字节输出 |
| 每个 blob 引用 | 文件存在且哈希匹配 |
| 重复生成 | 三个 fixture 文件字节一致 |

`context.assembled` 同时携带 `envelope_blob`（完整 envelope JSON）与 `rendered_blob`（mock provider 实际收到的字节）；两份 fixture 都可独立校验。

---

## 14. 未决事项

1. **fsync 粒度**：当前设计为 turn 边界 + 关键事件。M1 用 `kill -9` 实测崩溃窗口，再决定是否改为逐事件。
2. **blob 保留策略**：M4 前不清理；之后按会话大小上限与保留天数做 GC，禁止删除被 `session.ended` 引用的事件所需 blob。
3. **provider 原始响应差异**：`raw_blob` 存原文，`tool_calls` 是归一化投影；各 adapter 的解析错误码需统一。
4. **checkpoint 状态格式**：SQLite 快照还是 JSON 快照，M1 定；`checkpoint.saved.state_blob` 只约定内容寻址。
5. **多 Agent span 约定**：M5 前不实现；届时确定子 Agent 的 `span_id` 命名与 `parent_span_id` 归属。