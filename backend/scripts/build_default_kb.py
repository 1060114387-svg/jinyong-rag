"""把项目内置的金庸事实集整理成可上传的 Markdown 知识库文档。

用法（在 backend 目录）：
    python scripts/build_default_kb.py
默认输出到仓库根目录的 knowledge_base/，文件名被 splitter 用于识别文档类型。
"""

from __future__ import annotations

import re
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
FACTS_DIR = BACKEND_DIR / "app" / "rag" / "facts"
OUT_DIR = BACKEND_DIR.parent / "knowledge_base"

sys.path.insert(0, str(BACKEND_DIR))


def _flatten(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        return "、".join(part for part in (_flatten(item) for item in value) if part)
    if isinstance(value, dict):
        return "；".join(f"{key}：{_flatten(item)}" for key, item in value.items() if _flatten(item))
    return str(value)


def _subject_facts(filename: str) -> dict[str, list[dict[str, Any]]]:
    data = json.loads((FACTS_DIR / filename).read_text(encoding="utf-8"))
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for fact in data.get("facts") or []:
        subjects = [
            str(subject).strip() for subject in (fact.get("subjects") or []) if str(subject).strip()
        ]
        if filename == "people_qa.json":
            # 猜人物题的 subjects 是线索，不能逐个当成人物标题。
            answer = fact.get("answer", "")
            guess = re.match(r"这位人物是([^。；，]+)", answer)
            if guess:
                fact = {**fact, "answer": f"人物线索包括{'、'.join(subjects)}。{answer}"}
                subjects = [guess.group(1)]
            else:
                subjects = [
                    x
                    for x in subjects
                    if x in answer
                    and x
                    not in {
                        "师父",
                        "女儿",
                        "师姐",
                        "教主",
                        "掌门",
                        "女弟子",
                        "誓言",
                        "出家为僧",
                        "轻功",
                        "用毒",
                        "亲生儿子",
                        "新修版",
                        "三联版",
                        "旧版",
                        "出身",
                        "核心门规",
                        "吸血",
                        "排行第三",
                        "传承规矩",
                        "武功尽失",
                        "疯癫后",
                        "基础内功",
                    }
                ]
                subjects = subjects[:1]
        if not subjects:
            subjects = ["综合"]
        for subject in subjects:
            grouped[subject].append(fact)
    return grouped


def _write_qa_doc(
    filename: str, title: str, source: str, grouped: dict[str, list[dict[str, Any]]]
) -> int:
    lines: list[str] = [
        f"# {title}",
        "",
        f"> 由内置事实集 {source} 整理，按主题分条；关键词可用于自然语言检索。",
        "",
    ]
    count = 0
    for subject in sorted(grouped):
        lines.append(f"## {subject}")
        lines.append("")
        seen: set[tuple[str, str]] = set()
        for fact in grouped[subject]:
            answer = str(fact.get("answer") or "").strip()
            triggers = [str(t).strip() for t in (fact.get("triggers") or []) if str(t).strip()]
            if not answer:
                continue
            key = (answer, "、".join(triggers))
            if key in seen:
                continue
            seen.add(key)
            trigger_text = "、".join(dict.fromkeys(triggers))
            if trigger_text:
                lines.append(f"- 关键词：{trigger_text}。{answer}")
            else:
                lines.append(f"- {answer}")
            count += 1
        lines.append("")
    target = OUT_DIR / filename
    target.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return count


def _write_martial_doc() -> int:
    data = json.loads((FACTS_DIR / "martial_arts.json").read_text(encoding="utf-8"))
    lines: list[str] = [
        "# 武功录",
        "",
        "> 由内置武功事实集 martial_arts.json 整理，每个武功独立成节。",
        "",
    ]
    count = 0
    for item in data.get("items") or []:
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        lines.append(f"## {name}")
        lines.append("")
        lines.append(f"- 类型：{item.get('type') or '武功'}")
        if item.get("book"):
            lines.append(f"- 出处：{item['book']}")
        aliases = item.get("aliases") or []
        if aliases:
            lines.append(f"- 别名：{'、'.join(str(alias) for alias in aliases)}")
        for key, value in (item.get("facts") or {}).items():
            flat = _flatten(value)
            if flat:
                lines.append(f"- {key}：{flat}")
                count += 1
        lines.append("")
    target = OUT_DIR / "武功录.md"
    target.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return count


def _write_faq() -> int:
    faq = json.loads((FACTS_DIR / "faq.json").read_text(encoding="utf-8"))

    lines: list[str] = ["# 补正条目常见问答", "", "> 由 faq.json 的问答映射整理，用于补充常见问法。", ""]
    items = faq["additional"] | faq["exact"]
    for question, answer in items.items():
        question = str(question).strip()
        answer = str(answer).strip()
        if not question or not answer:
            continue
        lines.append(f"## {question}")
        lines.append("")
        lines.append(answer)
        lines.append("")
    target = OUT_DIR / "06_补正条目_常见问答.md"
    target.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return len(items)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    from app.rag.catalog import render

    catalog_text = render()
    (OUT_DIR / "江湖档案.md").write_text(catalog_text, encoding="utf8")
    summary: dict[str, int] = {"江湖档案.md": catalog_text.count("## ")}
    specs = [
        ("人物录.md", "金庸武侠人物录", "people_qa.json"),
        ("事件录.md", "金庸武侠事件录", "events_qa.json"),
        ("门派录.md", "金庸武侠门派录", "organizations_qa.json"),
        ("物品录.md", "金庸武侠物品录", "items_qa.json"),
        ("深度问答录.md", "金庸武侠深度问答录", "deep_structured_qa.json"),
    ]
    for filename, title, source in specs:
        summary[filename] = _write_qa_doc(filename, title, source, _subject_facts(source))
    summary["武功录.md"] = _write_martial_doc()
    summary["06_补正条目_常见问答.md"] = _write_faq()

    print(f"知识库文档已写入 {OUT_DIR}")
    for filename, count in summary.items():
        path = OUT_DIR / filename
        print(f"  {filename}: {count} 条, {path.stat().st_size} bytes")


if __name__ == "__main__":
    main()
