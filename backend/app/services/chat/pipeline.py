"""一次请求共用一个范围、规范问题和持久化出口。"""

from dataclasses import dataclass
import math
import re
import time
from app.core.config import get_settings
from app.core.date_utils import parse_iso_datetime
from app.core.exceptions import BizError
from app.models import ChatLog, Document
from app.rag import retriever, llm
from app.services.chat import runtime as rt, query as queries
from app.services.chat.schemas import validate_retrieval
from app.services.chat.evidence import cited_rows
from app.services.chat.generation import generate, generate_assistant
from app.services.chat.conversation import assistant_intent, may_address_assistant


def _validate(body):
    validate_retrieval(body.top_k, body.score_threshold)
    if not re.search(r"[^\W_]", body.question) or len(body.question) > 2000:
        raise BizError("请输入 1 到 2000 字的有效问题", code=400)
    start = parse_iso_datetime(body.uploaded_start, field="上传开始时间")
    end = parse_iso_datetime(body.uploaded_end, field="上传结束时间", end_of_day=True)
    if start and end and start > end:
        raise BizError("上传开始时间不能晚于截止时间", code=400)
    return start, end


def _document_filter(db, records, fmt, start, end):
    # 日期过滤必须在排序和截断之前完成。
    if not (start or end):
        return {"format": fmt} if fmt else None
    docs = db.query(Document.id).filter(Document.kb_id.in_([k.id for k in records]))
    if fmt:
        docs = docs.filter(Document.format == fmt)
    if start:
        docs = docs.filter(Document.uploaded_at >= start)
    if end:
        docs = docs.filter(Document.uploaded_at <= end)
    ids = [i for i, in docs.all()]
    return {"doc_id": {"$in": ids}} if ids else {}


def _mask(data, settings):
    if isinstance(data, str):
        return rt._mask_sensitive_text(data, settings)
    if isinstance(data, dict):
        return {k: _mask(v, settings) for k, v in data.items()}
    if isinstance(data, list):
        return [_mask(v, settings) for v in data]
    return data


@dataclass(frozen=True, slots=True)
class Turn:
    question: str
    instruction: str = ""
    answer: str = ""
    path: str = ""


def _direct_reply(db, user, session_id, raw, corrected, question, settings, trace):
    refusal = rt._refusal_answer(raw, settings) or rt._refusal_answer(corrected, settings)
    if refusal:
        return (refusal, "security_rule")
    chat_intent = assistant_intent(question)
    if chat_intent:
        trace["intent"] = chat_intent
        answer = generate_assistant(question, trace)
        return (answer, trace["answer_path"])
    for path, handler in (
        ("intent_guide", lambda: rt._non_query_intent_answer(question)),
        ("system_data", lambda: rt._system_stats_answer(question, db, user)),
        ("dialogue_rule", lambda: rt._dialogue_rule_answer(question, settings)),
    ):
        answer = handler()
        if answer:
            return (answer, path)
    if re.fullmatch(r"我(?:的)?第一个问题(?:是什么)?[？?]?", question):
        first = db.query(ChatLog).filter(ChatLog.session_id == session_id).order_by(ChatLog.id).first()
        trace["intent"] = "meta_context"
        return (
            f"你最早问的是：{first.question}" if first else "还没有之前的问题。",
            "meta_first_question",
        )
    return None


def _resolve_context(question, logs, trace):
    meta, answer, path = queries._resolve_meta_context_question(question, logs)
    instruction = ""
    if path in {"meta_brief_previous_answer", "meta_rephrase_previous_answer"}:
        previous = queries._last_history_log(logs, include_meta=False)
        if previous and previous.sources:
            # 用原来的问题重新检索当前有权访问的资料，避免直接把上一条回答复制给用户。
            meta = ((previous.retrieval_params or {}).get("trace") or {}).get(
                "rewritten_query"
            ) or previous.question
            instruction = question
            answer = ""
    if answer:
        trace["intent"] = "meta_context"
        return Turn(question, answer=answer, path=path)
    question, clarify = queries._resolve_omitted_intro_question(meta or question, logs)
    if clarify:
        return Turn(question, answer=clarify, path="clarify_missing_intro_subject")
    if not instruction and llm.llm_enabled() and may_address_assistant(question):
        answer = generate_assistant(question, trace, tentative=True)
        if answer:
            trace["intent"] = "assistant"
            return Turn(question, answer=answer, path=trace["answer_path"])
    return Turn(question, instruction)


def _retrieval_parameters(question, body, sess, settings):
    intent = queries._classify_question_intent(question)
    top_k = (
        body.top_k
        or sess.top_k
        or queries._dynamic_top_k(question, intent, int(settings.get("retrieval.default_top_k", 5)))
    )
    threshold = body.score_threshold if body.score_threshold is not None else sess.score_threshold
    if threshold is None:
        threshold = queries._dynamic_score_threshold(
            question, intent, float(settings.get("retrieval.default_score_threshold", 0.35))
        )
    return intent, top_k, threshold


