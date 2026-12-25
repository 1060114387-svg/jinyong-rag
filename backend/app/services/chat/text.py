"""纯文本清洗、分句与答案终稿格式化工具。"""

from __future__ import annotations

import re

from app.core.config import get_settings

_settings = get_settings()
MAX_ANSWER_LEN: int = int(_settings.get("retrieval.max_answer_length", 500))
FALLBACK_ANSWER = "未在知识库中找到相关答案，请换个问题试试。"


def _has_explicit_intro_verb(query: str) -> bool:
    return any(word in query for word in ("介绍", "讲讲", "说说", "聊聊", "简介", "概括"))


def _is_intro_query(query: str) -> bool:
    return _has_explicit_intro_verb(query) or any(word in query for word in ("是什么", "是谁"))


def _is_detail_query(query: str) -> bool:
    return any(
        word in query for word in ("缺陷", "弱点", "弊端", "问题", "修炼", "修练", "怎么练", "如何练")
    )


def _is_creator_query(query: str) -> bool:
    return any(
        word in query for word in ("谁创", "谁创造", "谁创立", "谁创建", "谁发明", "谁所创", "创始人")
    )


def _is_biography_query(query: str) -> bool:
    return any(word in query for word in ("生平", "经历", "一生", "故事"))


def _clean_profile_person_name(name: str) -> str:
    name = name.strip(" ，。、；：:()（）〈〉<>[]【】")
    name = re.sub(r"\[[0-9]+\]", "", name)
    if not (2 <= len(name) <= 8):
        return ""
    if any(word in name for word in ("金庸", "小说", "人物", "武功", "门派", "母亲为", "父亲为")):
        return ""
    return name


def _clean_answer_text(text: str) -> str:
    text = text.strip()
    text = re.sub(r"-?\s*关键词[：:][^。\n]*。", "", text)
    text = _remove_reference_sections(text)
    text = re.sub(r"^#{1,6}\s*[^\n]+\n", "", text)
    text = re.sub(r"^#{1,6}\s*", "", text)
    text = text.replace("**", "")
    text = re.sub(r"\[[0-9]+\]", "", text)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s*(参考|参考书目|参考文献)\s.*$", "", text)
    text = _remove_profile_field_noise(text)
    text = re.sub(r"(修练难处|修炼难处|修练缺陷|修炼缺陷|解决方法)\s+", "", text)
    text = re.sub(r"(中文名|别称|所属书籍|出现次数|属性|类型|书籍|修行方法)\s+不详\s*", "", text)
    text = text.replace(" 。", "。").replace(" ，", "，")
    return text.strip()


def _remove_reference_sections(text: str) -> str:
    section_markers = (
        "电视、电影",
        "影视作品",
        "曾饰演",
        "曾经饰演",
        "演员表",
        "相关人物",
        "参考",
        "参考文献",
        "参考书目",
        "注释",
        "以上内容来自",
        "书中描述",
        "对话",
        "佚事",
        "版本差异",
        "不同版本",
        "影视形象",
        "剧集",
        "电影改编",
        "游戏改编",
    )
    cut = len(text)
    for marker in section_markers:
        idx = text.find(marker)
        if idx >= 0:
            cut = min(cut, idx)
    return text[:cut]


def _remove_profile_field_noise(text: str) -> str:
    field_words = (
        "金庸武侠小说人物",
        "姓名",
        "绰号",
        "别名",
        "门派",
        "师父",
        "徒弟",
        "家庭",
        "武功",
        "轻功",
        "内功",
        "绝技",
        "兵器",
        "儿子",
        "国 籍",
        "民 族",
        "出生地",
        "人物出处",
        "属性",
        "类型",
        "书籍",
    )
    starts: list[int] = []
    for word in field_words:
        m = re.search(rf"(?:^|\s){re.escape(word)}(?:\s|[：:])", text)
        if m:
            starts.append(m.start())
    intro_patterns = (
        r"[\u4e00-\u9fff]{2,8}[，,]\s*金庸",
        r"[\u4e00-\u9fff]{2,8}\s*是金庸",
        r"金庸小说",
        r"金庸武侠小说",
    )
    intro_starts = [m.start() for pattern in intro_patterns for m in re.finditer(pattern, text)]
    if starts and intro_starts:
        first_field = min(starts)
        later_intro = [pos for pos in intro_starts if pos > first_field]
        if later_intro:
            return text[min(later_intro) :].strip()
    return text


