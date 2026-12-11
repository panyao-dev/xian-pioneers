"""W5 知识库入库：文档加载 → 清洗 → 标题感知分块 → 写索引。

分块策略（标题感知 + 定长窗口）：
- 先按 Markdown 标题切"节"，把标题路径作为元数据保留，便于回答里给出定位；
- 节内再按字符窗口切块，带 overlap，避免一句话被切断后两边都检索不到；
- 块内保留标题前缀，让检索时能吃到标题里的关键词。

不使用向量库：团队内知识库规模在千级块以内，BM25 足够，且零依赖、结果可解释。
向量检索作为可选升级路径记录在文档里，不在本期实现。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

KB_DIR = Path(__file__).parent / "kb_src"
PROJECT_ROOT = Path(__file__).resolve().parents[3]
DOCS_DIR = PROJECT_ROOT / "docs"
INDEX_PATH = Path(__file__).parent / "kb_index.json"

MAX_CHARS = 420
OVERLAP = 80
MIN_CHARS = 40

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")

# 命令行 / 代码行特征：这类片段不该作为"知识"被检索命中
_CODE_LINE = re.compile(
    r"^\s*(uv run|python|pip|\$ |PS>|>>>|import |from |def |class |\{|\}|\[|\]|<|#!)"
)


def _code_ratio(body: str) -> float:
    lines = [ln for ln in body.split("\n") if ln.strip()]
    if not lines:
        return 1.0
    code = sum(1 for ln in lines if _CODE_LINE.match(ln))
    return code / len(lines)


def _clean(text: str) -> str:
    """清掉代码块围栏之外的噪声：多余空行、表格分隔线、行首尾空白。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    in_fence = False
    for line in text.split("\n"):
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            if re.fullmatch(r"\s*\|?[\s:|-]{6,}\|?\s*", line):  # 表格分隔线
                continue
        lines.append(line.rstrip())
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _split_sections(text: str) -> list[dict]:
    """按标题切节，保留 heading 路径。"""
    sections: list[dict] = []
    path: list[str] = []
    buf: list[str] = []

    def flush() -> None:
        body = "\n".join(buf).strip()
        if body:
            sections.append({"heading_path": " > ".join(path) if path else "(无标题)", "body": body})
        buf.clear()

    for line in text.split("\n"):
        m = _HEADING.match(line)
        if m:
            flush()
            level = len(m.group(1))
            title = m.group(2).strip()
            path = path[: level - 1] + [title]
            buf.append(title)
            continue
        buf.append(line)
    flush()
    return sections


def _window(body: str) -> list[str]:
    """定长窗口切块，带重叠；优先在换行处断开。"""
    body = body.strip()
    if len(body) <= MAX_CHARS:
        return [body] if len(body) >= MIN_CHARS else []

    chunks: list[str] = []
    start = 0
    while start < len(body):
        end = min(start + MAX_CHARS, len(body))
        if end < len(body):
            cut = body.rfind("\n", start + MIN_CHARS, end)
            if cut > start:
                end = cut
        piece = body[start:end].strip()
        if len(piece) >= MIN_CHARS:
            chunks.append(piece)
        if end >= len(body):
            break
        start = max(end - OVERLAP, start + 1)
    return chunks


def build_index(
    kb_dir: Path = KB_DIR,
    docs_dir: Path | None = DOCS_DIR,
    out_path: Path = INDEX_PATH,
) -> dict:
    sources: list[Path] = sorted(kb_dir.glob("*.md"))
    if docs_dir and docs_dir.is_dir():
        sources.extend(sorted(docs_dir.glob("W*作业文档.md")))

    chunks: list[dict] = []
    skipped_code = 0
    for path in sources:
        raw = path.read_text(encoding="utf-8", errors="ignore")
        cleaned = _clean(raw)
        for section in _split_sections(cleaned):
            for piece in _window(section["body"]):
                # 命令/代码为主的片段不索引：实测 W1 文档里的示例命令
                # 「uv run w1-tool-call "社招一般安排几轮面试？"」会抢走真正规范条款的首位
                if _code_ratio(piece) > 0.5:
                    skipped_code += 1
                    continue
                idx = len(chunks) + 1
                chunks.append({
                    "chunk_id": f"KB-{idx:04d}",
                    "doc": path.name,
                    "source_path": str(path),
                    "heading": section["heading_path"],
                    "text": piece,
                    "chars": len(piece),
                })

    index = {
        "built_from": [p.name for p in sources],
        "doc_count": len(sources),
        "chunk_count": len(chunks),
        "skipped_code_chunks": skipped_code,
        "max_chars": MAX_CHARS,
        "overlap": OVERLAP,
        "chunks": chunks,
    }
    out_path.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    return index


def load_index(path: Path = INDEX_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> None:
    index = build_index()
    print(f"[入库] 文档 {index['doc_count']} 份 → 分块 {index['chunk_count']} 条")
    for name in index["built_from"]:
        print(f"  - {name}")
    print(f"[索引] {INDEX_PATH}")


if __name__ == "__main__":
    main()