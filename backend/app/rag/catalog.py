"""目录用于识别人名与生成文档。实际问答从本次检索的文档读取字段。"""

import json
import re
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def catalog():
    return json.loads((Path(__file__).parent / "facts" / "catalog.json").read_text(encoding="utf8"))


def records():
    return catalog()["人物"]


@lru_cache(maxsize=1)
def aliases():
    names = {name: name for group in catalog().values() for name in group}
    for name, profile in records().items():
        for alias in profile.get("别名", "").split("、"):
            if alias:
                names.setdefault(alias, name)
    return names


@lru_cache(maxsize=1)
def _matcher():
    return re.compile("|".join(map(re.escape, sorted(aliases(), key=len, reverse=True))))


def entities(text):
    return list(dict.fromkeys(aliases()[m.group()] for m in _matcher().finditer(text)))


def render():
    lines = ["# 江湖档案", ""]
    for category, items in catalog().items():
        for name, fields in items.items():
            lines.extend([f"## {name}｜{category}", ""])
            lines.extend(f"- {label}：{value}" for label, value in fields.items())
            lines.append("")
    return "\n".join(lines)
