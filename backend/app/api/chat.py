"""对话 HTTP 路由。鉴权与会话归属检查集中在这里。"""

from fastapi import APIRouter, Depends
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.exceptions import BizError
from app.core.response import success
from app.models import ChatLog, ChatSession, User
from app.services.chat.pipeline import respond
from app.services.chat.runtime import _message_details
from app.services.chat.schemas import MessageIn, SessionIn, SessionUpdate, validate_retrieval

router = APIRouter(prefix="/chat", tags=["对话机器人"])


def _owned_session(db: Session, sid: int, user: User) -> ChatSession:
    sess = db.get(ChatSession, sid)
    if not sess or sess.user_id != user.id:
        raise BizError(msg="会话不存在", code=404)
    return sess


_QUICK_QUESTIONS = [
    "降龙十八掌是谁创的？",
    "杨过的师父是谁？",
    "武当七侠分别是谁？",
    "倚天剑和屠龙刀里藏着什么秘密？",
    "华山论剑一共举行过几次？",
    "独孤九剑的破剑式怎么用？",
    "知识库中有多少份文档？",
]


def _session_info(sess: ChatSession) -> dict:
    return {
        "id": sess.id,
        "title": sess.title,
        "kb_ids": sess.kb_ids,
        "top_k": sess.top_k,
        "score_threshold": sess.score_threshold,
        "created_at": sess.created_at.isoformat() if sess.created_at else None,
    }


@router.get("/quick-questions")
def quick_questions(_: User = Depends(get_current_user)):
    return success(_QUICK_QUESTIONS)


@router.post("/sessions")
def create_session(
    body: SessionIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    validate_retrieval(body.top_k, body.score_threshold)
    sess = ChatSession(
        user_id=user.id,
        title=body.title or "新对话",
        kb_ids=body.kb_ids or [],
        top_k=body.top_k,
        score_threshold=body.score_threshold,
    )
    db.add(sess)
    db.commit()
    db.refresh(sess)
    return success(_session_info(sess))


@router.put("/sessions/{sid}/settings")
def update_session_settings(
    sid: int,
    body: SessionUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """会话级检索设置：修改后对后续消息生效，并覆盖全局默认。"""
    sess = _owned_session(db, sid, user)
    updates = body.model_dump(exclude_unset=True)
    if "top_k" in updates:
        validate_retrieval(updates["top_k"], None)
        sess.top_k = updates["top_k"]
    if "score_threshold" in updates:
        validate_retrieval(None, updates["score_threshold"])
        sess.score_threshold = updates["score_threshold"]
    db.commit()
    db.refresh(sess)
    return success(_session_info(sess))


@router.get("/sessions")
def list_sessions(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    sess_list = (
        db.query(ChatSession)
        .filter(ChatSession.user_id == user.id)
        .order_by(ChatSession.created_at.desc())
        .all()
    )
    return success([_session_info(s) for s in sess_list])


@router.delete("/sessions/{sid}")
def delete_session(sid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    sess = _owned_session(db, sid, user)
    db.query(ChatLog).filter(ChatLog.session_id == sid).delete()
    db.delete(sess)
    db.commit()
    return success(msg="已删除")


@router.get("/sessions/{sid}/messages")
def get_messages(sid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _owned_session(db, sid, user)
    logs = db.query(ChatLog).filter(ChatLog.session_id == sid).order_by(ChatLog.id.asc()).all()
    return success(
        [
            {
                "id": l.id,
                "question": l.question,
                "answer": l.answer,
                "sources": l.sources,
                "response_ms": l.response_ms,
                **_message_details(l),
                "created_at": l.created_at.isoformat() if l.created_at else None,
            }
            for l in logs
        ]
    )


@router.delete("/sessions/{sid}/messages")
def clear_messages(sid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """清空会话上下文（保留会话）。"""
    _owned_session(db, sid, user)
    db.query(ChatLog).filter(ChatLog.session_id == sid).delete()
    db.commit()
    return success(msg="已清空上下文")


@router.post("/sessions/{sid}/rollback/{turn}")
def rollback_to_turn(
    sid: int, turn: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    """回滚到指定轮次：删除 turn 之后的所有日志（turn 从 1 开始）。"""
    _owned_session(db, sid, user)
    if turn < 0:
        raise BizError(msg="回滚轮次不能小于 0", code=400)

    # 按当前会话内的消息顺序保留前 turn 轮，不能用全局 ChatLog.id 和 turn 比较。
    # 只在数据库内定位首条待删记录，避免把整段问答、引用和日志载入内存。
    boundary = (
        select(ChatLog.id)
        .where(ChatLog.session_id == sid)
        .order_by(ChatLog.id)
        .offset(turn)
        .limit(1)
        .scalar_subquery()
    )
    db.execute(
        delete(ChatLog)
        .where(ChatLog.session_id == sid, ChatLog.id >= boundary)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    return success(msg=f"已回滚到第 {turn} 轮")


@router.post("/sessions/{sid}/messages")
def send_message(
    sid: int,
    body: MessageIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """发送消息，返回答案 + 来源。核心 RAG 流程。"""
    sess = _owned_session(db, sid, user)

    return success(respond(db, user, sess, body))


def __getattr__(name: str):
    """兼容早期调试脚本导入的私有函数。"""
    if name.startswith("_") and not name.startswith("__"):
        from app.services.chat import extractors, query, runtime, text

        for module in (extractors, query, runtime, text):
            if name in vars(module):
                return vars(module)[name]
    raise AttributeError(name)
