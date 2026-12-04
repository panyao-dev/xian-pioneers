"""W5 检索评测：只评检索层，不评生成，保证指标可复现、零 token。

指标：
- Recall@k：期望片段是否出现在前 k 条；
- MRR：期望片段首次出现的名次的倒数，衡量排序质量；
- 拒答准确率：库外问题返回空的比例。

为什么把检索和生成分开评：
生成侧有模型随机性，一次答对一次答错说不清是检索问题还是模型问题。
检索是可确定性评测的，先把它调到一个稳定基线，再谈生成质量。
"""

from __future__ import annotations

import json
from pathlib import Path

from interview_matcher.week5 import retriever

EVAL_PATH = Path(__file__).parent / "eval_set.json"
K = 4


def evaluate(k: int = K, verbose: bool = True) -> dict:
    data = json.loads(EVAL_PATH.read_text(encoding="utf-8"))
    idx = retriever.get_index()

    rows: list[dict] = []
    hits_at_k = 0
    rr_sum = 0.0

    for case in data["in_scope"]:
        results = idx.search(case["question"], top_k=k)
        expected = case["expected_heading"]
        rank = next(
            (i + 1 for i, r in enumerate(results) if expected in r["heading"]),
            None,
        )
        hit = rank is not None
        hits_at_k += hit
        rr_sum += 1.0 / rank if rank else 0.0
        rows.append({
            "id": case["id"], "question": case["question"],
            "expected": expected, "rank": rank, "hit": hit,
            "top1": results[0]["heading"] if results else "",
            "top1_doc": results[0]["doc"] if results else "",
        })

    oos_rows: list[dict] = []
    refused = 0
    for case in data["out_of_scope"]:
        results = idx.search(case["question"], top_k=k)
        strong = [r for r in results if r["score"] >= 0.30]
        ok = not strong
        refused += ok
        oos_rows.append({
            "id": case["id"], "question": case["question"], "refused": ok,
            "top_score": results[0]["score"] if results else 0.0,
            "top1": results[0]["heading"] if results else "",
        })

    n = len(rows)
    summary = {
        "k": k,
        "in_scope": n,
        "recall_at_k": round(hits_at_k / n, 4),
        "mrr": round(rr_sum / n, 4),
        "out_of_scope": len(oos_rows),
        "refusal_accuracy": round(refused / len(oos_rows), 4),
        "chunks": len(idx.chunks),
        "rows": rows,
        "oos_rows": oos_rows,
    }

    if verbose:
        print(f"[检索评测] 知识块 {summary['chunks']}，库内题 {n}，库外题 {len(oos_rows)}")
        print(f"  Recall@{k} = {summary['recall_at_k']:.2%}   MRR = {summary['mrr']:.3f}"
              f"   拒答准确率 = {summary['refusal_accuracy']:.2%}")
        print("")
        for row in rows:
            mark = "✅" if row["hit"] else "❌"
            rank = f"第{row['rank']}位" if row["rank"] else "未命中"
            print(f"  {row['id']} {mark} {rank:6s} | {row['question']}  → {row['expected']}")
        print("")
        for row in oos_rows:
            mark = "✅" if row["refused"] else "❌"
            print(f"  {row['id']} {mark} 库外 最高分 {row['top_score']:.3f} | {row['question']}")

    return summary


def main() -> None:
    out = Path(__file__).parent / "eval_result.json"
    summary = evaluate()
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[写入] {out}")


if __name__ == "__main__":
    main()