"""需求文档补齐功能的回归测试：权限范围、会话参数、模型管理、热加载、版本管理。"""
from __future__ import annotations

import json
import uuid
from pathlib import Path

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


def _new_kb(db, prefix: str = "阶段2测试库"):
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


def test_knowledge_admin_is_scoped_to_granted_kbs(client):
    from app.core.deps import accessible_kb_ids
    from app.models import Role, User

    db = _db()
    try:
        role = db.query(Role).filter(Role.name == "知识库管理员").one()
        user = User(
            username=f"scoped_{uuid.uuid4().hex[:8]}",
            password_hash="x",
            dept=f"范围测试部-{uuid.uuid4().hex[:6]}",
            role_id=role.id,
            status=1,
        )
        db.add(user)
        db.commit()
        kb1 = _new_kb(db)
        kb2 = _new_kb(db)
        admin_headers = _auth_headers(db, _admin(db))
        user_headers = _auth_headers(db, user)

        # 知识库管理员不再默认拥有全部知识库，只看到授权给它的知识库。
        assert accessible_kb_ids(user, db) == []
        assert client.get("/api/v1/kb", headers=user_headers).json()["data"] == []

        grant = client.put(
            f"/api/v1/kb/{kb1.id}/access",
            json={"user_id": user.id, "can_read": True, "can_write": False},
            headers=admin_headers,
        )
        assert grant.status_code == 200
        listed = {item["id"] for item in client.get("/api/v1/kb", headers=user_headers).json()["data"]}
        assert kb1.id in listed and kb2.id not in listed
        assert client.get(f"/api/v1/kb/{kb2.id}", headers=user_headers).status_code == 403

        # 只读授权不能修改；授权写权限后可以修改。
        readonly = client.put(f"/api/v1/kb/{kb1.id}", json={"description": "no"}, headers=user_headers)
        assert readonly.status_code == 403
        client.put(
            f"/api/v1/kb/{kb1.id}/access",
            json={"user_id": user.id, "can_read": True, "can_write": True},
            headers=admin_headers,
        )
        assert client.put(f"/api/v1/kb/{kb1.id}", json={"description": "ok"}, headers=user_headers).status_code == 200

        # 自己创建的知识库自动获得读写授权。
        created = client.post(
            "/api/v1/kb",
            json={"name": f"自建库-{uuid.uuid4().hex[:8]}", "description": "x"},
            headers=user_headers,
        )
        assert created.status_code == 200
        created_id = created.json()["data"]["id"]
        assert client.get(f"/api/v1/kb/{created_id}", headers=user_headers).status_code == 200
        # 授权弹窗可获取精简用户列表（原 /users 需要超管权限会 403）
        assert client.get("/api/v1/users/options", headers=user_headers).status_code == 200
    finally:
        db.close()


def test_session_level_retrieval_settings_override_global(client, monkeypatch):
    from app.rag import retriever

    seen = []

    def fake_retrieve(**kwargs):
        seen.append(kwargs)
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
            json={"title": "session-settings", "kb_ids": [kb.id], "top_k": 3, "score_threshold": 0.55},
            headers=headers,
        )
        assert resp.status_code == 200
        session_id = resp.json()["data"]["id"]
        assert resp.json()["data"]["top_k"] == 3

        resp = client.put(
            f"/api/v1/chat/sessions/{session_id}/settings",
            json={"top_k": 7, "score_threshold": 0.42},
            headers=headers,
        )
        assert resp.status_code == 200 and resp.json()["data"]["top_k"] == 7

        question = "测试人物林小鱼的师父是谁？"
        resp = client.post(f"/api/v1/chat/sessions/{session_id}/messages", json={"question": question}, headers=headers)
        assert resp.status_code == 200
        assert seen and seen[-1]["top_k"] == 7 and abs(seen[-1]["score_threshold"] - 0.42) < 1e-9

        # 单条消息显式传参时可以临时覆盖会话默认。
        resp = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            json={"question": question, "top_k": 2, "score_threshold": 0.9},
            headers=headers,
        )
        assert resp.status_code == 200
        assert seen[-1]["top_k"] == 2 and abs(seen[-1]["score_threshold"] - 0.9) < 1e-9

        # 非法设置被 400 拒绝
        bad = client.put(f"/api/v1/chat/sessions/{session_id}/settings", json={"top_k": 0}, headers=headers)
        assert bad.status_code == 400
    finally:
        db.close()


