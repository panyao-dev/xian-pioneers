"""W5 RAG 工具：给 Loop 挂知识检索能力。

两个工具：
- search_knowledge_base：按问题检索知识库，返回带 chunk_id 的片段；
- read_kb_section：按 chunk_id 取完整原文，避免片段截断导致误读。

检索为空时明确返回 empty=True 与提示，不返回"看起来像答案"的噪声，
让模型有机会按"无依据就拒答"的规则收场。
"""

from __future__ import annotations

from interview_matcher.week5 import ingest, retriever

# 覆盖率阈值：低于此值视为"词面沾边但覆盖不足"，不交给模型当依据。
# 取 0.30 是实测折中：规范类命中普遍 0.6~0.95，长句口语化提问约 0.33~0.45，
# 噪声命中（单字/单个常用词）基本落在 0.3 以下。
MIN_SCORE = 0.30

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_knowledge_base",
            "description": "检索团队内部知识库（规范、流程、标签体系、面试官池、技术方案）。"
                           "返回片段与其 chunk_id；回答必须引用返回的 chunk_id。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索语句，建议用名词短语，不要带疑问词。"},
                    "top_k": {"type": "integer", "description": "返回片段数，1~8，默认 4。"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_kb_section",
            "description": "按 chunk_id 读取知识库片段原文，用于确认细节或补全上下文。",
            "parameters": {
                "type": "object",
                "properties": {
                    "chunk_id": {"type": "string", "description": "形如 KB-0007 的片段编号。"},
                },
                "required": ["chunk_id"],
            },
        },
    },
]


def search_knowledge_base(query: str, top_k: int = 4) -> dict:
    top_k = max(1, min(int(top_k), 8))
    index = retriever.get_index()
    hits = index.search(query, top_k=top_k)
    strong = [h for h in hits if h["score"] >= MIN_SCORE]

    if not strong:
        return {
            "query": query,
            "empty": True,
            "results": [],
            "message": "知识库中没有检索到相关依据。请如实告知用户未找到，不要凭常识作答。",
        }
    return {
        "query": query,
        "empty": False,
        "count": len(strong),
        "results": [
            {
                "chunk_id": h["chunk_id"],
                "doc": h["doc"],
                "heading": h["heading"],
                "score": h["score"],
                "matched_terms": h["matched_terms"],
                "text": h["text"],
            }
            for h in strong
        ],
    }


def read_kb_section(chunk_id: str) -> dict:
    data = ingest.load_index()
    for chunk in data["chunks"]:
        if chunk["chunk_id"] == chunk_id:
            return {
                "chunk_id": chunk_id,
                "doc": chunk["doc"],
                "heading": chunk["heading"],
                "text": chunk["text"],
                "chars": chunk["chars"],
            }
    return {"chunk_id": chunk_id, "error": f"知识库中不存在片段 {chunk_id}"}


TOOL_IMPL = {
    "search_knowledge_base": search_knowledge_base,
    "read_kb_section": read_kb_section,
}