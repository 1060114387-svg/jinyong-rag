"""文本拆分（纯 Python 递归字符拆分，避免 langchain 依赖问题）。

参考 langchain RecursiveCharacterTextSplitter 的思路：按分隔符优先级递归切分，
直到每块不超过 chunk_size；相邻块保留 chunk_overlap 重叠。
"""
from __future__ import annotations

import re
from typing import Any

from app.core.config import get_settings


def _defaults() -> tuple[int, int]:
    settings = get_settings()
    return (
        int(settings.get("document.default_chunk_size", 500)),
        int(settings.get("document.default_chunk_overlap", 50)),
    )

# 中文友好的分隔符优先级（从大到小）
_DEFAULT_SEPARATORS = ["\n\n", "\n", "。", "！", "？", "；", "，", " ", ""]

_DOC_TYPE_BY_NAME = {
    "人物": "person",
    "人物录": "person",
    "武功": "martial_art",
    "武功录": "martial_art",
    "门派": "sect",
    "门派录": "sect",
    "补正": "correction",
}


def split_text(
    text: str,
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
    separators: list[str] | None = None,
) -> list[str]:
    """递归字符拆分。返回文本块列表。"""
    default_size, default_overlap = _defaults()
    chunk_size = chunk_size or default_size
    chunk_overlap = chunk_overlap or default_overlap
    separators = separators or _DEFAULT_SEPARATORS
    if chunk_overlap >= chunk_size:
        chunk_overlap = max(0, chunk_size - 1)

    chunks: list[str] = []
    _recursive_split(text, separators, chunk_size, chunk_overlap, chunks)
    # 过滤空块
    return [c.strip() for c in chunks if c.strip()]


def _recursive_split(
    text: str,
    separators: list[str],
    chunk_size: int,
    chunk_overlap: int,
    out: list[str],
) -> None:
    if len(text) <= chunk_size:
        out.append(text)
        return

    # 选第一个在文本中出现的分隔符
    sep = ""
    for s in separators:
        if s == "" or s in text:
            sep = s
            break

    if sep == "":
        # 无分隔符，硬切
        _hard_split(text, chunk_size, chunk_overlap, out)
        return

    parts = text.split(sep)
    buf = ""
    for i, part in enumerate(parts):
        piece = part if i == 0 else sep + part
        if len(buf) + len(piece) <= chunk_size:
            buf += piece
        else:
            if buf:
                out.append(buf)
            # 带重叠地继续：保留上一块尾部
            if chunk_overlap > 0 and len(piece) < chunk_size:
                tail = buf[-chunk_overlap:] if buf else ""
                buf = tail + piece
            else:
                buf = piece
            if len(buf) > chunk_size:
                # 单个 piece 就超长，递归用下一级分隔符
                _recursive_split(buf, _next_separators(separators), chunk_size, chunk_overlap, out)
                buf = ""
    if buf:
        out.append(buf)


def _next_separators(separators: list[str]) -> list[str]:
    """返回去掉首个分隔符后的列表（递归到更细的分隔符）。"""
    if len(separators) > 1:
        return separators[1:]
    return [""]


def _hard_split(text: str, chunk_size: int, chunk_overlap: int, out: list[str]) -> None:
    step = chunk_size - chunk_overlap
    i = 0
    while i < len(text):
        out.append(text[i : i + chunk_size])
        if i + chunk_size >= len(text):
            break
        i += step


def split_markdown(
    text: str,
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
) -> list[str]:
    """按 Markdown 二级/三级标题（## / ###）切分，每个条目自成一块。

    适合百科类结构化文档：每个 ## 条目是一个独立、自包含的答案单元。
    超长的单条目再用字符切分兜底。
    """
    default_size, default_overlap = _defaults()
    chunk_size = chunk_size or default_size
    chunk_overlap = chunk_overlap or default_overlap

    # 按 ## 或 ### 切分
    parts = re.split(r"(?=^#{2,3}\s)", text, flags=re.MULTILINE)
    chunks: list[str] = []
    for part in parts:
        part = part.strip()
        if not part or part.startswith("# "):
            continue
        if len(part) <= chunk_size:
            chunks.append(part)
        else:
            # 超长条目：字符递归切分
            sub: list[str] = []
            _recursive_split(part, _DEFAULT_SEPARATORS, chunk_size, chunk_overlap, sub)
            heading_line = _first_heading_line(part)
            for item in sub:
                item = item.strip()
                if not item:
                    continue
                if heading_line and not item.startswith(heading_line):
                    item = f"{heading_line}\n{item}"
                chunks.append(item)

    # 过滤空块
    return [c for c in chunks if c.strip()]


def _first_heading_line(text: str) -> str:
    m = re.search(r"^#{2,3}\s+.+?\s*$", text, flags=re.MULTILINE)
    return m.group(0).strip() if m else ""


def chunk_metadata(chunk: str, doc_name: str | None = None) -> dict[str, Any]:
    """Extract lightweight metadata from a chunk for retrieval reranking."""
    heading = ""
    heading_level = 0
    m = re.search(r"^(\#{2,3})\s+(.+?)\s*$", chunk, flags=re.MULTILINE)
    if m:
        heading_level = len(m.group(1))
        heading = m.group(2).strip()

    entity = _clean_heading_entity(heading)
    doc_type = _infer_doc_type(doc_name or "", heading)
    section = _infer_section(chunk)
    return {
        "heading": heading,
        "heading_level": heading_level,
        "entity": entity,
        "doc_type": doc_type,
        "section": section,
    }


def _clean_heading_entity(heading: str) -> str:
    if not heading:
        return ""
    entity = re.sub(r"[（(].*?[）)]", "", heading).strip()
    entity = re.split(r"[:：\-—｜|]", entity, maxsplit=1)[0].strip()
    return entity[:20]


def _infer_doc_type(doc_name: str, heading: str) -> str:
    source = f"{doc_name} {heading}"
    for key, value in _DOC_TYPE_BY_NAME.items():
        if key in source:
            return value
    return ""


def _infer_section(chunk: str) -> str:
    labels = {
        "师承": ("师承", "师父", "师傅", "传授", "义父"),
        "武功": ("武功", "功夫", "绝技", "神功", "掌", "剑", "刀", "拳", "轻功", "身法"),
        "生平": ("生平", "经历", "结局", "人物", "出生", "后来"),
        "关系": ("父", "母", "妻", "夫", "徒弟", "兄", "妹", "相关人物"),
        "门派": ("门派", "帮", "教", "派", "庄", "寺"),
    }
    for section, keywords in labels.items():
        if any(keyword in chunk for keyword in keywords):
            return section
    return ""
