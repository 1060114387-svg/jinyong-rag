"""问题意图分类、查询改写、置信度与答案校验。"""
from __future__ import annotations

import re
from typing import Any

from app.models import ChatLog
from app.rag.catalog import entities
from app.services.chat.conversation import book_request
from app.services.chat.extractors import (
    _extract_biography_target,
    _extract_intro_topic,
    _extract_name_from_relation_answer,
    _extract_relation_target,
    _extract_who_topic,
    _parse_relation_query,
)
from app.services.chat.text import (
    _clean_answer_text,
    _clean_profile_person_name,
    _has_explicit_intro_verb,
    _is_biography_query,
    _is_creator_query,
    _is_detail_query,
    _is_intro_query,
    _split_sentences,
)

_REFERRING_WORDS = re.compile(r"(它|他|她|其|这个|那个|这|那|他们|她们|它们|这些|那些|该)")

_COMPLEX_INTENTS = {"list", "sort", "compare", "cause", "count", "yes_no", "location", "quote"}

def _classify_question_intent(query: str) -> str:
    q = query.strip()
    if any(word in q for word in ("按先后", "先后排序", "先后排列", "排序", "时间先后", "出场先后")):
        return "sort"
    if any(word in q for word in ("分别", "有哪些", "哪几位", "哪几个人", "列出", "各自", "顺序列出")):
        return "list"
    if any(word in q for word in ("区别", "核心区别", "分别出自", "有没有血缘", "分别是什么", "分别是哪")):
        return "compare"
    if any(word in q for word in ("为什么", "原因", "为何")):
        return "cause"
    if any(word in q for word in ("多少", "几层", "几路", "几招", "几枚", "几代", "第几")):
        return "count"
    if any(word in q for word in ("是不是", "有没有", "会不会", "是同一个人吗", "是两个人吗", "吗？", "吗")):
        return "yes_no"
    if any(word in q for word in ("哪里", "什么地方", "哪座", "哪个省", "地域", "海域", "位置")):
        return "location"
    if any(word in q for word in ("下一句", "第一句话", "开篇", "台词", "口头禅", "词句")):
        return "quote"
    if (_has_explicit_intro_verb(q) or _is_biography_query(q)) and _extract_intro_topic(q):
        return "intro"
    if _parse_relation_query(q):
        return "relation"
    if any(word in q for word in ("死", "结局", "下场")):
        return "death"
    if _is_creator_query(q):
        return "creator"
    if any(word in q for word in ("武功", "功法", "掌法", "剑法", "神功", "招式")):
        return "martial"
    if any(word in q for word in ("兵器", "宝刀", "剑谱", "宝典", "材质", "暗器", "圣火令", "四十二章经")):
        return "weapon"
    if _is_intro_query(q) or _is_biography_query(q):
        return "intro"
    return "fact"

def _dynamic_top_k(query: str, intent: str, default_top_k: int) -> int:
    if intent in {"sort", "list", "compare"}:
        return max(default_top_k, 18)
    if intent in {"cause", "location", "quote", "weapon", "count"}:
        return max(default_top_k, 14)
    if _is_intro_query(query) or _is_detail_query(query) or _is_creator_query(query) or _is_biography_query(query):
        return max(default_top_k, 10)
    return default_top_k

def _dynamic_score_threshold(query: str, intent: str, default_threshold: float) -> float:
    # 冷门道具、排序、地理题经常依赖关键词命中，阈值过高会直接误判无召回。
    if intent in _COMPLEX_INTENTS or intent in {"weapon", "quote"}:
        return min(default_threshold, 0.2)
    if intent in {"intro", "relation", "martial", "death"}:
        return min(default_threshold, 0.28)
    return default_threshold

