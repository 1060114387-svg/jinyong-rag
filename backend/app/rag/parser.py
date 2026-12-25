"""文档格式解析：txt/docx/pdf/md → 纯文本。"""
from __future__ import annotations

import re
from pathlib import Path

from app.core.exceptions import BizError


def parse_file(file_path: str) -> str:
    """根据扩展名解析文档，返回纯文本。"""
    ext = Path(file_path).suffix.lower().lstrip(".")
    if ext == "txt" or ext == "md":
        text = _parse_text(file_path)
    elif ext == "docx":
        text = _parse_docx(file_path)
    elif ext == "pdf":
        text = _parse_pdf(file_path)
    else:
        raise BizError(msg=f"不支持的文件格式: {ext}", code=400)
    return _clean_text(text)


def _clean_text(text: str) -> str:
    """去掉 BOM/零宽字符/控制字符，统一换行并压缩多余空行。"""
    text = (text or "").replace("\ufeff", "").replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u200b", "").replace("\u200c", "").replace("\u200d", "")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    text = "\n".join(line.rstrip() for line in text.splitlines())
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _parse_text(file_path: str) -> str:
    for encoding in ("utf-8", "gbk", "gb2312", "latin-1"):
        try:
            with open(file_path, "r", encoding=encoding) as f:
                return f.read()
        except UnicodeDecodeError:
            continue
    # 兜底
    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        return f.read()


def _parse_docx(file_path: str) -> str:
    from docx import Document as DocxDocument
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = DocxDocument(file_path)
    parts: list[str] = []
    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, doc)
            text = para.text.strip()
            if not text:
                continue
            style = (para.style.name if para.style is not None else "") or ""
            lowered = style.lower()
            # 保留标题层级与列表等基本格式，便于 Markdown 切分器识别条目。
            if lowered.startswith("heading") or style.startswith("标题"):
                match = re.search(r"(\d+)", style)
                level = min(6, max(1, int(match.group(1)))) if match else 2
                parts.append(f"{'#' * level} {text}")
            elif "list" in lowered or "列表" in style:
                prefix = "1. " if ("number" in lowered or "编号" in style) else "- "
                parts.append(f"{prefix}{text}")
            else:
                parts.append(text)
        elif isinstance(child, CT_Tbl):
            table = Table(child, doc)
            for row in table.rows:
                cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
                if any(cells):
                    parts.append(" | ".join(cells))
    return "\n".join(parts)


def _parse_pdf(file_path: str) -> str:
    from PyPDF2 import PdfReader
    reader = PdfReader(file_path)
    parts: list[str] = []
    for page in reader.pages:
        t = page.extract_text() or ""
        if t.strip():
            parts.append(t)
    return "\n".join(parts)
