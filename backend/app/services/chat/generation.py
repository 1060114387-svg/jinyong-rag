"""模型优先的回答生成。模型只接收用户问题、允许的历史和本轮授权材料。"""

import logging
import re
import time

from app.core.config import get_settings
from app.rag import llm, retriever
from app.rag.catalog import entities, records
from app.services.chat.catalog_answer import RELATIONS, direct_relation, field_for, relation_mismatch
from app.services.chat.conversation import assistant_reply, book_request, person_request
from app.services.chat.evidence import chapter_rows, cite, matching_sections, passage_mismatch
from app.services.chat.local_answer import local_answer
from app.services.chat.query import (
    _allow_llm_generation,
    _fallback_for_query,
    _retrieval_confidence,
    _validate_final_answer,
)
from app.services.chat.runtime import _mask_sensitive_text

logger = logging.getLogger(__name__)


def _model_call(trace, operation, fn, *args):
    """只记录状态、异常类和耗时，避免把请求正文和凭据写入日志。"""
    start = time.perf_counter()
    for key in ("source_numbers", "llm_finish", "llm_error_type", "llm_http_status", "llm_validation"):
        trace.pop(key, None)
    trace.update(llm_operation=operation, llm_status="attempted", llm_attempted=True)
    trace["llm_attempts"] = trace.get("llm_attempts", 0) + 1
    try:
        text = fn(*args, diagnostics=trace)
        if text and text.strip():
            trace["llm_status"] = "accepted"
            return text.strip()
        if trace["llm_status"] == "attempted":
            trace["llm_status"] = "empty"
    except Exception as exc:
        trace.update(llm_status="error", llm_error_type=type(exc).__name__)
        if isinstance(getattr(exc, "status_code", None), int):
            trace["llm_http_status"] = exc.status_code
        logger.warning("LLM %s failed (%s)", operation, type(exc).__name__)
    finally:
        timing = trace.setdefault("timing_ms", {})
        timing["model"] = round(timing.get("model", 0) + (time.perf_counter() - start) * 1000, 1)
    return ""


def generate_assistant(question, trace, *, tentative=False):
    if llm.llm_enabled():
        answer = _model_call(trace, "assistant", llm.describe_assistant, question)
        if answer:
            trace.update(llm_used=True, answer_path="llm_assistant")
            return answer
        if tentative:
            return ""
        trace["local_fallback"] = True
    else:
        trace["llm_status"] = "disabled"
    trace["answer_path"] = "assistant"
    return assistant_reply(question)


def _evidence_rows(question, results):
    # 已明确要介绍一个作品或人物时，避免把只在同一作品中出现的人物都当成主角。
    book = book_request(question)
    person = person_request(question)
    if book or person:
        subject = (book or person)[0]
        cards = [row for row in results if row.get("heading") in (subject + "｜专题", subject + "｜人物")]
        if cards and (not person or not person[1] or person[1] in cards[0]["text"]):
            return cards[:2]
    sections = matching_sections(question, results)
    relation = direct_relation(question)
    if relation:
        subject, key = relation
        cards = [
            row
            for row in results
            if row.get("heading") == subject + "｜人物" and f"- {key}：" in row["text"][:1000]
        ]
        if cards:
            return (cards + sections)[:4]
    return sections[:2] or results[:8]


def _track_focus(question, answer, trace):
    if field_for(question) not in RELATIONS:
        return
    subjects = [n for n in entities(question) if n in records()]
    targets = [n for n in entities(answer) if n in records() and n not in subjects]
    if len(subjects) == 1 and len(targets) == 1:
        trace.update(focus=targets[0], pair=[subjects[0], targets[0]])


def _validate_response(question, text, cited, intent, confidence, max_length):
    issues = _validate_final_answer(question, text, cited, intent, confidence)
    # 短句也可以完整回答两项列表或排序题。
    issues = [i for i in issues if i not in {"list_answer_not_structured", "sort_answer_not_ordered"}]
    if max_length > 0 and len(text) > max_length:
        issues.append("too_long")
    if passage_mismatch(question, text, cited):
        issues.append("passage_mismatch")
    if relation_mismatch(question, text, cited):
        issues.append("relation_mismatch")
    return issues


def generate(question, results, intent, history, trace, *, instruction=""):
    """先生成，校验失败最多纠正一次。超时、过滤、明确缺少依据时不重试。"""
    if re.match(r"^(?:那么|那)?[他她]", question):
        trace["answer_path"] = "clarify_reference"
        return "你指的是哪位人物？请补充名字。"
    results = chapter_rows(question, results)
    if not results:
        trace["answer_path"] = "blocked:missing_evidence"
        return _fallback_for_query(question)
    confidence = _retrieval_confidence(question, results)
    trace["confidence"] = confidence
    if not _allow_llm_generation(intent, confidence):
        trace["answer_path"] = "blocked:weak_evidence"
        return _fallback_for_query(question)
    if not llm.llm_enabled():
        trace["llm_status"] = "disabled"
        return local_answer(question, results, trace)
    pair = retriever.role_evidence(question, results)
    # 唯一称谓线索与对应档案共同构成一个可引用的证据单元，映射回两条真实出处。
    groups = [pair] if pair else [[row] for row in _evidence_rows(question, results)]
    if pair:
        trace["identity_link"] = True
    if direct_relation(question):
        # 指代已还原为明确问句，无需再向模型发送上一轮的人名和答案。
        history = []
    settings = get_settings()
    chunks = [
        "\n\n".join(_mask_sensitive_text(row["text"][:1000], settings) for row in group)
        for group in groups
    ]
    max_length = int(settings.get("retrieval.max_answer_length", 500))
    for attempt in range(2):
        text = _model_call(trace, "generate", llm.generate_answer, question, chunks, history, instruction)
        if trace["llm_status"] == "insufficient":
            trace["answer_path"] = "blocked:insufficient"
            return _fallback_for_query(question)
        if text:
            cited = [row for i in trace["source_numbers"] for row in groups[i - 1]]
            issues = _validate_response(question, text, cited, intent, confidence, max_length)
            if not issues:
                trace.update(llm_used=True, answer_path="llm")
                cite(trace, *cited)
                _track_focus(question, text, trace)
                return text
            trace.pop("source_numbers", None)
            trace.update(llm_status="rejected", llm_validation=issues)
        if attempt or not llm.can_retry(trace):
            break
        trace["llm_retry_reason"] = trace["llm_status"]
        if trace.get("llm_validation"):
            trace["llm_retry_issues"] = trace["llm_validation"]
    trace["local_fallback"] = True
    return local_answer(question, results, trace)
