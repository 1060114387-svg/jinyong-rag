"""只读检查指定知识库的原文、索引和覆盖情况。默认使用项目的 SQLite 数据库。"""

from __future__ import annotations
import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import statistics
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.core.config import get_settings, resolve_storage_path
from app.rag import chroma_client, parser, splitter


def audit(name):
    cfg = get_settings()
    path = cfg.get("database.url", "sqlite:///./storage/app.db")
    if not path.startswith("sqlite:///"):
        raise ValueError("该工具仅支持 SQLite 数据库")
    file = Path(resolve_storage_path(path.removeprefix("sqlite:///")))
    with closing(sqlite3.connect(file.as_uri() + "?mode=ro", uri=True)) as db:
        key = db.execute(
            "select id,embedding_model from knowledge_bases where name=?", (name,)
        ).fetchone()
        if not key:
            raise ValueError("指定知识库不存在")
        rows = db.execute(
            "select id,name,format,file_path,chunk_count,chunk_size,chunk_overlap from documents where kb_id=? order by id",
            (key[0],),
        ).fetchall()
    # 仅打开已有集合，不在原索引上创建集合、写入或重排向量。
    col = chroma_client.get_client().get_collection(chroma_client._safe_collection_name(name))
    data = col.get(include=["documents", "metadatas", "embeddings"])
    texts = dict(zip(data["ids"], data["documents"]))
    meta = dict(zip(data["ids"], data["metadatas"]))
    vecs = np.asarray(data["embeddings"], dtype=np.float32)
    report = {
        "kb": name,
        "embedding": key[1],
        "chunks": len(texts),
        "dimension": int(vecs.shape[1]) if vecs.size else 0,
        "invalid_vectors": (
            int(np.count_nonzero(~np.isfinite(vecs).all(1) | (np.linalg.norm(vecs, axis=1) == 0)))
            if vecs.size
            else 0
        ),
        "mismatches": [],
        "documents": {},
    }
    seen = set()
    facts = Counter()
    bodies = Counter()
    people = {}
    books = {}
    for doc_id, filename, fmt, fp, count, size, overlap in rows:
        local = (
            Path(resolve_storage_path(cfg.get("storage.upload_dir", "./storage/uploads"))) / Path(fp).name
        )
        if not local.is_file():
            report["mismatches"].append([doc_id, "missing_upload"])
            continue
        original = ROOT.parent / "knowledge_base" / Path(filename).name
        split = splitter.split_markdown if fmt == "md" else splitter.split_text
        text = parser.parse_file(str(local))
        parts = split(text, size, overlap)
        lengths = list(map(len, parts))
        report["documents"][str(doc_id)] = {
            "name": filename,
            "chunks": len(parts),
            "chars": len(text),
            "median_chars": statistics.median(lengths) if lengths else 0,
            "shorter_than_30": sum(x < 30 for x in lengths),
            "same_as_seed": original.read_bytes() == local.read_bytes() if original.is_file() else None,
        }
        if count != len(parts):
            report["mismatches"].append([doc_id, "count"])
        for i, chunk in enumerate(parts):
            k = f"{doc_id}_{i}"
            seen.add(k)
            m = meta.get(k) or {}
            if texts.get(k) != chunk or (m.get("doc_id"), m.get("chunk_index"), m.get("doc_name")) != (
                doc_id,
                i,
                filename,
            ):
                report["mismatches"].append([k, "text_or_metadata"])
            if fmt != "md":
                continue
            heading, _, body = chunk.partition("\n")
            body = body.strip()
            if body:
                bodies[body] += 1
            facts.update(re.findall(r"^- 关键词：[^。\n]*。(.+)$", body, re.M))
            fields = dict(re.findall(r"^- ([^：\n]+)：(.+)$", body, re.M))
            subject = heading.removeprefix("## ").partition("｜")[0]
            if heading.endswith("｜人物"):
                people[subject] = fields
            if heading.endswith("｜专题") and "主角" in fields:
                books[subject] = fields
    report.update(
        orphan_ids=sorted(set(texts) - seen),
        repeated_markdown_bodies=sum(bodies.values()) - len(bodies),
        keyword_facts=sum(facts.values()),
        unique_keyword_facts=len(facts),
        people=len(people),
        people_with_intro=sum(bool(row.get("简介")) for row in people.values()),
        books={k: list(v) for k, v in books.items()},
        missing_leads=sorted(
            {p for row in books.values() for p in row["主角"].split("、")} - set(people)
        ),
    )
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--kb", default="金庸武侠知识库")
    args = cli.parse_args()
    result = audit(args.kb)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(int(bool(result["mismatches"] or result["invalid_vectors"] or result["orphan_ids"])))
