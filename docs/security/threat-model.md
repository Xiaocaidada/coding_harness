# Threat Model — coding_harness M3

> 状态：M3.0 安全基线。目标是明确边界与残余风险，不承诺“绝对安全”。

## 1. 资产

| 资产 | 位置 | 风险 |
|---|---|---|
| 任务隐藏测试 / gold / mutants | 宿主机 `tasks/` | 进入 solve 容器会污染评测 |
| workspace | 宿主机 `runs/.../workspaces` | 被越界写入、被用于逃逸 |
| API key / token | 环境变量 | 被工具输出或 trace 落盘 |
| trace / report | 宿主机 `runs/` | 泄漏密钥或隐藏测试 |
| 宿主机 | Windows / WSL | 容器逃逸或命令注入 |
| 模型 provider | 云端 | 上下文中的数据外发 |

## 2. 信任边界

```
host harness
   │  mounts workspace; passes task issue
   ▼
solve container (network none)
   │  agent tools run here
   ▼
patch
   │
grade container (network none)
   │  applies patches; runs tests
   ▼
result / trace
```

- **模型输出是不可信输入**：只能被解析为 tool call / final，不能当指令执行。
- **仓库内容与工具输出是不可信数据**：不能覆盖 system / policy。
- **solve 容器看不到 hidden tests / gold / grader**。
- **grade 容器不运行 agent**。
- **hidden tests / mutants 只读挂载，不进入 solve**。

## 3. 威胁与控制

| 威胁 | 控制 |
|---|---|
| 路径穿越（`../../etc/passwd`） | `BaselineTools._resolve()` 限制在 workspace 内 |
| patch 越界 / 改测试 | `PolicyEngine` 在求解期校验 `allowed_paths` / `forbidden_paths`；评分期再次校验 |
| 命令注入 / `sh -c` 绕过 | 策略分类 + 容器 `--network none` + 非 root + cap drop；shell 不能完全静态管控 |
| 网络外发 | solve/grade 容器 `--network none` |
| 密钥进入 trace | `runtime/redaction.py` 在事件与 blob 落盘前替换 |
| 资源耗尽 | `--pids-limit`、`--memory`、wall/token/cost 预算 |
| 提权 | `--cap-drop ALL`、`--security-opt no-new-privileges` |
| 容器根文件系统被写 | `--read-only` + `/tmp` tmpfs；workspace 单独可写 |
| hidden test 泄漏 | solve 容器不挂载 hidden tests / gold / mutants |
| 任务或镜像漂移 | 任务 `task_version` / `test_patch_sha256`；镜像 digest 固定 |
| 模型 provider 看到上下文 | 只发送任务所需内容；trace 中脱敏后再落盘 |

## 4. 容器基线

`DockerSandbox.isolation_args()` 统一施加：

- `--cap-drop ALL`
- `--security-opt no-new-privileges`
- `--pids-limit 256`
- `--memory 1g`（可用 `HARNESS_DOCKER_MEMORY` 覆盖）
- `--read-only`
- `--tmpfs /tmp:rw,size=64m`
- `--user 65534:65534`（可用 `HARNESS_DOCKER_USER` 覆盖；WSL bind mount 已验证可写）

solve/grade 容器都使用同一组参数；网络始终 `--network none`。

## 5. 残余风险

1. **shell 不是完全静态可分析**：`run_shell` 可以在容器内执行任意命令；最终边界是容器隔离，不是命令白名单。
2. **容器内核共享**：Docker 不是强 VM 隔离；恶意内核逃逸不在本项目威胁模型内。
3. **镜像 digest 仍是本机构建 ID**：跨机器不可复现；发布对外数字前必须换成 registry manifest digest。
4. **模型 provider**：云端模型会看到上下文；不要在任务或 trace 中放入密钥。
5. **脱敏是启发式**：未知格式的密钥可能漏过；新增密钥格式时必须补测试。
6. **宿主 workspace 仍可被容器写入**：容器内进程可改挂载目录；这是评测所需，不是逃逸。

## 6. 安全审查清单

- [ ] 路径穿越测试通过
- [ ] 越界 patch 在求解期被 deny
- [ ] 改测试被 deny
- [ ] `run_shell` 破坏型命令被 deny
- [ ] 容器参数包含 cap drop / no-new-privileges / pids / memory / read-only / user
- [ ] solve 容器不挂载 hidden tests / gold / mutants
- [ ] trace 中不出现原始 `sk-`、`Bearer`、`*_API_KEY`、`*_TOKEN`、`.env` 值
- [ ] 预算（wall/token/cost）生效
- [ ] 安全测试与 Docker smoke 通过

## 7. 本地 daemon 边界（M4.2）

daemon 把同一 runtime 暴露为本地 HTTP 服务，新增一个信任边界：**本机 HTTP 客户端 → daemon → 宿主 workspace / Docker**。

**控制**

- 默认只绑 `127.0.0.1`；非 loopback 必须显式 `--allow-remote`
- 所有 `/v1` 与 `/metrics` 请求需要 `Authorization: Bearer <token>`；比较使用 `hmac.compare_digest`
- token 只从 `HARNESS_API_TOKEN` 读取，不写日志、不回显
- `task_id` 与 `repo` 都是白名单名称，拒绝 `.`/`..`，解析后必须位于 `tasks/` 或 `workspace-root` 内
- 请求体上限 1 MiB；最大会话数；单会话 `max_steps` 上限
- 会话 workspace 隔离在 `state/sessions/<id>/workspace`；容器仍使用加固参数
- 关闭 CORS；本地不终止 TLS，远程部署由反向代理负责

**残余风险**

1. **同机进程可读环境变量**：能读取 daemon 进程环境的本地用户可拿到 token；单机模型不提供更强隔离。
2. **chunked body 未按体积拒绝**：当前只检查 `Content-Length`；本地可信客户端场景接受此限制。
3. **`/docs` 与 OpenAPI 本地可访问**：只暴露接口形状，不暴露数据；如需收紧可后续加开关。
4. **repo 会话等于允许修改指定目录的副本**：只复制到受管 workspace，不直接挂载源仓库。

## 8. 工具插件边界（M4.4）

插件是**运维显式安装的可信代码**，运行在宿主进程内；模型不能安装、启用或修改插件。

**控制**

- 只加载 `HARNESS_TOOL_PLUGINS` 允许列表中的 entry point，或 `HARNESS_TOOL_PLUGIN_PATH` 显式指定的文件
- 插件不能覆盖内置工具：重名注册直接拒绝
- 插件工具仍先经过 `PolicyEngine`：`read` allow、`write_workspace`/`exec` ask、`destructive` deny；未注册工具 deny
- 单个插件加载失败只记录并跳过，不影响内置工具
- 工具输出仍走 trace 脱敏与沙箱执行

**残余风险**

1. **风险声明由插件作者提供**：声明为 `read` 的插件仍可能在宿主进程执行任意 I/O；无法静态验证。
2. **插件代码运行在宿主而非容器**：只应从可信来源安装；不要加载模型生成或下载的插件。
3. **entry point 可见性依赖安装方式**：已提供显式路径兜底，但路径本身必须由运维控制。