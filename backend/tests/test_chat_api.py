"""对话主链路与日志权限的 API 级回归测试（使用隔离的临时数据库）。"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

FAKE_RESULTS = [
    {
        "text": "## 杨过\n杨过是《神雕侠侣》的男主角，杨康与穆念慈之子，后来拜小龙女为师。",
        "score": 0.91,
        "doc_name": "人物录.md",
        "entity": "杨过",
        "heading": "杨过",
        "doc_type": "person",
        "match_type": "vector",
        "kb_name": "测试知识库",
        "doc_id": 1,
        "chunk_index": 0,
    },
    {
        "text": "## 小龙女\n小龙女是古墓派传人，杨过的师父与妻子，容貌清冷绝美。",
        "score": 0.62,
        "doc_name": "人物录.md",
        "entity": "小龙女",
        "heading": "小龙女",
        "doc_type": "person",
        "match_type": "vector",
        "kb_name": "测试知识库",
        "doc_id": 1,
        "chunk_index": 1,
    },
]


@pytest.fixture(scope="module")
def client():
    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


def _db():
    from app.core.database import SessionLocal

    return SessionLocal()


def _auth_headers(db, user) -> dict[str, str]:
    from app.core.security import create_token

    token = create_token({"user_id": user.id, "username": user.username, "role_id": user.role_id})
    return {"Authorization": f"Bearer {token}"}


def _admin(db):
    from app.models import User

    return db.query(User).filter(User.username == "admin").one()


def _new_kb(db, prefix: str = "测试库"):
    from app.models import KnowledgeBase

    kb = KnowledgeBase(
        name=f"{prefix}-{uuid.uuid4().hex[:8]}",
        description="pytest",
        dept="测试部",
        owner="admin",
        embedding_model="Qwen/Qwen3-Embedding-0.6B",
    )
    db.add(kb)
    db.commit()
    db.refresh(kb)
    return kb


def test_chat_message_roundtrip_and_rollback(client, monkeypatch):
    from app.rag import retriever

    calls = []

    def fake_retrieve(**kwargs):
        calls.append(kwargs)
        items = [dict(item) for item in FAKE_RESULTS]
        if kwargs.get("kb_names"):
            for item in items:
                item["kb_name"] = kwargs["kb_names"][0]
        return items

    monkeypatch.setattr(retriever, "retrieve", fake_retrieve)

    db = _db()
    try:
        kb = _new_kb(db)
        headers = _auth_headers(db, _admin(db))

        resp = client.post(
            "/api/v1/chat/sessions",
            json={"title": "pytest 会话", "kb_ids": [kb.id]},
            headers=headers,
        )
        assert resp.status_code == 200
        session_id = resp.json()["data"]["id"]

        question = "测试人物林小鱼的师父是谁？"
        resp = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            json={"question": question},
            headers=headers,
        )
        assert resp.status_code == 200
        payload = resp.json()
        assert payload["code"] == 0
        data = payload["data"]
        assert data["answer"]
        # 候选是杨过和小龙女，不能冒充林小鱼的答案依据。检索记录仍可按库查询。
        assert not data["sources"]
        assert "没有找到" in data["answer"]
        assert calls, "该问题应走到检索分支"

        # 日志必须真正可按知识库/关键词筛选（此前 sources 没写 kb_id，kb_id 过滤永远为空）
        resp = client.get(
            "/api/v1/logs",
            params={"kb_id": kb.id, "keyword": "林小鱼", "size": 50},
            headers=headers,
        )
        assert resp.status_code == 200
        filtered_ids = {item["id"] for item in resp.json()["data"]["items"]}
        assert data["id"] in filtered_ids

        resp = client.get(f"/api/v1/chat/sessions/{session_id}/messages", headers=headers)
        assert resp.status_code == 200
        logs = resp.json()["data"]
        assert len(logs) == 1
        assert logs[0]["question"] == question

        # 回滚后消息应清空，但会话仍然存在（路由迁移未改变其语义）
        resp = client.post(f"/api/v1/chat/sessions/{session_id}/rollback/0", headers=headers)
        assert resp.status_code == 200 and resp.json()["code"] == 0
        resp = client.get(f"/api/v1/chat/sessions/{session_id}/messages", headers=headers)
        assert resp.json()["data"] == []
    finally:
        db.close()


def test_invalid_uploaded_date_returns_400_not_500(client):
    db = _db()
    try:
        kb = _new_kb(db)
        headers = _auth_headers(db, _admin(db))
        resp = client.get(
            f"/api/v1/documents/kb/{kb.id}",
            params={"uploaded_start": "not-a-date"},
            headers=headers,
        )
        assert resp.status_code == 400
        body = resp.json()
        assert body["code"] == 400
        assert "格式不正确" in body["msg"]
    finally:
        db.close()


def test_department_admin_only_reads_logs_of_own_department(client):
    from app.models import ChatLog, ChatSession, Role, User

    db = _db()
    try:
        dept = f"技术部-{uuid.uuid4().hex[:8]}"
        role = db.query(Role).filter(Role.name == "知识库管理员").one()
        dept_user = User(
            username=f"dept_{uuid.uuid4().hex[:8]}",
            password_hash="x",
            dept=dept,
            role_id=role.id,
            status=1,
        )
        other = User(
            username=f"other_{uuid.uuid4().hex[:8]}",
            password_hash="x",
            dept="其他部门",
            role_id=3,
            status=1,
        )
        db.add_all([dept_user, other])
        db.flush()
        own_session = ChatSession(user_id=dept_user.id, title="own", kb_ids=[])
        other_session = ChatSession(user_id=other.id, title="other", kb_ids=[])
        db.add_all([own_session, other_session])
        db.flush()
        own_log = ChatLog(
            session_id=own_session.id, user_id=dept_user.id,
            question="部门内的问题", answer="部门内的答案", sources=[], retrieval_params={}, response_ms=1,
        )
        other_log = ChatLog(
            session_id=other_session.id, user_id=other.id,
            question="其他部门的问题", answer="其他部门的答案", sources=[], retrieval_params={}, response_ms=1,
        )
        db.add_all([own_log, other_log])
        db.commit()

        headers = _auth_headers(db, dept_user)
        resp = client.get("/api/v1/logs", params={"size": 100}, headers=headers)
        assert resp.status_code == 200
        items = resp.json()["data"]["items"]
        ids = {item["id"] for item in items}
        assert own_log.id in ids
        assert other_log.id not in ids

        # 详情接口原先只拦 role_id == 3，部门管理员能越权看到任何人的日志。
        assert client.get(f"/api/v1/logs/{own_log.id}", headers=headers).status_code == 200
        assert client.get(f"/api/v1/logs/{other_log.id}", headers=headers).status_code == 403

        export = client.get("/api/v1/logs/export", headers=headers)
        assert export.status_code == 200
        assert "部门内的问题" in export.text
        assert "其他部门的问题" not in export.text
    finally:
        db.close()
