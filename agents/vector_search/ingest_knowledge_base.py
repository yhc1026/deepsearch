"""
知识库批量导入脚本（docs/knowledge_base → ChromaDB）

解析 Markdown 文件的 YAML frontmatter，按 category 字段分 collection 写入向量库，
保留 title / category / date / source / url / entities / tags 等元数据，供检索溯源。

用法:
  uv run python agents/vector_search/ingest_knowledge_base.py docs/knowledge_base
  uv run python agents/vector_search/ingest_knowledge_base.py docs/knowledge_base --dry-run

ChromaDB 连接: 默认宿主机 server（CHROMA_HOST=localhost, CHROMA_PORT=8001），
可通过环境变量覆盖（与 deploy 方案的中间件一致）。
"""

import argparse
import hashlib
import os
import sys
from pathlib import Path

# 在 import vector_store 之前设置 ChromaDB 连接（settings 模块 import 时读取）
os.environ.setdefault("CHROMA_HOST", "localhost")
os.environ.setdefault("CHROMA_PORT", "8001")

# 确保项目根目录在 Python 路径中
_project_root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_project_root))

import yaml

from agents.vector_search.ingestion import _split_text
from agents.vector_search.vector_store import vector_store


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """解析 YAML frontmatter，返回 (metadata, body)。无 frontmatter 时原样返回。"""
    if not text.startswith("---"):
        return {}, text
    lines = text.split("\n")
    if lines[0].strip() != "---":
        return {}, text
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return {}, text
    try:
        meta = yaml.safe_load("\n".join(lines[1:end])) or {}
    except Exception:
        meta = {}
    body = "\n".join(lines[end + 1 :]).strip()
    return meta, body


def _stable_id(category: str, key: str, idx: int) -> str:
    """稳定 id：基于 url/title 的 md5，避免 Python hash() 进程间不稳定导致的重复块。"""
    digest = hashlib.md5(f"{key}#{idx}".encode("utf-8")).hexdigest()[:16]
    return f"{category}_{digest}"


def main():
    parser = argparse.ArgumentParser(description="导入 knowledge_base 到 ChromaDB")
    parser.add_argument("kb_dir", help="knowledge_base 目录路径")
    parser.add_argument("--dry-run", action="store_true", help="只统计不写入")
    args = parser.parse_args()

    kb = Path(args.kb_dir)
    if not kb.is_dir():
        print(f"错误: 目录不存在 {kb}")
        sys.exit(1)

    files = [f for f in sorted(kb.rglob("*.md")) if f.name != "README.md"]
    print(f"发现 {len(files)} 个 Markdown 文件")

    per_collection: dict[str, dict[str, int]] = {}
    total_chunks = 0

    for f in files:
        text = f.read_text(encoding="utf-8")
        meta, body = parse_frontmatter(text)
        category = str(meta.get("category", "default")).strip() or "default"

        base_meta = {
            "title": str(meta.get("title", "")).strip(),
            "category": category,
            "date": str(meta.get("date", "")).strip(),
            "source": str(meta.get("source", f.stem)).strip(),
            "url": str(meta.get("url", "")).strip(),
            "entities": str(meta.get("entities", "")).strip(),
            "tags": str(meta.get("tags", "")).strip(),
            "source_file": f.name,
        }

        chunks = _split_text(body, base_meta)

        # id 用文件名做 key：文件名在 category 内唯一（编号 001~120），
        # 避免多个文件共享同一 url 导致 id 冲突、upsert 互相覆盖
        key = f.name
        ready = [
            {
                "id": _stable_id(category, key, i),
                "text": c["text"],
                "metadata": c["metadata"],
            }
            for i, c in enumerate(chunks)
        ]

        if not args.dry_run:
            vector_store.upsert_chunks(category, ready)

        per_collection.setdefault(category, {"files": 0, "chunks": 0})
        per_collection[category]["files"] += 1
        per_collection[category]["chunks"] += len(ready)
        total_chunks += len(ready)

    print(f"\n总计: {len(files)} 文件, {total_chunks} chunks, {len(per_collection)} 个知识库:")
    for cat, stat in sorted(per_collection.items()):
        print(f"  [{cat}] {stat['files']} 文件 → {stat['chunks']} chunks")

    if args.dry_run:
        print("\n(dry-run，未写入)")
    else:
        print("\n导入完成。")


if __name__ == "__main__":
    main()