def _split_sentences(text: str) -> list[str]:
    pieces = re.split(r"(?<=[。！？])", text)
    sentences: list[str] = []
    for piece in pieces:
        piece = piece.strip()
        if not piece:
            continue
        if len(piece) > 120 and "。" not in piece:
            clauses = re.split(r"\s{2,}|(?<=，)", piece)
            sentences.extend(c.strip() for c in clauses if c.strip())
        else:
            sentences.append(piece)
    return sentences


def _bad_intro_sentence(sentence: str) -> bool:
    bad_terms = (
        "不详",
        "参考文献",
        "来源请求",
        "取自",
        "中文名：",
        "人物出处：",
        "关键词：",
        "适用问法关键词：",
    )
    if any(term in sentence for term in bad_terms):
        return True
    if "##" in sentence or sentence.count(" - ") >= 4 or sentence.count("- ") >= 8:
        return True
    if len(sentence) > 180 and not re.search(r"[。！？]", sentence):
        return True
    cleaned = re.sub(r"[，。、；：:！!？?\s]", "", sentence)
    return len(cleaned) < 12


def _ensure_sentence_end(sentence: str) -> str:
    sentence = sentence.strip()
    if sentence.endswith(("。", "！", "？")):
        return sentence
    return sentence + "。"


def _finalize_answer_text(answer: str) -> str:
    answer = answer.strip()
    answer = re.sub(r"(?is)AI\s*导读.*?(?:知识库原文|$)", "", answer).strip()
    answer = re.sub(r"(?m)^[-\s]*\[!\].*$", "", answer)
    answer = re.sub(r"(?m)^[-\s]*知识库原文.*$", "", answer)
    answer = re.sub(r"(?m)^[-\s]*来源：.*$", "", answer)
    answer = re.sub(r"(?m)^[-\s]*(实体|适用问法关键词|标准答案|版本口径|字段)：.*$", "", answer)
    answer = re.sub(r"（相似度\s*\d+%）", "", answer)
    answer = re.sub(r"\s+", " ", answer)
    answer = answer.replace(" 。", "。").replace(" ，", "，")
    answer = answer.lstrip("，。、；：: \t\r\n")
    answer = answer.strip()
    if not answer:
        return FALLBACK_ANSWER
    if re.search(r"(如下|分别是|包括|有)[：:]\s*$", answer):
        return FALLBACK_ANSWER
    max_answer_len = int(
        get_settings().get("retrieval.max_answer_length", MAX_ANSWER_LEN) or MAX_ANSWER_LEN
    )
    if max_answer_len > 0 and len(answer) > max_answer_len:
        answer = answer[:max_answer_len].rstrip() + "..."
    return answer


def _normalize_question_prefix(query: str) -> str:
    text = query.strip()
    prefixes = (
        "分别介绍一下",
        "分别介绍下",
        "分别介绍",
        "请介绍一下",
        "介绍一下",
        "介绍下",
        "介绍",
        "请说说",
        "说说",
        "讲讲",
        "聊聊",
        "说一下",
        "讲一下",
        "帮我介绍一下",
        "帮我说说",
        "我想知道",
    )
    changed = True
    while changed:
        changed = False
        for prefix in prefixes:
            if text.startswith(prefix):
                text = text[len(prefix) :].lstrip(" ：:，,。的")
                changed = True
    return text
