"""W5 输出校验：RAG 场景专用，核心是"答案必须可追溯"。

三条硬规则：
1. 有检索结果时，回答必须带至少一个 [KB-xxxx] 引用；
2. 引用的 chunk_id 必须出现在本轮工具返回里（防编造编号）；
3. 检索为空时，回答必须明确表示未找到，且不得引用任何编号。

复用 W4 的 PII 检查，不重复实现。
"""

from __future__ import annotations

import re

from interview_matcher.week4 import validation as w4_validation

_CITE = re.compile(r"\[(KB-\d{4})\]")

_REFUSAL = ("未找到", "没有找到", "没有相关", "暂无", "无法回答", "不在知识库", "未检索到")


def _collected_ids(tool_outputs: list[dict]) -> tuple[set[str], bool]:
    """返回 (本轮实际返回过的 chunk_id 集合, 是否发生过检索且全部为空)。"""
    ids: set[str] = set()
    searched = False
    hit = False
    for call in tool_outputs:
        if call.get("name") != "search_knowledge_base":
            continue
        searched = True
        out = call.get("output") or {}
        for item in out.get("results", []):
            if item.get("chunk_id"):
                ids.add(item["chunk_id"])
                hit = True
    return ids, searched and not hit


def check_answer(answer: str, ctx: dict) -> dict:
    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(answer, str) or not answer.strip():
        return {"ok": False, "errors": ["最终回答为空"], "warnings": []}

    text = answer.strip()
    tool_outputs = ctx.get("tool_outputs") or []
    available_ids, search_empty = _collected_ids(tool_outputs)

    # —— W4 通用检查（PII 等），不重复造
    base = w4_validation.validate_output(text, ctx.get("known_ids") or set())
    # 通用检查里的"必须提示确认"不适用于知识问答，剔除
    base_errors = [e for e in base.get("errors", [])]
    errors.extend(base_errors)
    warnings.extend(w for w in base.get("warnings", []) if "确认" not in w)

    cited = _CITE.findall(text)

    if not tool_outputs:
        warnings.append("本轮未调用检索工具，回答可能不是基于知识库")
    elif search_empty:
        if cited:
            errors.append("检索结果为空却给出了引用编号，属于编造出处")
        if not any(word in text for word in _REFUSAL):
            errors.append("检索未命中，但回答没有明确说明未找到依据")
    else:
        if not cited:
            errors.append("回答未引用任何 [KB-xxxx] 片段，知识问答必须标注来源")
        unknown = sorted(set(cited) - available_ids)
        if unknown:
            errors.append(f"引用了本轮未返回的片段：{', '.join(unknown)}，出处不可追溯")

    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "cited": cited, "available": sorted(available_ids)}