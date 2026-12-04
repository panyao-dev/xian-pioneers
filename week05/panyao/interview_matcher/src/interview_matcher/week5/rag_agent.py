"""W5 RAG 知识问答 Agent：在 W4 的 Loop 上只换注入参数。

无回答权原则：只根据检索到的片段作答，片段里没有就明说没有。
所有结论必须带 [KB-xxxx] 出处，输出层会校验引用是否真实存在。

用法：
  uv run w5-rag "社招一般几轮面试，都是什么面？"
  uv run w5-rag "校招几轮？" --max-steps 4 --model glm-5.3
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from interview_matcher.week4 import agent_loop
from interview_matcher.week5 import rag_tools, rag_validation

TRACE_PATH = Path(__file__).parent / "rag_trace.json"

SYSTEM_PROMPT = (
    "你是团队内部知识问答助手，服务对象是招聘团队的同事。\n"
    "规则：\n"
    "1. 所有事实性结论必须来自 search_knowledge_base 返回的片段，不得凭常识或记忆作答；\n"
    "2. 每条结论后用 [KB-xxxx] 标注出处，编号必须来自工具返回，不得编造；\n"
    "3. 检索结果为空或不足以回答时，直接说明「知识库中未找到相关依据」，"
    "并建议找谁确认，不要猜测；\n"
    "4. 涉及候选人个人信息的提问，先说明系统不存储、不提供个人信息；\n"
    "5. 回答简洁，先给结论再给依据，不要罗列检索过程。"
)


def answer(question: str, max_steps: int = 4, model: str | None = None) -> dict:
    return agent_loop.run(
        question,
        max_steps=max_steps,
        model=model,
        toolset=rag_tools.TOOLS,
        impl_map=rag_tools.TOOL_IMPL,
        system_prompt=SYSTEM_PROMPT,
        output_checker=rag_validation.check_answer,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="W5 RAG 知识问答 Agent")
    parser.add_argument("question", help="要问的问题")
    parser.add_argument("--max-steps", type=int, default=4)
    parser.add_argument("--model", default=None)
    args = parser.parse_args()

    result = answer(args.question, max_steps=args.max_steps, model=args.model)
    TRACE_PATH.write_text(json.dumps(result["trace"], ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[trace] 已写入 {TRACE_PATH}")
    print(f"[结果] ok={result['ok']}  terminated_by={result['trace']['terminated_by']}")
    sys.exit(0 if result["ok"] else 1)


if __name__ == "__main__":
    main()