def test_embedding_model_management_scan_and_default(client):
    from app.core.config import get_settings, resolve_storage_path
    from app.models import EmbeddingModel

    db = _db()
    try:
        headers = _auth_headers(db, _admin(db))
        name = f"pytest-model-{uuid.uuid4().hex[:6]}"
        resp = client.post(
            "/api/v1/system/models",
            json={"name": name, "path": "/tmp/fake-model", "dim": 128, "description": "pytest"},
            headers=headers,
        )
        assert resp.status_code == 200
        model_id = resp.json()["data"]["id"]

        resp = client.put(
            f"/api/v1/system/models/{model_id}",
            json={"dim": 256, "description": "updated"},
            headers=headers,
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["dim"] == 256 and resp.json()["data"]["description"] == "updated"

        # 本地目录扫描：识别 HF 缓存布局与 config.json 维度
        cache_dir = Path(resolve_storage_path(str(get_settings().get("embedding.cache_dir", "./storage/models"))))
        snapshot = cache_dir / "models--pytest--demo-model" / "snapshots" / "abc"
        snapshot.mkdir(parents=True, exist_ok=True)
        (snapshot / "config.json").write_text(json.dumps({"hidden_size": 321}), encoding="utf-8")
        resp = client.post("/api/v1/system/models/scan", headers=headers)
        assert resp.status_code == 200
        scanned_names = {item["name"] for item in resp.json()["data"]["items"]}
        assert "pytest/demo-model" in scanned_names
        scanned = db.query(EmbeddingModel).filter(EmbeddingModel.name == "pytest/demo-model").one()
        assert scanned.dim == 321

        # 设为默认会同步配置；随后恢复原默认模型
        old_default = db.query(EmbeddingModel).filter(EmbeddingModel.is_default.is_(True)).one()
        try:
            resp = client.put(f"/api/v1/system/models/{scanned.id}/default", headers=headers)
            assert resp.status_code == 200
            assert get_settings().get("embedding.default_model") == "pytest/demo-model"
        finally:
            client.put(f"/api/v1/system/models/{old_default.id}/default", headers=headers)

        # 清理临时模型记录
        assert client.delete(f"/api/v1/system/models/{model_id}", headers=headers).status_code == 200
        assert client.delete(f"/api/v1/system/models/{scanned.id}", headers=headers).status_code == 200
    finally:
        db.close()


def test_system_params_hot_reload_applies_to_chunking(client):
    from app.rag import splitter

    db = _db()
    try:
        headers = _auth_headers(db, _admin(db))
        params = client.get("/api/v1/system/params", headers=headers).json()["data"]
        original = json.loads(json.dumps(params))
        try:
            params["document"]["default_chunk_size"] = 333
            params["document"]["default_chunk_overlap"] = 20
            params["retrieval"]["timeout_seconds"] = 25
            params["security"]["question_rewrites"] = {"怎么样": "的特点是什么"}
            resp = client.put("/api/v1/system/params", json=params, headers=headers)
            assert resp.status_code == 200
            updated = resp.json()["data"]
            assert updated["document"]["default_chunk_size"] == 333
            assert updated["retrieval"]["timeout_seconds"] == 25
            assert updated["security"]["question_rewrites"] == {"怎么样": "的特点是什么"}

            chunks = splitter.split_text("测" * 1200)
            assert chunks and max(len(chunk) for chunk in chunks) <= 333

            overwritten = client.put("/api/v1/system/params", json=original, headers=headers)
            assert overwritten.status_code == 200
            assert overwritten.json()["data"]["document"]["default_chunk_size"] == original["document"]["default_chunk_size"]
        finally:
            client.put("/api/v1/system/params", json=original, headers=headers)
    finally:
        db.close()


def test_document_upload_edit_version_rollback(client, monkeypatch):
    from app.api import documents

    builds: list[tuple] = []

    def fake_build_vectors(kb_name, model_name, doc_id, doc_name, fmt, chunks):
        builds.append((doc_id, len(chunks)))

    monkeypatch.setattr(documents, "_build_vectors", fake_build_vectors)
    db = _db()
    try:
        kb = _new_kb(db)
        headers = _auth_headers(db, _admin(db))
        resp = client.post(
            f"/api/v1/documents/kb/{kb.id}/upload",
            files=[("files", ("notes.txt", "第一段内容。".encode("utf-8"), "text/plain"))],
            data={"chunk_size": "30", "chunk_overlap": "0"},
            headers=headers,
        )
        assert resp.status_code == 200
        upload = resp.json()["data"]
        assert upload["items"][0]["ok"] and upload["task_id"]
        doc_id = upload["items"][0]["doc_id"]
        assert builds and builds[-1][0] == doc_id

        # 首次上传即记录版本 v1
        versions = client.get(f"/api/v1/documents/{doc_id}/versions", headers=headers).json()["data"]
        assert [v["version"] for v in versions] == [1]

        # 编辑会保存旧内容为 v2，并以异步任务重建向量
        resp = client.put(
            f"/api/v1/documents/{doc_id}",
            json={"content": "新内容第一段。新内容第二段。"},
            headers=headers,
        )
        assert resp.status_code == 200
        edited = resp.json()["data"]
        assert edited["task_id"] and edited["status"] == "indexing"
        task = client.get(f"/api/v1/documents/tasks/{edited['task_id']}", headers=headers).json()["data"]
        assert task["status"] == "done"
        assert client.get(f"/api/v1/documents/{doc_id}", headers=headers).json()["data"]["raw"].startswith("新内容")
        versions = client.get(f"/api/v1/documents/{doc_id}/versions", headers=headers).json()["data"]
        assert sorted(v["version"] for v in versions) == [1, 2]

        # 回滚到 v1；回滚前会把当前内容另存为 v3
        v1 = next(v for v in versions if v["version"] == 1)
        resp = client.post(f"/api/v1/documents/{doc_id}/versions/{v1['id']}/rollback", headers=headers)
        assert resp.status_code == 200 and resp.json()["data"]["task_id"]
        assert client.get(f"/api/v1/documents/{doc_id}", headers=headers).json()["data"]["raw"].strip() == "第一段内容。"
        versions = client.get(f"/api/v1/documents/{doc_id}/versions", headers=headers).json()["data"]
        assert sorted(v["version"] for v in versions) == [1, 2, 3]
    finally:
        db.close()