def _retrieve(question, records, where, body, sess, settings, trace):
    kb_ids = {k.name: k.id for k in records}
    intent, top_k, threshold = _retrieval_parameters(question, body, sess, settings)
    trace.update(
        intent=intent,
        rewritten_query=question,
        kb_ids=list(kb_ids.values()),
        kb_names=list(kb_ids),
        top_k=top_k,
        score_threshold=threshold,
        document_format=body.document_format,
        uploaded_start=body.uploaded_start,
        uploaded_end=body.uploaded_end,
    )
    models = {k.name: k.embedding_model for k in records}
    search_start = time.perf_counter()
    try:
        results = (
            []
            if where == {}
            else rt._call_with_timeout(
                lambda: retriever.retrieve(
                    query=question,
                    kb_names=list(kb_ids),
                    top_k=top_k,
                    score_threshold=threshold,
                    where=where,
                    kb_models=models,
                ),
                int(settings.get("retrieval.timeout_seconds", 30)),
            )
        )
    finally:
        trace["timing_ms"]["retrieval"] = round((time.perf_counter() - search_start) * 1000, 1)
    for item in results:
        item["kb_id"] = kb_ids.get(item["kb_name"])
    trace.update(
        result_count=len(results),
        results=[rt._trace_result(r) for r in results[:8]],
        best_score=results[0]["score"] if results else 0,
        answer_path="",
    )
    return results


_FOLLOWUP = re.compile(r"^(?:那|这|它|他|她|接着|继续|再|上文|刚才|前面|还有|其中)")


def _model_history(logs, corrected, kb_ids, where, instruction, settings):
    # 独立提问、带过滤的检索和改写都无需向外部模型发送历史。
    if instruction or where is not None or not _FOLLOWUP.match(corrected) or not llm.llm_enabled():
        return []
    allowed = set(kb_ids)
    recent = []
    for log in reversed(logs):
        previous = (log.retrieval_params or {}).get("trace") or {}
        if not log.sources or not allowed.issuperset(previous.get("kb_ids") or []):
            continue
        if not all(src.get("kb_id") in allowed for src in log.sources):
            continue
        recent.append(log)
        if len(recent) >= llm.MAX_HISTORY_TURNS:
            break
    history = [
        {"role": role, "content": _mask(value, settings)}
        for log in reversed(recent)
        for role, value in (("user", log.question), ("assistant", log.answer))
    ]
    return rt._truncate_history_by_tokens(history, int(settings.get("chat.max_context_tokens", 2000)))


def _answer(question, results, history, trace, instruction, settings):
    answer_start = time.perf_counter()
    answer = generate(question, results, trace["intent"], history, trace, instruction=instruction)
    trace["timing_ms"]["answer_total"] = round((time.perf_counter() - answer_start) * 1000, 1)
    max_length = int(settings.get("retrieval.max_answer_length", 500))
    if max_length > 0 and len(answer) > max_length:
        answer = answer[: max_length - 1] + "…"
    no_answer = not trace.get("llm_used") and any(
        s in answer for s in ("没有找到", "未在知识库", "资料不足")
    )
    if no_answer:
        trace["unanswered"] = True
    return answer


def respond(db, user, sess, body):
    started = time.perf_counter()
    start, end = _validate(body)
    settings = get_settings()
    raw = body.question.strip()
    corrected = rt._correct_query(raw, settings)
    question = _mask(corrected, settings)
    trace = {"llm_used": False, "llm_status": "not_called", "timing_ms": {}}

    def finish(answer, path, *, sources=None, related=None):
        trace.update(answer_path=path, related=related or [])
        safe_q, safe_a, safe_sources, safe_trace = _mask([raw, answer, sources or [], trace], settings)
        log = rt._save_log(
            db,
            sess.id,
            user.id,
            safe_q,
            safe_a,
            safe_sources,
            body,
            math.ceil(1000 * (time.perf_counter() - started)),
            safe_trace,
        )
        return rt._answer_payload(safe_a, safe_sources, log)

    reply = _direct_reply(db, user, sess.id, raw, corrected, question, settings, trace)
    if reply:
        return finish(*reply)
    logs = (
        db.query(ChatLog)
        .filter(ChatLog.session_id == sess.id)
        .order_by(ChatLog.id.desc())
        .limit(int(settings.get("chat.max_context_turns", 10)))
        .all()[::-1]
    )
    turn = _resolve_context(question, logs, trace)
    if turn.answer:
        return finish(turn.answer, turn.path)
    ids = body.kb_ids if body.kb_ids is not None else sess.kb_ids
    records = rt._resolve_kb_records(ids, db, user)
    if not records:
        return finish("当前没有可访问的知识库，请联系管理员授权或重新选择知识库。", "no_kb")
    where = _document_filter(db, records, body.document_format, start, end)
    rewritten = queries._rewrite_query(turn.question, logs)
    question = _mask(rt._rewrite_vague_question(rewritten, settings), settings)
    try:
        results = _retrieve(question, records, where, body, sess, settings, trace)
    except retriever.RetrievalUnavailable as exc:
        return finish(str(exc), "retrieval_error")
    except TimeoutError:
        return finish("检索超时，请稍后重试或缩小检索范围。", "retrieval_timeout")
    if not results:
        return finish(queries._fallback_for_query(question), "no_retrieval_results")
    history = _model_history(logs, corrected, trace["kb_ids"], where, turn.instruction, settings)
    answer = _answer(question, results, history, trace, turn.instruction, settings)
    cited = cited_rows(results, trace)
    return finish(
        answer,
        trace["answer_path"],
        sources=[rt._source_item(row) for row in cited],
        related=rt._related_questions(cited, question) if cited else [],
    )
