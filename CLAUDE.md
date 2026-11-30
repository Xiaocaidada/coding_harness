# 基本环境
- Ubuntu地址：192.168.29.100
- git远程仓库：coding_harness

## 项目结构
- `docs/specs/`：规范；`docs/schemas/`：机器契约；`docs/roadmap.md`：阶段规划
- `tasks/`：不可变评测任务；`tools/`：任务生成器
- `src/coding_harness/runtime/`、`src/coding_harness/eval/`；`tests/`；`docker/`
- `runs/`：本地运行产物，gitignored，不提交
- 文档优先：规范与代码冲突时先改规范，再改代码

## 端口对应服务
- 8003：qwen3-8b

## 模型使用策略
- 简单测试（链路冒烟、工具调用、提示调试）：本地 qwen3-8b（8003）
- 复杂测试（能力 baseline、k=3、消融）：DeepSeek（云端，使用前询问）
- GLM 已移除，不再使用

## 云端测试模型(必须向用户询问)
- baseUrl="https://ws-siq2j8jjbg7vr3cq.cn-beijing.maas.aliyuncs.com/apps/anthropic"    
id="deepseek-v4.1-flash-1017"  
api_key=os.env.get("ANTHROPIC_AUTH_TOKEN","")  
