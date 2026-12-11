# 面试官匹配 Agent（Agent Lab 作业工程）

用真实业务——Android 岗位面试官匹配——作为学习营 8 周作业的主线
## 入口命令

| 命令 | 对应模块 | 说明 |
|---|---|---|
| `uv run w1-hello` | `interview_matcher.week1.hello` | 单轮调通，输出 token 用量 |
| `uv run w1-tool-call` | `interview_matcher.week1.tool_call` | 工具调用闭环，可带自定义问题 |
| `uv run w2-real <pdf...>` | `interview_matcher.week2.real_resume_demo` | 真实简历 PDF 脱敏后，按 zero/few-shot/CoT 三策略抽取标签 |
| `uv run w3-agent [问题]` | `interview_matcher.week3.reflection_agent` | 反思式工具调用：只读拉简历、查时段、读 HR 覆盖、生成推荐卡片草稿，不自动派单 |
| `uv run w4-loop [问题] [--max-steps N]` | `interview_matcher.week4.agent_loop` | 手写 Agent Loop：输入/工具参数/输出四道校验闸门 + 轮数上限，校验失败带原因回灌 |
| `uv run w5-ingest` | `interview_matcher.week5.ingest` | 知识库入库：清洗 → 标题分块 → 过滤代码片段 → 写索引 |
| `uv run w5-rag "问题"` | `interview_matcher.week5.rag_agent` | RAG 知识问答：检索 + 必须带 `[KB-xxxx]` 出处，检索为空则拒答 |
| `uv run w5-eval` | `interview_matcher.week5.evaluate` | 检索评测：Recall@k / MRR / 拒答准确率，零 token |
| `uv run w6-graph "问题" [--profile matcher|kb] [--max-steps N]` | `interview_matcher.week6.run_graph` | LangGraph 图版 Agent：四道闸门拆成独立节点，`--ascii` 打印图结构 |
| `uv run w6-probe` | `interview_matcher.week6.probe_graph` | 节点级离线探针：四道闸门喂构造数据，不调模型、零 token |

带参数示例：`uv run w1-tool-call "社招一般安排几轮面试？"`

## 依赖管理

```powershell
uv add requests        # 加依赖：自动写入 pyproject.toml 并同步 .venv
uv remove requests     # 删依赖
uv sync                # 按 lock 文件还原环境
uv run <命令>           # 在项目环境里执行，无需手动激活 venv
```

## 运行环境

- uv 0.13.7 + Python 3.12（`.python-version` 指定）
- 依赖：`openai`（GLM 兼容协议）+ `pypdf`（PDF 抽文本；DRY_RUN 模式下连它们都不需要）
- PyPI 源已在 `pyproject.toml` 里配成阿里云镜像

> 说明：这里用 `openai` SDK 只是因为网关是 **OpenAI 兼容协议**，客户端代码通用；实际模型与 Base URL 以 `.env` 为准。
