"""W5 检索器：中文友好的 BM25，零依赖、可解释。

分词口径：
- 中文连续片段切字符 bigram（"社招几轮" → 社招/招几/几轮），单字另补 unigram；
  中文没有空格，bigram 在无词典情况下召回最稳；
- 英文/数字按词切小写，保留 XA-1042 这类工号整体。

为什么不用向量检索：
- 团队内库在千级块，BM25 召回足够，且每条打分可解释（能说清"命中了哪些词"）；
- 向量检索依赖外部 embedding 服务与额外成本，本期收益不足；
- 命中率不足时再上混合检索，升级路径写在文档里。
"""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path

from interview_matcher.week5 import ingest

_CJK = re.compile(r"[\u4e00-\u9fff]+")
_LATIN = re.compile(r"[a-zA-Z0-9]+(?:[-_][a-zA-Z0-9]+)*")

# 疑问词/虚词：提问里高频但对检索无区分度
_STOP = {
    "什么", "怎么", "如何", "哪些", "哪个", "是否", "可以", "需要", "请问", "一下",
    "我们", "这个", "那个", "的是", "是多少", "多少", "吗", "呢", "吧", "么",
}

K1 = 1.5
B = 0.75

# 领域同义词：只在查询侧展开，用于补口语与书面语的 gap。
# 例如「简历会被存下来吗」里的"存"与规范里的"存储/入库"字面不通，
# 纯 BM25 会漏召（实测 Q08 未命中），展开后即可命中。
SYNONYMS = {
    "存下来": ["存储", "入库", "持久化"],
    "保存": ["存储", "入库"],
    "留存": ["存储", "入库"],
    "派单": ["派单", "派发"],
    "几轮": ["轮次", "几轮"],
    "流程": ["流程", "轮次"],
    "打分": ["打分", "评分", "分数"],
    "面试官": ["面试官"],
    "标签": ["标签", "词表"],
}


def expand_query(query: str) -> str:
    parts = [query]
    for key, alts in SYNONYMS.items():
        if key in query:
            parts.extend(alts)
    return " ".join(dict.fromkeys(parts))

# 来源权重：规范类文档是"制度事实"，作业文档是过程记录。
# 同一问题两边都有线索时，优先给规范。
def _doc_weight(doc_name: str) -> float:
    if doc_name.startswith("团队内部规范"):
        return 1.5
    return 1.0


def tokenize(text: str) -> list[str]:
    """中文只切 bigram，不保留单字。

    单字保留会带来大量噪声：`社`/`面`/`试` 这类高频单字几乎在每个片段里都出现，
    IDF 被拉平后排序由噪声主导（实测「社招几轮面试」首条会命中无关的 W1 文档）。
    """
    tokens: list[str] = []
    for run in _CJK.findall(text):
        if len(run) == 1:
            tokens.append(run)
            continue
        for i in range(len(run) - 1):
            tokens.append(run[i : i + 2])
    for word in _LATIN.findall(text):
        tokens.append(word.lower())
    return [t for t in tokens if t not in _STOP]


class BM25Index:
    def __init__(self, chunks: list[dict]) -> None:
        self.chunks = chunks
        self.docs = [tokenize(c["heading"] + "\n" + c["text"]) for c in chunks]
        self.lens = [len(d) for d in self.docs]
        self.avg_len = sum(self.lens) / max(len(self.lens), 1)
        self.tfs = [Counter(d) for d in self.docs]
        df: Counter = Counter()
        for tf in self.tfs:
            df.update(set(tf))
        n = len(chunks)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(self, query: str, top_k: int = 4) -> list[dict]:
        """返回按"加权覆盖率"排序的片段。

        score 不再是裸 BM25 累加，而是：
            命中词的 idf 加权得分 / 查询词的总 idf 权重 × 来源权重
        取值范围约 0~1.5，含义是"查询里有多少信息量被这个片段覆盖"。
        这样阈值有语义（如 0.35 表示覆盖约三分之一信息量），
        也避免了"某个高频词出现十次"把无关片段顶到第一。
        """
        q_tokens = list(dict.fromkeys(tokenize(expand_query(query))))
        if not q_tokens:
            return []

        q_weights = {t: self.idf.get(t, 0.0) for t in q_tokens}
        total_weight = sum(w for w in q_weights.values() if w > 0) or 1.0

        scored: list[tuple[float, int]] = []
        for i, tf in enumerate(self.tfs):
            raw = 0.0
            for t in q_tokens:
                f = tf.get(t)
                if not f:
                    continue
                norm = 1 - B + B * self.lens[i] / self.avg_len
                raw += q_weights[t] * f * (K1 + 1) / (f + K1 * norm)
            if raw <= 0:
                continue
            # 单词语义饱和上限是 idf*(K1+1)，用它做分母，coverage 才真正落在 0~1
            coverage = min(raw / (total_weight * (K1 + 1)), 1.0)
            score = coverage * _doc_weight(self.chunks[i]["doc"])
            scored.append((score, i))

        scored.sort(key=lambda x: (-x[0], x[1]))
        results: list[dict] = []
        for score, i in scored[:top_k]:
            chunk = self.chunks[i]
            hit_terms = sorted({t for t in q_tokens if t in self.tfs[i] and len(t) > 1})
            results.append({
                "chunk_id": chunk["chunk_id"],
                "doc": chunk["doc"],
                "heading": chunk["heading"],
                "text": chunk["text"],
                "score": round(score, 4),
                "matched_terms": hit_terms[:8],
            })
        return results


_CACHE: dict[str, BM25Index] = {}


def get_index(path: Path | None = None) -> BM25Index:
    path = path or ingest.INDEX_PATH
    key = str(path)
    if key not in _CACHE:
        if not path.is_file():
            ingest.build_index(out_path=path)
        data = ingest.load_index(path)
        _CACHE[key] = BM25Index(data["chunks"])
    return _CACHE[key]


def reload_index() -> BM25Index:
    _CACHE.clear()
    return get_index()