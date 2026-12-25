"""对话日志与数据分析接口。"""
from __future__ import annotations

import csv
import io
from datetime import timedelta

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.date_utils import parse_iso_datetime, utc_now
from app.core.deps import get_current_user, has_permission, require_admin
from app.core.exceptions import BizError
from app.core.response import success
from app.models import ChatLog, KnowledgeBase, User

router = APIRouter(prefix="/logs", tags=["对话日志"])


@router.get("")
def list_logs(
    user_id: int | None = None,
    keyword: str | None = Query(default=None),
    kb_id: int | None = None,
    start: str | None = None,
    end: str | None = None,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
    db: Session = Depends(get_db),
    cur: User = Depends(get_current_user),
):
    all_logs = _collect_logs(
        db, cur, keyword=keyword, user_id=user_id, kb_id=kb_id, start=start, end=end,
    )
    total = len(all_logs)
    logs = all_logs[(page - 1) * size: page * size]
    return success({
        "total": total,
        "page": page,
        "size": size,
        "items": [_info(l) for l in logs],
    })


@router.get("/export")
def export_logs(
    start: str | None = None,
    end: str | None = None,
    kb_id: int | None = None,
    keyword: str | None = None,
    user_id: int | None = None,
    db: Session = Depends(get_db),
    cur: User = Depends(require_admin),
):
    """导出日志为 CSV。"""
    logs = _collect_logs(
        db, cur, keyword=keyword, user_id=user_id, kb_id=kb_id, start=start, end=end,
    )

    buf = io.StringIO()
    buf.write("﻿")  # BOM for Excel
    writer = csv.writer(buf)
    writer.writerow(["ID", "用户ID", "提问", "回答", "来源知识库", "响应(ms)", "时间"])
    for l in logs:
        kb_names = "、".join(sorted({str(src.get("kb_name") or "") for src in (l.sources or []) if src.get("kb_name")}))
        writer.writerow([l.id, l.user_id, l.question, l.answer, kb_names, l.response_ms, l.created_at])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=chat_logs.csv"},
    )


@router.get("/analytics/overview")
def analytics(db: Session = Depends(get_db), cur: User = Depends(require_admin)):
    """对话数据分析：总数、成功率、平均响应、热门问题、知识库分布、7 日趋势。"""
    logs = _apply_log_visibility(db.query(ChatLog), cur).all()
    total = len(logs)
    avg_ms = [(l.response_ms,) for l in logs]
    avg = round(sum(r[0] for r in avg_ms) / total, 1) if total else 0
    success_count = sum(1 for l in logs if _is_successful_answer(l))
    success_rate = round(success_count / total * 100, 1) if total else 0

    # 热门问题（简单按前 20 字分组计数）
    freq: dict[str, int] = {}
    kb_freq: dict[str, int] = {}
    user_freq: dict[int, int] = {}
    today = utc_now().date()
    trend_map = {(today - timedelta(days=i)).isoformat(): 0 for i in range(6, -1, -1)}
    for l in logs:
        key = l.question[:20]
        freq[key] = freq.get(key, 0) + 1
        user_freq[l.user_id] = user_freq.get(l.user_id, 0) + 1
        day = l.created_at.date().isoformat() if l.created_at else ""
        if day in trend_map:
            trend_map[day] += 1
        for src in l.sources or []:
            kb_name = src.get("kb_name") or "未知知识库"
            kb_freq[kb_name] = kb_freq.get(kb_name, 0) + 1
    hot = sorted(freq.items(), key=lambda x: x[1], reverse=True)[:10]
    kb_hits = sorted(kb_freq.items(), key=lambda x: x[1], reverse=True)[:10]
    users = {}
    if user_freq:
        users = {u.id: u.username for u in db.query(User).filter(User.id.in_(list(user_freq))).all()}
    user_activity = [
        {"user_id": uid, "username": users.get(uid, f"用户{uid}"), "count": count}
        for uid, count in sorted(user_freq.items(), key=lambda item: item[1], reverse=True)[:10]
    ]

    return success({
        "total": total,
        "avg_response_ms": avg,
        "success_count": success_count,
        "success_rate": success_rate,
        "hot_questions": [{"question": k, "count": v} for k, v in hot],
        "kb_hits": [{"kb_name": k, "count": v} for k, v in kb_hits],
        "user_activity": user_activity,
        "daily_trend": [{"date": k, "count": v} for k, v in trend_map.items()],
    })


