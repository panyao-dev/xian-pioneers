"""W6 编排层：把 W4 手写 Loop 重构成 LangGraph Workflow Graph。

图结构（一条主链 + 三处条件分支）：

    START
      │
      ▼
  validate_input ──不通过──→ END(input_invalid)
      │通过
      ▼
   check_budget ──超预算──→ END(max_steps)
      │
      ▼
     agent ──无 tool_calls──→ validate_output ──通过──→ END(answered)
      │                            │未通过且还有重试次数
      │有 tool_calls              └──────────→ agent（带修正意见）
      ▼
  validate_tools ──→ execute_tools ──→ check_budget（回到预算判断）

与 W4 手写版的对应关系：
  手写循环 for step in range(max_steps)   → check_budget 节点 + 回 agent 的边
  闸门① 输入校验                          → validate_input 节点
  闸门②③ 工具名/参数校验                  → validate_tools 节点
  闸门④ 输出校验                          → validate_output 节点
  terminated_by 四值枚举                  → 状态字段，由各终止节点写入

为什么这样拆：
W4 里"能不能继续"的判断散在 if / continue / return 里，读代码要在脑内模拟循环。
拆成节点后，每个"停"的位置都是一条显式边，图上能看见，也能被单测直接调用。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from langgraph.graph import END, START, StateGraph

from interview_matcher.common.llm_client import LLMClient
from interview_matcher.week3 import tools as w3_tools
from interview_matcher.week4 import validation as w4_validation
from interview_matcher.week5 import rag_tools, rag_validation
from interview_matcher.week6.state import AgentState

MAX_STEPS_DEFAULT = 5
MAX_OUTPUT_RETRIES = 1

POOL_PATH = Path(__file__).parent.parent / "week1" / "interviewer_pool.json"


# ------------------------------------------------------------------ 档位配置

def load_known_ids() -> set[str]:
    pool = json.loads(POOL_PATH.read_text(encoding="utf-8"))
    return {item["interviewer_id"] for item in pool}


MATCHER_PROMPT = (
    "你是 Android 招聘匹配助手。你的所有工具都是只读或草稿性质：\n"
    "- 读简历只读、不长期存储；\n"
    "- 查日历只给时段建议，不锁定会议；\n"
    "- HR 手动指定的面试官优先级最高；\n"
    "- 推荐卡片只是待 HR 确认的草稿，不自动派单、不通知面试官、不创建会议。\n"
    "工具参数必须严格符合 schema：只传 schema 里定义过的字段，别名字段会被校验拒绝。\n"
    "最终回答必须说明结论，并明确提示需要 HR 确认；不要编造工号、时段或简历内容。"
)

KB_PROMPT = (
    "你是团队内部知识问答助手。\n"
    "1. 所有事实性结论必须来自 search_knowledge_base 返回的片段，不得凭常识作答；\n"
    "2. 每条结论后用 [KB-xxxx] 标注出处，编号必须来自工具返回，不得编造；\n"
    "3. 检索为空时直接说明「知识库中未找到相关依据」，并建议找谁确认；\n"
    "4. 涉及候选人个人信息的提问，先说明系统不存储、不提供个人信息；\n"
    "5. 回答简洁，先给结论再给依据，不要罗列检索过程。"
)


def _profile_config(profile: str, known_ids: set[str]) -> dict[str, Any]:
    if profile == "kb":
        def checker(answer: str, ctx: dict) -> dict:
            return rag_validation.check_answer(answer, ctx)

        return {"toolset": rag_tools.TOOLS,
                "impl_map": rag_tools.TOOL_IMPL,
                "prompt": KB_PROMPT,
                "checker": checker}

    if profile == "matcher":
        def checker(answer: str, ctx: dict) -> dict:
            return w4_validation.validate_output(answer, known_ids)

        return {"toolset": w3_tools.TOOLS,
                "impl_map": w3_tools.TOOL_IMPL,
                "prompt": MATCHER_PROMPT,
                "checker": checker}

    raise ValueError(f"未知档位：{profile}（可选 matcher / kb）")


# ------------------------------------------------------------------ 节点工厂
# validate_tools / execute_tools 写成模块级工厂而不是闭包：
# 离线测试可以不经过模型，直接构造状态调用节点，断言闸门行为。

def make_validate_tools(toolset: list[dict]):
    def validate_tools(state: AgentState) -> dict:
        messages = list(state["messages"])
        approved: list[dict] = []

        for tc in state.get("tool_calls", []):
            name = tc["name"]
            schema = w4_validation.schema_of(name, toolset)

            if schema is None:
                messages.append({
                    "role": "tool", "tool_call_id": tc["id"],
                    "content": json.dumps({"error": f"未知工具：{name}",
                                           "hint": "只能调用已注册的工具"},
                                          ensure_ascii=False),
                })
                print(f"[validate_tools] 拒绝未知工具 {name}")
                continue

            try:
                args = json.loads(tc["arguments"] or "{}")
                parse_error = None
            except json.JSONDecodeError as exc:
                args, parse_error = {}, f"arguments 不是合法 JSON：{exc.msg}"

            errors = ([parse_error] if parse_error
                      else w4_validation.validate_tool_args(name, args, schema))

            if errors:
                messages.append({
                    "role": "tool", "tool_call_id": tc["id"],
                    "content": json.dumps({"error": "参数校验未通过，工具未执行",
                                           "errors": errors,
                                           "hint": "请按 schema 修正参数后重试"},
                                          ensure_ascii=False),
                })
                print(f"[validate_tools] 拒绝 {name}：{errors[0][:60]}")
                continue

            approved.append({**tc, "args": args})

        return {"messages": messages, "tool_calls": approved}

    return validate_tools


def make_execute_tools(impl_map: dict):
    def execute_tools(state: AgentState) -> dict:
        messages = list(state["messages"])
        outputs = list(state.get("tool_outputs", []))

        for tc in state.get("tool_calls", []):
            impl = impl_map.get(tc["name"])
            args = tc.get("args", {})

            if impl is None:
                output: dict = {"error": f"未实现的工具：{tc['name']}"}
            else:
                try:
                    output = impl(**args)
                except TypeError as exc:
                    output = {"error": f"工具入参不匹配：{exc}"}
                except Exception as exc:            # 工具异常不击穿整张图
                    output = {"error": f"工具执行异常：{type(exc).__name__}: {exc}"}

            print(f"[execute_tools] {tc['name']}"
                  f"({json.dumps(args, ensure_ascii=False)[:80]})")
            messages.append({"role": "tool", "tool_call_id": tc["id"],
                             "content": json.dumps(output, ensure_ascii=False)})
            outputs.append({"name": tc["name"], "args": args, "output": output})

        return {"messages": messages, "tool_outputs": outputs, "tool_calls": []}

    return execute_tools


def make_validate_output(checker, known_ids: set[str]):
    """闸门④：输出校验 + 一次回灌重试。抽成工厂，离线可测两条分支。"""

    def validate_output(state: AgentState) -> dict:
        answer = state.get("answer", "")
        check = checker(answer, {"known_ids": known_ids,
                                 "tool_outputs": state.get("tool_outputs", [])})

        if check["ok"]:
            print("[validate_output] 通过，图终止于 answered")
            for warn in check.get("warnings", []):
                print(f"  [提醒] {warn}")
            return {"terminated_by": "answered", "errors": [],
                    "warnings": check.get("warnings", [])}

        retries = state.get("output_retries", 0)
        if retries < MAX_OUTPUT_RETRIES:
            print(f"[validate_output] 未通过：{check['errors']}，回灌修正意见"
                  f"（{retries + 1}/{MAX_OUTPUT_RETRIES}）")
            messages = list(state["messages"]) + [{
                "role": "system",
                "content": "输出校验未通过：" + "；".join(check["errors"])
                           + "。请修正后重新作答。",
            }]
            return {"messages": messages,
                    "output_retries": retries + 1,
                    "tool_calls": [],
                    "answer": ""}

        print(f"[validate_output] 连续未通过，终止于 output_invalid："
              f"{check['errors']}")
        return {"terminated_by": "output_invalid", "errors": check["errors"]}

    return validate_output


# ------------------------------------------------------------------ 图组装

def build_graph(profile: str = "matcher", max_steps: int = MAX_STEPS_DEFAULT):
    """编译一张可执行的图。profile 决定工具集、提示词与输出校验器。"""
    known_ids = load_known_ids()
    cfg = _profile_config(profile, known_ids)
    toolset: list[dict] = cfg["toolset"]
    prompt: str = cfg["prompt"]
    checker = cfg["checker"]

    validate_tools = make_validate_tools(toolset)
    execute_tools = make_execute_tools(cfg["impl_map"])
    validate_output = make_validate_output(checker, known_ids)

    # ---------- 节点 1：输入校验（闸门①） ----------
    def validate_input(state: AgentState) -> dict:
        ok, text, errors = w4_validation.validate_input(state.get("question", ""))
        if not ok:
            print(f"[validate_input] 拒绝：{errors}")
            return {"errors": errors, "terminated_by": "input_invalid"}
        print(f"[validate_input] 通过（{len(text)} 字符）")
        return {
            "question": text,
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": text},
            ],
            "step": 0,
            "max_steps": max_steps,
            "tool_outputs": [],
            "output_retries": 0,
            "terminated_by": None,
        }

    # ---------- 节点 2：轮数预算 ----------
    def check_budget(state: AgentState) -> dict:
        step = state.get("step", 0)
        limit = state.get("max_steps", max_steps)
        if step >= limit:
            print(f"[check_budget] 已达上限 {limit}，终止")
            return {"terminated_by": "max_steps",
                    "errors": [f"达到最大轮数 {limit}，本次未收敛"]}
        return {"step": step + 1}

    # ---------- 节点 3：模型决策 ----------
    def agent(state: AgentState) -> dict:
        client = LLMClient(model=state.get("model"))
        result = client.chat(state["messages"], tools=toolset)

        messages = list(state["messages"])
        assistant: dict[str, Any] = {"role": "assistant",
                                     "content": result["content"]}
        if result["tool_calls"]:
            assistant["tool_calls"] = [
                {"id": tc["id"], "type": "function",
                 "function": {"name": tc["name"], "arguments": tc["arguments"]}}
                for tc in result["tool_calls"]
            ]
        messages.append(assistant)

        if result["tool_calls"]:
            preview = ", ".join(tc["name"] for tc in result["tool_calls"])
            print(f"[agent] 第 {state.get('step')} 轮，请求工具：{preview}")
        else:
            print(f"[agent] 第 {state.get('step')} 轮，直接作答")

        return {"messages": messages,
                "tool_calls": result["tool_calls"],
                "answer": result["content"] if not result["tool_calls"] else ""}

    # ---------- 条件边（唯一的"路由真值表"） ----------
    def after_input(state: AgentState) -> str:
        return END if state.get("terminated_by") == "input_invalid" else "check_budget"

    def after_budget(state: AgentState) -> str:
        return END if state.get("terminated_by") == "max_steps" else "agent"

    def after_agent(state: AgentState) -> str:
        return "validate_tools" if state.get("tool_calls") else "validate_output"

    def after_tools(state: AgentState) -> str:
        return "check_budget"

    def after_output(state: AgentState) -> str:
        if state.get("terminated_by") in ("answered", "output_invalid"):
            return END
        return "agent"          # 校验未过但仍可重试：带意见回到模型

    graph = StateGraph(AgentState)
    graph.add_node("validate_input", validate_input)
    graph.add_node("check_budget", check_budget)
    graph.add_node("agent", agent)
    graph.add_node("validate_tools", validate_tools)
    graph.add_node("execute_tools", execute_tools)
    graph.add_node("validate_output", validate_output)

    graph.add_edge(START, "validate_input")
    graph.add_conditional_edges("validate_input", after_input, ["check_budget", END])
    graph.add_conditional_edges("check_budget", after_budget, ["agent", END])
    graph.add_conditional_edges("agent", after_agent,
                                ["validate_tools", "validate_output"])
    graph.add_edge("validate_tools", "execute_tools")
    graph.add_edge("execute_tools", "check_budget")
    graph.add_conditional_edges("validate_output", after_output, ["agent", END])

    return graph.compile()