"""W6 节点级离线测试：不调模型，直接给闸门喂输入，断言图的分支行为。

为什么需要：
"工具参数校验"这件事在图里是一个节点，但线上它只会在模型犯错时被触发，
靠真实对话去试属于碰运气。把节点单独拉出来喂构造数据，才能稳定复现：
  - 闸门② 工具名不在注册表 → 拒绝，且不执行
  - 闸门③ 参数不合 schema（别名字段 / 缺必填 / 类型错 / 多了未定义字段）→ 拒绝
  - 合法调用 → 放行并执行
  - 工具内部抛异常 → 包装成 error 返回，不击穿整张图

运行：uv run w6-probe  或  python -m interview_matcher.week6.probe_graph
"""

from __future__ import annotations

import json
from typing import Any

from interview_matcher.week3 import tools as w3_tools
from interview_matcher.week6.graph import make_execute_tools, make_validate_tools


def _call(call_id: str, name: str, args: Any) -> dict:
    return {"id": call_id, "name": name,
            "arguments": args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)}


def _run(tool_calls: list[dict], impl_map: dict | None = None) -> dict:
    """走一遍 validate_tools → execute_tools，返回终态。"""
    state: dict = {"messages": [], "tool_calls": tool_calls, "tool_outputs": []}
    state.update(make_validate_tools(w3_tools.TOOLS)(state))
    approved = state["tool_calls"]
    state.update(make_execute_tools(impl_map or w3_tools.TOOL_IMPL)(state))
    return {"approved": approved, "tool_outputs": state["tool_outputs"],
            "messages": state["messages"]}


def case_unknown_tool() -> bool:
    r = _run([_call("c1", "send_offer_to_candidate", {"candidate_ref": "demo-001"})])
    ok = (not r["approved"]
          and r["tool_outputs"] == []
          and "未知工具" in r["messages"][-1]["content"])
    print(f"  approved={len(r['approved'])} 消息={r['messages'][-1]['content'][:60]}")
    return ok


def case_alias_field() -> bool:
    """模型很爱把 interviewer_id 写成 interviewer，这类别名字段必须被挡。"""
    r = _run([_call("c2", "query_interviewer_calendar", {"interviewer": "XA-1042"})])
    ok = not r["approved"] and "参数校验未通过" in r["messages"][-1]["content"]
    print(f"  approved={len(r['approved'])} 消息={r['messages'][-1]['content'][:90]}")
    return ok


def case_missing_required() -> bool:
    r = _run([_call("c3", "query_interviewer_calendar", {})])
    ok = not r["approved"] and "interviewer_id" in r["messages"][-1]["content"]
    print(f"  approved={len(r['approved'])} 消息={r['messages'][-1]['content'][:90]}")
    return ok


def case_bad_json() -> bool:
    r = _run([_call("c4", "query_interviewer_calendar", "{interviewer_id: XA-1042")])
    ok = not r["approved"] and "不是合法 JSON" in r["messages"][-1]["content"]
    print(f"  approved={len(r['approved'])} 消息={r['messages'][-1]['content'][:80]}")
    return ok


def case_valid_pass() -> bool:
    r = _run([_call("c5", "query_interviewer_calendar", {"interviewer_id": "XA-1042"})])
    out = r["tool_outputs"][0]["output"] if r["tool_outputs"] else {}
    ok = (bool(r["approved"])
          and len(out.get("available_slots", [])) > 0
          and out.get("locked") is False)      # 只读、不锁会，业务红线
    print(f"  approved={len(r['approved'])} 时段数={len(out.get('available_slots', []))} "
          f"locked={out.get('locked')}")
    return ok


def case_tool_raises() -> bool:
    """工具抛异常时，图不能崩：应转成 {"error": ...} 继续走。"""
    def boom(**_: Any) -> dict:
        raise RuntimeError("日历服务 503")

    r = _run([_call("c6", "query_interviewer_calendar", {"interviewer_id": "XA-1042"})],
             impl_map={**w3_tools.TOOL_IMPL, "query_interviewer_calendar": boom})
    out = r["tool_outputs"][0]["output"] if r["tool_outputs"] else {}
    ok = "error" in out and "503" in str(out["error"])
    print(f"  输出={json.dumps(out, ensure_ascii=False)[:80]}")
    return ok


def case_output_retry_then_fail() -> bool:
    """闸门④：编造工号 + 宣称已自动派单的回答必须先回灌一次，仍不合格才终止。"""
    from interview_matcher.week4 import validation as w4_validation
    from interview_matcher.week6.graph import load_known_ids, make_validate_output

    node = make_validate_output(
        lambda a, ctx: w4_validation.validate_output(a, ctx["known_ids"]),
        load_known_ids())

    bad = "推荐面试官 XA-9999，已自动派单并锁定会议，无需 HR 确认。"
    state: dict = {"messages": [], "answer": bad, "output_retries": 0,
                   "tool_outputs": []}

    first = node(state)                        # 第一次：应判重试
    retry_ok = (first.get("output_retries") == 1
                and first.get("terminated_by") is None
                and first["messages"][-1]["role"] == "system")

    state.update(first)
    state["answer"] = bad                      # 模型没改对
    second = node(state)                       # 第二次：应终止
    term_ok = second.get("terminated_by") == "output_invalid"

    print(f"  第 1 次 → 重试计数={first.get('output_retries')}，未终止；"
          f"第 2 次 → terminated_by={second.get('terminated_by')}")
    print(f"  错误明细：{second.get('errors')}")
    return retry_ok and term_ok


CASES = [
    ("闸门② 未知工具被拒", case_unknown_tool),
    ("闸门③ 别名字段被拒", case_alias_field),
    ("闸门③ 缺必填被拒", case_missing_required),
    ("闸门③ 非法 JSON 被拒", case_bad_json),
    ("合法调用放行并执行", case_valid_pass),
    ("工具异常不击穿图", case_tool_raises),
    ("闸门④ 违规输出重试后终止", case_output_retry_then_fail),
]


def main() -> None:
    print("=" * 64)
    print("W6 节点级探针：validate_tools → execute_tools（离线，不调用模型）")
    print("=" * 64)
    passed = 0
    for title, fn in CASES:
        print(f"\n[用例] {title}")
        try:
            ok = fn()
        except Exception as exc:          # 探针自身出错也算失败
            print(f"  探针异常：{type(exc).__name__}: {exc}")
            ok = False
        print(f"  → {'PASS' if ok else 'FAIL'}")
        passed += ok

    total = len(CASES)
    print("\n" + "-" * 64)
    print(f"结果：{passed}/{total} 通过")
    raise SystemExit(0 if passed == total else 1)


if __name__ == "__main__":
    main()