@router.delete("")
def cleanup_logs(
    before: str | None = None,
    days: int | None = Query(default=None, ge=1),
    db: Session = Depends(get_db),
    cur: User = Depends(require_admin),
):
    """手动清理过期日志：传 before 日期，或传 days 清理 N 天以前。"""
    cutoff = parse_iso_datetime(before, field="清理截止时间") if before else None
    if cutoff is None and days:
        cutoff = utc_now() - timedelta(days=days)
    if cutoff is None:
        raise BizError(msg="请提供 before 或 days", code=400)
    rows_query = _apply_log_visibility(db.query(ChatLog), cur).filter(ChatLog.created_at < cutoff)
    rows = rows_query.all()
    count = len(rows)
    for row in rows:
        db.delete(row)
    db.commit()
    return success({"deleted": count})


@router.get("/{log_id}")
def get_log(log_id: int, db: Session = Depends(get_db), cur: User = Depends(get_current_user)):
    l = db.get(ChatLog, log_id)
    if not l:
        return success(None)
    if not _can_view_log(cur, l, db):
        raise BizError(msg="无权查看", code=403)
    return success(_info(l))


def _collect_logs(
    db: Session,
    cur: User,
    *,
    keyword: str | None = None,
    user_id: int | None = None,
    kb_id: int | None = None,
    start: str | None = None,
    end: str | None = None,
) -> list[ChatLog]:
    q = _apply_log_visibility(db.query(ChatLog), cur)
    if user_id and (has_permission(cur, "logs.view_all") or has_permission(cur, "logs.view_department")):
        q = q.filter(ChatLog.user_id == user_id)
    if keyword:
        q = q.filter(or_(ChatLog.question.contains(keyword), ChatLog.answer.contains(keyword)))
    start_dt = parse_iso_datetime(start, field="开始时间")
    if start_dt:
        q = q.filter(ChatLog.created_at >= start_dt)
    end_dt = parse_iso_datetime(end, field="结束时间", end_of_day=True)
    if end_dt:
        q = q.filter(ChatLog.created_at <= end_dt)
    logs = q.order_by(ChatLog.created_at.desc()).all()
    if kb_id is not None:
        kb = db.get(KnowledgeBase, kb_id)
        kb_name = kb.name if kb else None
        logs = [log for log in logs if _log_has_kb(log, kb_id, kb_name)]
    return logs


def _log_has_kb(log: ChatLog, kb_id: int, kb_name: str | None = None) -> bool:
    if kb_id in ((log.retrieval_params or {}).get('trace') or {}).get('kb_ids',[]):return True
    for src in log.sources or []:
        try:
            if src.get("kb_id") is not None and int(src.get("kb_id")) == int(kb_id):
                return True
        except Exception:
            pass
        # 兼容升级前没有 kb_id 的旧日志：按知识库名称兜底匹配。
        if kb_name and src.get("kb_name") == kb_name:
            return True
    return False


def _is_successful_answer(log: ChatLog) -> bool:
    """成功=给出了有效答案（兜底/拒答/超时/被校验拦截都算失败）。"""
    answer = (log.answer or "").strip()
    trace = ((log.retrieval_params or {}).get("trace") or {})
    path = str(trace.get("answer_path") or "")
    if trace.get('unanswered') or path=='retrieval_error':return False
    if not answer:
        return False
    if path.startswith(("blocked:", "meta_", "clarify_")) or path in {
        "no_retrieval_results", "no_kb", "retrieval_timeout",
        "intent_guide", "dialogue_rule", "security_rule",
    }:
        return False
    if not trace:
        # 兼容没有 trace 的旧日志
        return bool(log.sources)
    return True


def _apply_log_visibility(query, cur: User):
    """按权限收敛日志范围：全部 / 本部门 / 仅本人。列表、导出、统计、清理共用。"""
    if has_permission(cur, "logs.view_all"):
        return query
    if has_permission(cur, "logs.view_department"):
        return query.join(User, ChatLog.user_id == User.id).filter(User.dept == cur.dept)
    return query.filter(ChatLog.user_id == cur.id)


def _can_view_log(cur: User, log: ChatLog, db: Session) -> bool:
    if has_permission(cur, "logs.view_all") or log.user_id == cur.id:
        return True
    if not has_permission(cur, "logs.view_department"):
        return False
    owner = db.get(User, log.user_id)
    return bool(owner and owner.dept and owner.dept == cur.dept)


def _info(l: ChatLog) -> dict:
    return {
        "id": l.id,
        "session_id": l.session_id,
        "user_id": l.user_id,
        "question": l.question,
        "answer": l.answer,
        "sources": l.sources,
        "retrieval_params": l.retrieval_params,
        "response_ms": l.response_ms,
        "created_at": l.created_at.isoformat() if l.created_at else None,
    }
