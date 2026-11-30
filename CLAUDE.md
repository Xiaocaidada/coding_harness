# 基本环境
- Ubuntu地址：192.168.29.100
- git远程仓库：coding_harness

## 端口对应服务(测试优先选本地模型)
- 8003：qwen3-8b

## 云端测试模型(必须向用户询问)
- baseUrl="https://api-inference.modelscope.cn/v1"    
id="deepseek-ai/DeepSeek-V4.1-Flash-1017"  
api_key=os.env.get("MODELSCOPE_API_KEY","")  

- baseUrl="https://open.bigmodel.cn/api/paas/v4"    
id="glm-4.7-flash"  
api_key=os.env.get("ZAI_API_KEY","")  

