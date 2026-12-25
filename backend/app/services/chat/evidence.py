"""一次请求的证据标识和引用顺序。只允许当前检索结果中的片段。"""

import re


def source_key(row):
    return row["kb_id"], row["doc_id"], row["chunk_index"]


def cite(trace, *rows):
    trace["evidence"] = list(dict.fromkeys(source_key(row) for row in rows))


def cited_rows(results, trace):
    if trace.get("unanswered") or trace["answer_path"].startswith(("clarify_", "blocked:")):
        return []
    rows = {source_key(row): row for row in results}
    return [rows[key] for key in trace.get("evidence", ()) if key in rows]


def matching_sections(question, results):
    """仅按本轮命中的实际标题匹配。不能用文件名或外部问答表代替正文。"""
    title = question.strip().rstrip("？?")
    return [
        row
        for row in results
        if title
        and (row.get("heading") or "").strip().rstrip("？?") == title
        and row["text"].partition("\n")[0].lstrip("# ").strip().rstrip("？?") == title
        and row["text"].partition("\n")[2].strip()
    ]


_CHAPTER = re.compile(r"第\s*([零〇一二两三四五六七八九十百千0-9]{1,8})\s*[章回]")
_QUOTE = re.compile(
    r"(?:第一|最后一|上[一半]|下[一半]|开头第?一)句|原话|台词|原文(?:是|怎么|写|内容|[？?。]|$)|(?:引用|摘录|给出|贴出|逐字).{0,12}原文"
)
_QUOTED = re.compile(r"[“‘「『\"']([^”’」』\"']+)[”’」』\"']")


def _ordinal(value):
    if value.isdecimal():
        return int(value)
    # 将“第十二回”和“第12回”视为同一章节，避免把普通数字当成章号。
    digits = "零一二三四五六七八九"
    units = {"十": 10, "百": 100, "千": 1000}
    total = part = 0
    for char in value.replace("两", "二").replace("〇", "零"):
        if char in units:
            total += (part or 1) * units[char]
            part = 0
        elif char in digits:
            part = 10 * part + digits.index(char)
        else:
            return value
    return total + part


def _chapters(text):
    return {_ordinal(token) for token in _CHAPTER.findall(text)}


def chapter_rows(question, results):
    requested = _chapters(question)
    if not requested:
        return results
    matches, found = [], set()
    for row in results:
        numbers = _chapters(row["text"][:1000])
        if requested.intersection(numbers):
            matches.append(row)
            found.update(numbers)
    return matches if requested <= found else []


def requires_passage(question):
    return bool(_CHAPTER.search(question) or _QUOTE.search(question))


def _compact(text):
    return re.sub(r"[\s，。！？、；：,.!?:;“”‘’「」『』\"']", "", text)


def passage_mismatch(question, answer, cited):
    """章节号须有依据。问原话时，逐条检查引文能否在同一引用正文中连续找到。"""
    texts = [row["text"][:1000] for row in cited]
    numbers = _chapters(question) | _chapters(answer)
    if numbers and not numbers.issubset(set().union(*map(_chapters, texts))):
        return True
    if not _QUOTE.search(question):
        return False
    # 标题可能只是复述问题，不能拿它当作原文。
    bodies = [_compact(re.sub(r"(?m)^#+[^\n]*", "", text)) for text in texts]
    quotes = _QUOTED.findall(answer) or [re.split(r"[：:]", answer, maxsplit=1)[-1]]
    for quote in quotes:
        value = _compact(quote)
        if not value or not any(value in body for body in bodies):
            return True
    return False