def _retrieval_confidence(query: str, results: list[dict[str, Any]]) -> dict[str, Any]:
    if not results:
        return {"level": "none", "best_score": 0.0, "exact_entity": False, "keyword_hits": 0}
    best = float(results[0].get("score") or 0)
    entities = _query_terms_for_validation(query)
    exact_entity = False
    keyword_hits = 0
    for item in results[:6]:
        text = item.get("text") or ""
        heading = str(item.get("heading") or "")
        entity = str(item.get("entity") or "")
        if entities and any(term and (term == heading or term == entity or term in text[:500]) for term in entities):
            exact_entity = True
        keyword_hits += sum(1 for term in entities if term and term in text)
    if best >= 0.62 or exact_entity or keyword_hits >= 2:
        level = "strong"
    elif best >= 0.42 or keyword_hits >= 1:
        level = "medium"
    else:
        level = "weak"
    return {"level": level, "best_score": best, "exact_entity": exact_entity, "keyword_hits": keyword_hits}

def _allow_llm_generation(intent: str, confidence: dict[str, Any]) -> bool:
    # 类型不决定是否使用模型。每个领域答案都必须引用本次返回的资料。
    return confidence.get("level") in {"strong", "medium"}

def _validate_final_answer(query: str, answer: str, results: list[dict[str, Any]], intent: str, confidence: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    text = answer.strip()
    if not text:
        return ["empty_answer"]
    if confidence.get("level") == "weak" and "没有找到" not in text and "未在知识库" not in text:
        issues.append("weak_retrieval_answer")
    bad_terms = (
        "AI导读", "知识库原文", "相似度", "来源：", "##", "参考文献", "电视、电影", "相关人物",
        "实体：", "适用问法关键词", "标准答案：", "来源：结构化事实库", "版本口径：", "字段：",
    )
    if any(term in text for term in bad_terms) or re.search(r"(?:^|\s)-\s*[一-鿿]{1,10}：", text):
        issues.append("raw_chunk_or_source_leak")
    if re.search(r"(如下|分别是|包括|有)[：:]\s*$", text):
        issues.append("incomplete_answer")
    if len(text) > 450 and intent not in {"intro", "cause", "compare"}:
        issues.append("too_long_for_fact_question")
    if intent == "list" and not _looks_like_complete_list_answer(text):
        issues.append("list_answer_not_structured")
    if intent == "sort" and not _looks_like_ordered_answer(text):
        issues.append("sort_answer_not_ordered")
    if intent in {"count", "yes_no"} and len(text) > 220:
        issues.append("concise_fact_answer_too_long")
    if _looks_like_question_echo(query, text):
        issues.append("question_echo")
    return issues

def _looks_like_complete_list_answer(answer: str) -> bool:
    if "没有找到" in answer or "未在知识库" in answer:
        return True
    separators = answer.count("、") + answer.count("；") + answer.count("；") + answer.count("，")
    numbered = len(re.findall(r"(?:^|\s)\d+[.、]", answer))
    return separators >= 2 or numbered >= 2

def _looks_like_ordered_answer(answer: str) -> bool:
    if "没有找到" in answer or "未在知识库" in answer:
        return True
    return bool(re.search(r"(1[.、].*2[.、])|先.*再.*后|→|->|第一.*第二", answer))

def _looks_like_question_echo(query: str, answer: str) -> bool:
    q = query.strip("？? ")
    if len(q) < 3:
        return False
    return bool(re.search("谁|什么|哪|怎么|几|为何", q)) and (answer.startswith(q + "是") or answer.startswith(q + "为"))

def _fallback_for_query(query: str) -> str:
    book = book_request(query)
    if book:
        return f"知识库里没有找到《{book[0]}》的{book[1]}资料。"
    if re.search(r"第[一二三四五六七八九十百千零两0-9]+[回章]", query):
        return "现有资料中没有找到对应章节的依据，无法确认具体内容。"
    topic = _extract_intro_topic(query) or _extract_relation_target(query) or query.strip("？? ")
    topic = re.sub(r"^(按时间先后排序|按出场先后排序|按先后排序|按时间先后排列)[：:]", "", topic).strip()
    if len(topic) > 28:
        return "知识库里没有找到这个问题的明确答案。"
    return f"知识库里没有找到关于{topic}的明确答案。"

def _query_terms_for_validation(query: str) -> list[str]:
    terms: list[str] = []
    for token in re.findall(r"《[^》]{2,12}》|[\u4e00-\u9fff]{2,8}", query):
        token = token.strip("《》")
        if token in {"什么", "怎么", "为什么", "分别", "哪些", "先后", "排序", "对应", "最终", "核心", "一共", "原本", "是不是", "有没有", "会不会"}:
            continue
        if any(word in token for word in ("什么", "怎么", "多少", "哪里", "哪座", "哪个", "先后排序")):
            continue
        if token not in terms:
            terms.append(token)
    return terms[:6]

def _rewrite_query(query: str, history_logs: list[ChatLog]) -> str:
    from app.services.chat.catalog_answer import resolve_subject
    return resolve_subject(query,history_logs)

def _resolve_meta_context_question(query: str, history_logs: list[ChatLog]) -> tuple[str, str, str]:
    q = query.strip().strip("？?")
    if not q:
        return "", "", ""

    if book_request(q):
        return "", "", ""

    if _asks_previous_question(q):
        last = _last_history_log(history_logs, include_meta=True)
        if not last:
            return "", "我还没有看到上一条问题。", "meta_previous_question_empty"
        return "", f"你上一条问的是：{last.question}", "meta_previous_question"

    if _asks_previous_answer(q):
        last = _last_history_log(history_logs, include_meta=True)
        if not last:
            return "", "我还没有上一条回答。", "meta_previous_answer_empty"
        return "", f"我刚才回答的是：{last.answer}", "meta_previous_answer"

    if _asks_previous_subject(q):
        last = _last_history_log(history_logs, include_meta=False)
        topic = _topic_from_history_log(last) if last else ""
        if not topic:
            return "", "我还不能确定你指的是哪位人物，请明确说出名字。", "meta_previous_subject_empty"
        return "", f"刚才主要说的是{topic}。", "meta_previous_subject"

    if _asks_continue_detail(q):
        last = _last_history_log(history_logs, include_meta=False)
        topic = _topic_from_history_log(last) if last else ""
        if not topic:
            return "", "请告诉我要继续介绍哪位人物。", "meta_continue_missing_subject"
        return f"详细介绍一下{topic}", "", "meta_continue_rewrite"

    if _asks_rewrite_previous(q) and not entities(q) and not re.search(r"(?:概括|总结)一下.+", q):
        last = _last_history_log(history_logs, include_meta=False)
        if not last:
            return "", "我还没有上一条可改写的回答。", "meta_rewrite_empty"
        if _asks_brief_previous(q):
            return "", _briefen_previous_answer(last.answer), "meta_brief_previous_answer"
        return "", _rephrase_previous_answer(last.answer), "meta_rephrase_previous_answer"

    return "", "", ""

def _asks_previous_question(q: str) -> bool:
    return any(word in q for word in ("上一条问", "上一个问题", "刚才问", "刚刚问", "我刚才问", "我上一句问", "前一个问题"))

def _asks_previous_answer(q: str) -> bool:
    return any(word in q for word in ("刚才回答", "刚刚回答", "上一条回答", "上一个回答", "你刚才答", "你刚才回答", "你刚才说了什么", "刚才你说了什么"))

def _asks_previous_subject(q: str) -> bool:
    return any(word in q for word in ("刚才说的是谁", "刚才那个人是谁", "刚刚说的是谁", "上面说的是谁", "上一条说的是谁", "刚才提到的是谁"))

def _asks_continue_detail(q: str) -> bool:
    stripped = q.strip(" ，。")
    return stripped in {"继续", "继续介绍", "继续说", "接着说", "详细说说", "展开说说", "再详细点", "详细点", "多说点"}

def _asks_rewrite_previous(q: str) -> bool:
    return any(word in q for word in ("换个说法", "再讲一遍", "换种说法", "换个角度", "再说一次", "重新说", "再说一遍", "通俗点", "简单点", "简短点", "简洁点", "短一点", "概括一下", "总结一下"))

def _asks_brief_previous(q: str) -> bool:
    return any(word in q for word in ("简短", "简洁", "短一点", "简单点", "概括", "总结"))

def _last_history_log(history_logs: list[ChatLog], include_meta: bool = True) -> ChatLog | None:
    for log in reversed(history_logs):
        if include_meta or not _is_meta_context_log(log):
            return log
    return None

def _is_meta_context_log(log: ChatLog) -> bool:
    trace = ((log.retrieval_params or {}).get("trace") or {})
    return trace.get("intent") == "meta_context"

def _topic_from_history_log(log: ChatLog | None) -> str:
    if not log:
        return ""
    book = book_request(((log.retrieval_params or {}).get("trace") or {}).get("rewritten_query") or log.question or "")
    if book:
        return book[0]
    parsed = _parse_relation_query(log.question or "")
    if parsed:
        name = _extract_name_from_relation_answer(log.answer or "")
        if name:
            return name
    answer_topic = _extract_context_topic_from_answer(log.answer or "")
    if answer_topic:
        return answer_topic
    return _extract_context_topic(log.question or "")

def _extract_context_topic_from_answer(answer: str) -> str:
    text = _clean_answer_text(answer or "")
    patterns = [
        r"^([\u4e00-\u9fff·]{2,8})(?:，|是)",
        r"刚才主要说的是([\u4e00-\u9fff·]{2,8})",
        r"(?:生父|父亲|母亲|师父|妻子|伴侣)是([\u4e00-\u9fff·]{2,8})",
    ]
    for pattern in patterns:
        m = re.search(pattern, text)
        if not m:
            continue
        name = _clean_profile_person_name(m.group(1)) or m.group(1)
        if name and name not in {"你上一条", "我刚才", "知识库"}:
            return name
    return ""

def _briefen_previous_answer(answer: str) -> str:
    text = _clean_answer_text(answer or "")
    if not text:
        return "上一条回答为空，无法概括。"
    sentences = _split_sentences(text)
    short = "".join(sentences[:1]) if sentences else text
    if len(short) > 120:
        short = short[:120].rstrip("，,；; ") + "。"
    return f"简短说：{short}"

def _rephrase_previous_answer(answer: str) -> str:
    text = _clean_answer_text(answer or "")
    if not text:
        return "上一条回答为空，无法改写。"
    return f"换个说法：{text}"

def _resolve_omitted_intro_question(query: str, history_logs: list[ChatLog]) -> tuple[str, str]:
    if book_request(query) or not _is_bare_intro_request(query):
        return query, ""
    topic = _context_topic_from_history(history_logs)
    if topic:
        return f"介绍一下{topic}", ""
    return query, "请告诉我要介绍哪位人物，例如“介绍一下阿九”或“详细介绍一下萧峰”。"

def _is_bare_intro_request(query: str) -> bool:
    text = query.strip().strip("？?")
    bare = {
        "介绍一下", "介绍下", "介绍", "讲讲", "说说", "聊聊", "简介",
        "详细介绍一下", "详细介绍", "完整介绍一下", "完整介绍",
    }
    if text in bare:
        return True
    topic = _extract_intro_topic(query)
    return _is_intro_query(query) and not topic

def _context_topic_from_history(history_logs: list[ChatLog]) -> str:
    for log in reversed(history_logs[-3:]):
        topic = _extract_context_topic(log.question or "")
        if topic:
            return topic
    return ""

def _extract_context_topic(query: str) -> str:
    query = query.strip().strip("？?")
    candidates = [
        _extract_intro_topic(query),
        _extract_who_topic(query),
        _extract_biography_target(query),
        _extract_relation_target(query),
    ]
    parsed = _parse_relation_query(query)
    if parsed:
        candidates.append(parsed[0])
    m = re.match(r"^([\u4e00-\u9fff]{2,8})(?:的|是|有没有|会不会|最终|后来|为什么|怎么)", query)
    if m:
        candidates.append(m.group(1))
    for candidate in candidates:
        candidate = candidate.strip(" ，。的")
        candidate = re.sub(r"的(?:真实身份|身份|父亲|母亲|师父|师傅|生平|经历|结局|下场)$", "", candidate)
        if 2 <= len(candidate) <= 8 and not any(word in candidate for word in ("什么", "怎么", "如何", "哪些", "介绍", "详细")):
            return candidate
    return ""
