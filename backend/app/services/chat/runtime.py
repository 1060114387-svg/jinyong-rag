"""对话运行时支撑：安全规则、检索超时、日志与响应。"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import accessible_kb_ids
from app.models import ChatLog, Document, KnowledgeBase, User
from app.services.chat.schemas import MessageIn

_settings = get_settings()
DEFAULT_TOP_K: int = int(_settings.get("retrieval.default_top_k", 5))
DEFAULT_SCORE_THRESHOLD: float = float(_settings.get("retrieval.default_score_threshold", 0.5))

# 检索超时由共享线程池承载。原实现用 with ThreadPoolExecutor(...)：
# future.result(timeout=...) 抛出超时后，__exit__ 仍会 shutdown(wait=True)，
# 实际要等慢检索跑完才返回，超时形同虚设。共享线程池既避免每次请求新建/泄漏
# 线程，也保证 future.result 超时后立即返回。
_RETRIEVAL_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="chat-retrieval")


def _call_with_timeout(fn, timeout_seconds: int):
    future = _RETRIEVAL_EXECUTOR.submit(fn)
    try:
        return future.result(timeout=max(1, timeout_seconds))
    except FutureTimeoutError as exc:
        future.cancel()
        raise TimeoutError() from exc


def _non_query_intent_answer(query: str) -> str:
    if any(word in query for word in ("怎么上传", "上传文档", "添加文档", "导入文档")):
        return "请进入知识库管理，选择目标知识库后打开文档管理，可以上传 txt、docx、pdf、md 文件，也可以拖拽或选择文件夹上传。"
    if any(word in query for word in ("怎么创建知识库", "新建知识库", "创建知识库")):
        return (
            "请进入知识库管理页面，点击新建知识库，填写名称、描述、部门、负责人和 Embedding 模型后保存。"
        )
    if any(word in query for word in ("怎么改权限", "权限分配", "授权")):
        return "请进入知识库管理页面使用授权功能，或进入用户管理、角色管理页面配置角色权限。"
    if query.strip("？?。 ") in {"你好", "您好", "嗨", "哈喽", "你好呀"}:
        return "你好！想聊哪位侠客、哪门武功或哪段故事？"
    if query.strip("？?。 ") in {"谢谢", "多谢", "谢谢你"}:
        return "不客气，随时来聊金庸武侠。"
    if query.strip("？?。 ") in (
        "系统帮助",
        "使用帮助",
        "怎么使用",
        "怎么使用这个系统",
        "怎么使用机器人",
    ):
        return "你可以先创建知识库并上传文档，然后在对话页选择知识库提问；管理员还可以配置角色、系统参数、规则和日志。"
    return ""


def _rewrite_vague_question(query: str, settings: Any) -> str:
    rewrites = settings.get("security.question_rewrites", {}) or {}
    if isinstance(rewrites, dict):
        for pattern, replacement in rewrites.items():
            if str(pattern) and str(pattern) in query:
                return query.replace(str(pattern), str(replacement))
    return query


_TRADITIONAL = str.maketrans(
    "楊過師誰親義張無趙喬蕭劍龍黃書與個們麼學會門術雙紹傳幫風兒幾稱對絕練創裡樓開劇敵處葉體爺嗎說斷臂",
    "杨过师谁亲义张无赵乔萧剑龙黄书与个们么学会门术双绍传帮风儿几称对绝练创里楼开剧敌处叶体爷吗说断臂",
)


def _correct_query(query: str, settings: Any) -> str:
    corrections = (
        settings.get("security.corrections", {}) or settings.get("correction.replacements", {}) or {}
    )
    if isinstance(corrections, list):
        corrections = {
            str(item.get("wrong", "")): str(item.get("right", ""))
            for item in corrections
            if isinstance(item, dict)
        }
    if not isinstance(corrections, dict):
        corrections = {}
    corrected = query.translate(_TRADITIONAL)
    for wrong, right in corrections.items():
        wrong = str(wrong).strip()
        right = str(right).strip()
        if wrong and right:
            corrected = corrected.replace(wrong, right)
    corrected = re.sub("郭静(?=的|是|会|和|与|娶|[？?]|$)", "郭靖", corrected)
    if corrected != query:
        return corrected
    try:
        import pycorrector  # type: ignore

        result = pycorrector.correct(query)
        if isinstance(result, tuple) and result:
            candidate = str(result[0])
            return candidate or query
        if isinstance(result, str):
            return result or query
    except Exception:
        pass
    return corrected


def _dialogue_rule_answer(query: str, settings: Any) -> str:
    rules = settings.get("security.dialogue_rules", []) or []
    if not isinstance(rules, list):
        return ""
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        keyword = str(rule.get("keyword", "")).strip()
        answer = str(rule.get("answer", "")).strip()
        if keyword in {"版本", "帮助"} and query.strip("？?。 ") not in {
            keyword,
            "系统" + keyword,
            "查看" + keyword,
            "当前" + keyword,
            "软件" + keyword,
            "系统" + keyword + "是多少",
        }:
            continue
        if keyword and answer and keyword in query:
            return answer
    return ""


def _truncate_history_by_tokens(history: list[dict[str, str]], max_tokens: int) -> list[dict[str, str]]:
    # 中文场景下用字符数近似 token，保留最近上下文。
    if max_tokens <= 0:
        return history
    kept: list[dict[str, str]] = []
    total = 0
    for item in reversed(history):
        length = len(item.get("content", ""))
        if kept and total + length > max_tokens:
            break
        kept.append(item)
        total += length
    return list(reversed(kept))


def _as_string_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        return [item.strip() for item in re.split(r"[,，\n]", value) if item.strip()]
    return []


def _refusal_answer(query: str, settings: Any) -> str:
    keywords = _as_string_list(settings.get("security.refusal_keywords", []))
    if not keywords:
        return ""
    if any(keyword and keyword in query for keyword in keywords):
        return str(
            settings.get("security.refusal_message", "这个问题暂不支持回答。") or "这个问题暂不支持回答。"
        )
    return ""


def _mask_sensitive_text(text: str, settings: Any) -> str:
    if not text:
        return text
    masked = text
    for word in _as_string_list(settings.get("security.sensitive_words", [])):
        if not word:
            continue
        masked = re.sub(re.escape(word), "*" * min(len(word), 8), masked, flags=re.IGNORECASE)
    return masked


def _trace_result(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "doc_name": result.get("doc_name"),
        "kb_name": result.get("kb_name"),
        "score": result.get("score"),
        "match_type": result.get("match_type"),
        "heading": result.get("heading"),
        "entity": result.get("entity"),
        "chunk_index": result.get("chunk_index"),
    }


def _resolve_kb_records(kb_ids: list[int] | None, db: Session, user: User) -> list[KnowledgeBase]:
    q = db.query(KnowledgeBase).filter(KnowledgeBase.status == 1)
    allowed_ids = accessible_kb_ids(user, db)
    if allowed_ids is not None:
        if not allowed_ids:
            return []
        q = q.filter(KnowledgeBase.id.in_(allowed_ids))
    if kb_ids:
        q = q.filter(KnowledgeBase.id.in_(kb_ids))
    return q.all()


def _resolve_kb_names(kb_ids: list[int] | None, db: Session, user: User) -> list[str]:
    return [kb.name for kb in _resolve_kb_records(kb_ids, db, user)]


def _system_stats_answer(query: str, db: Session, user: User) -> str:
    """回答“我有多少个知识库/多少份文档”这类系统数据统计问题。"""
    q = query.strip()
    if not any(word in q for word in ("多少", "几份", "几个", "几篇")) or "知识库" not in q:
        return ""
    wants_docs = any(word in q for word in ("文档", "资料", "文件")) and any(
        word in q for word in ("多少", "几份", "几篇")
    )
    asks_kb_count = bool(
        re.search(
            r"(?:多少|几)\s*(?:个|座)?\s*知识库|知识库\s*(?:一共|总共|共)?\s*(?:有)?\s*(?:多少|几)\s*(?:个|座)",
            q,
        )
    )
    if not wants_docs and not asks_kb_count:
        return ""
    allowed_ids = accessible_kb_ids(user, db)
    kb_query = db.query(KnowledgeBase).filter(KnowledgeBase.status == 1)
    if allowed_ids is not None:
        if not allowed_ids:
            return "你当前还没有可访问的知识库。"
        kb_query = kb_query.filter(KnowledgeBase.id.in_(allowed_ids))
    kb_count = kb_query.count()
    if wants_docs:
        doc_query = (
            db.query(Document)
            .join(KnowledgeBase, Document.kb_id == KnowledgeBase.id)
            .filter(KnowledgeBase.status == 1)
        )
        if allowed_ids is not None:
            doc_query = doc_query.filter(KnowledgeBase.id.in_(allowed_ids))
        doc_count = doc_query.count()
        return f"你当前可访问 {kb_count} 个知识库，共 {doc_count} 份文档。"
    return f"你当前可访问 {kb_count} 个知识库。"


def _related_questions(results: list[dict[str, Any]], query: str = "") -> list[str]:
    """追问必须能在引用的同一份档案内找到相应字段。无合适字段时不推荐。"""
    from app.services.chat.catalog_answer import _entries, field_for
    from app.services.chat.conversation import book_request
    from app.rag.catalog import records

    prompts = {
        "师父": "{name}的师父是谁？",
        "武功": "{name}会哪些武功？",
        "门派": "{name}属于哪个门派？",
        "妻子": "{name}的妻子是谁？",
        "丈夫": "{name}的丈夫是谁？",
        "父亲": "{name}的父亲是谁？",
        "母亲": "{name}的母亲是谁？",
        "作品": "{name}出自哪部小说？",
        "简介": "介绍一下{name}",
    }
    book_prompts = {
        "主角": "《{name}》的主角是谁？",
        "背景": "《{name}》的时代背景是什么？",
        "主题": "《{name}》想表达什么？",
        "简介": "《{name}》讲了什么？",
    }
    book = book_request(query)
    asked = book[1] if book else field_for(query)
    suggestions = []
    for name, entry in _entries(results).items():
        if "主角" in entry.fields:
            choices = book_prompts
        elif name in records():
            choices = prompts
        else:
            continue
        if not re.fullmatch(r"[一-鿿·]{2,12}", name):
            continue
        for field, template in choices.items():
            if field != asked and entry.fields.get(field):
                prompt = template.format(name=name)
                if prompt not in suggestions and prompt.rstrip("？") != query.rstrip("？?"):
                    suggestions.append(prompt)
                    if len(suggestions) == 3:
                        return suggestions
    return suggestions


def _message_details(log: ChatLog) -> dict:
    """即时消息和历史消息共用展示字段。旧版生成的原文片段不再当作追问。"""
    trace = (log.retrieval_params or {}).get("trace") or {}
    related = trace.get("related") or []
    if any(
        not isinstance(x, str)
        or x.startswith("您可能还想知道")
        or re.search(r"[\r\n#]|关键词：|｜人物|｜专题", x)
        for x in related
    ):
        rows = [
            dict(src, heading=src.get("text", "").partition("\n")[0].removeprefix("## ").strip())
            for src in log.sources or []
        ]
        related = _related_questions(rows, trace.get("rewritten_query") or log.question)
    path = trace.get("answer_path", "")
    if trace.get("unanswered") or path.startswith("blocked:") or path == "no_retrieval_results":
        mode = "资料不足"
    elif path in ("retrieval_error", "retrieval_timeout"):
        mode = "检索异常"
    elif not path:
        mode = ""
    elif trace.get("llm_used"):
        mode = "模型生成" if trace.get("llm_status") == "accepted" else "模型辅助"
    elif trace.get("local_fallback"):
        mode = "本地回退"
    elif path in ("catalog", "verified_fact", "exact_document"):
        mode = "知识库直答"
    elif log.sources:
        mode = "本地提取"
    else:
        mode = "系统回复"
    return {
        "related": related,
        "answer_mode": mode,
        "timing_ms": trace.get("timing_ms") or {},
        "model_name": trace.get("llm_model") or "",
        "model_status": trace.get("llm_status") or "",
        "model_used": bool(trace.get("llm_used")),
        "model_tokens": trace.get("llm_tokens") or {},
        "model_attempts": trace.get("llm_attempts", 0),
        "model_retry_reason": trace.get("llm_retry_reason", ""),
    }


def _source_item(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "kb_id": r.get("kb_id"),
        "doc_id": r.get("doc_id"),
        "doc_name": r.get("doc_name"),
        "kb_name": r.get("kb_name"),
        "score": r.get("score"),
        "chunk_index": r.get("chunk_index"),
        "text": (r.get("text") or "")[:1000],
    }


def _answer_payload(answer: str, sources: list[dict], log: ChatLog) -> dict:
    return {
        "id": log.id,
        "question": log.question,
        "answer": answer,
        "sources": sources,
        **_message_details(log),
        "response_ms": log.response_ms,
        "created_at": log.created_at.isoformat() if log.created_at else None,
    }


def _save_log(
    db: Session,
    sid: int,
    uid: int,
    q: str,
    a: str,
    sources: list[dict],
    body: MessageIn,
    ms: int,
    trace: dict[str, Any] | None = None,
) -> ChatLog:
    settings = get_settings()
    default_top_k = int(settings.get("retrieval.default_top_k", DEFAULT_TOP_K))
    default_threshold = float(settings.get("retrieval.default_score_threshold", DEFAULT_SCORE_THRESHOLD))
    # 实际检索分支的动态 top_k / 阈值优先于请求参数默认值，保证日志可复现。
    trace_top_k = trace.get("top_k") if isinstance(trace, dict) else None
    trace_threshold = trace.get("score_threshold") if isinstance(trace, dict) else None
    retrieval_params = {
        "top_k": body.top_k or trace_top_k or default_top_k,
        "score_threshold": (
            body.score_threshold
            if body.score_threshold is not None
            else (trace_threshold if trace_threshold is not None else default_threshold)
        ),
    }
    if trace:
        retrieval_params["trace"] = trace
    log = ChatLog(
        session_id=sid,
        user_id=uid,
        question=q,
        answer=a,
        sources=sources,
        retrieval_params=retrieval_params,
        response_ms=ms,
    )
    db.add(log)
    db.commit()
    db.refresh(log)
    return log
