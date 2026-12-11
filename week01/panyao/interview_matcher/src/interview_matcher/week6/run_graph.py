"""W6 入口：用 LangGraph 图跑 W4（matcher）与 W5（kb）两条业务线。

用法：
  uv run w6-graph "问题"                          # 默认 matcher 档位
  uv run w6-graph "社招几轮" --profile kb          # 知识库档位
  uv run w6-graph "问题" --max-steps 2            # 演示轮数兜底
  uv run w6-graph --ascii                         # 打印图结构
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

TRACE_PATH = Path(__file__).parent / "graph_trace.json"


def print_ascii(profile: str = "matcher") -> None:
    from interview_matcher.week6.graph import build_graph

    app = build_graph(profile)
    print(app.get_graph().draw_ascii())


def main() -> None:
    parser = argparse.ArgumentParser(description="W6 LangGraph Workflow Graph")
    parser.add_argument("question", nargs="?", default="", help="用户提问")
    parser.add_argument("--profile", default="matcher", choices=["matcher", "kb"])
    parser.add_argument("--max-steps", type=int, default=5)
    parser.add_argument("--model", default=None)
    parser.add_argument("--ascii", action="store_true", help="只打印图结构")
    args = parser.parse_args()

    if args.ascii:
        print_ascii(args.profile)
        return

    if not args.question:
        parser.error("需要提供问题，或用 --ascii 查看图结构")

    from interview_matcher.week6.graph import build_graph

    app = build_graph(args.profile, max_steps=args.max_steps)
    init = {"question": args.question, "profile": args.profile, "model": args.model}

    print(f"[profile] {args.profile}   [max_steps] {args.max_steps}")
    print(f"[提问] {args.question}")
    print("-" * 60)

    # recursion_limit 要覆盖"一轮内的所有节点跳转"，不是轮数
    final = app.invoke(init, config={"recursion_limit": args.max_steps * 8 + 10})

    term = final.get("terminated_by")
    print("")
    if term == "answered":
        print("[回答]")
        print((final.get("answer") or "").strip())
    else:
        print(f"[未产出最终回答] terminated_by={term}  errors={final.get('errors')}")

    TRACE_PATH.write_text(json.dumps(
        {
            "profile": args.profile,
            "question": args.question,
            "terminated_by": term,
            "steps": final.get("step"),
            "errors": final.get("errors", []),
            "warnings": final.get("warnings", []),
            "answer": final.get("answer", ""),
            "tool_calls": [
                {"name": o["name"], "args": o["args"]} for o in final.get("tool_outputs", [])
            ],
        },
        ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[trace] 已写入 {TRACE_PATH}")
    print(f"[结果] ok={term == 'answered'}  terminated_by={term}")
    sys.exit(0 if term == "answered" else 1)


if __name__ == "__main__":
    main()