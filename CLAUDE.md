# 基本环境
- Ubuntu地址：192.168.29.100
- git远程仓库：coding_harness

## 项目结构
- `docs/specs/`：规范；`docs/schemas/`：机器契约；`docs/roadmap.md`：阶段规划
- `tasks/`：不可变评测任务
- `src/coding_harness/runtime/`、`src/coding_harness/eval/`；`tests/`；`docker/`
- `runs/`：本地运行产物，gitignored，不提交
- 文档优先：规范与代码冲突时先改规范，再改代码

## 端口对应服务
- 8003：qwen3-8b

## 模型使用策略
- 简单测试（链路冒烟、工具调用、提示调试）：本地 qwen3-8b（8003）
- 复杂测试（能力 baseline、k=3、消融）：云端模型（只选一个测试，不进行模型之间对比,因为云端模型会变化;）

## 云端测试模型(必须向用户询问)
- baseUrl="https://ws-siq2j8jjbg7vr3cq.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"  
id="deepseek-v4.1-flash-1017"  
api_key=os.env.get("ANTHROPIC_AUTH_TOKEN","")  
max_token=1m  
max_output=384k
