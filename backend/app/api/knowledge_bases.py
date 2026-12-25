"""知识库管理接口。"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.date_utils import parse_iso_datetime
from app.core.deps import accessible_kb_ids, ensure_kb_read, ensure_kb_write, get_current_user, require_admin
from app.core.exceptions import BizError
from app.core.response import success
from app.models import Document, DocumentVersion, EmbeddingModel, KnowledgeBase, KnowledgeBaseAccess, User
from app.rag import chroma_client

router = APIRouter(prefix="/kb", tags=["知识库管理"])
logger = logging.getLogger(__name__)


def _default_embedding_model(db: Session) -> str:
    """优先取模型管理中设为默认的记录，再退回配置文件默认值。"""
    model = db.query(EmbeddingModel).filter(EmbeddingModel.is_default.is_(True)).first()
    if model and (model.path or model.name):
        return model.path or model.name
    return str(get_settings().get("embedding.default_model", "Qwen/Qwen3-Embedding-0.6B"))


def _grant_creator_access(db: Session, kb: KnowledgeBase, user: User) -> None:
    """创建者自动获得新知识库的读写授权（知识库管理员同样按授权范围访问）。"""
    row = db.query(KnowledgeBaseAccess).filter(
        KnowledgeBaseAccess.kb_id == kb.id,
        KnowledgeBaseAccess.user_id == user.id,
    ).first()
    if row:
        row.can_read = True
        row.can_write = True
    else:
        db.add(KnowledgeBaseAccess(kb_id=kb.id, user_id=user.id, can_read=True, can_write=True))


class KBIn(BaseModel):
    name: str
    description: str = ""
    dept: str = ""
    owner: str = ""
    embedding_model: str | None = None


class KBAccessIn(BaseModel):
    user_id: int
    can_read: bool = True
    can_write: bool = False


class KBUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    dept: str | None = None
    owner: str | None = None
    embedding_model: str | None = None


@router.post("")
def create_kb(body: KBIn, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    name = body.name.strip()
    if not name:
        raise BizError(msg="知识库名称不能为空", code=400)
    if db.query(KnowledgeBase).filter(KnowledgeBase.name == name).first():
        raise BizError(msg="知识库名已存在", code=400)
    kb = KnowledgeBase(
        name=name,
        description=body.description,
        dept=body.dept,
        owner=body.owner or user.username,
        embedding_model=body.embedding_model or _default_embedding_model(db),
    )
    db.add(kb)
    db.flush()
    _grant_creator_access(db, kb, user)
    db.commit()
    db.refresh(kb)
    # 预创建 chroma collection
    chroma_client.get_or_create_collection(kb.name)
    return success(_info(kb, db))


@router.get("")
def list_kbs(
    name: str | None = Query(default=None),
    dept: str | None = Query(default=None),
    created_start: str | None = Query(default=None),
    created_end: str | None = Query(default=None),
    db: Session = Depends(get_db),
    cur: User = Depends(get_current_user),
):
    q = db.query(KnowledgeBase).filter(KnowledgeBase.status == 1)
    allowed_ids = accessible_kb_ids(cur, db)
    if allowed_ids is not None:
        if not allowed_ids:
            return success([])
        q = q.filter(KnowledgeBase.id.in_(allowed_ids))
    if name:
        q = q.filter(KnowledgeBase.name.contains(name))
    if dept:
        q = q.filter(KnowledgeBase.dept == dept)
    start_dt = parse_iso_datetime(created_start, field="创建开始时间")
    if start_dt:
        q = q.filter(KnowledgeBase.created_at >= start_dt)
    end_dt = parse_iso_datetime(created_end, field="创建结束时间", end_of_day=True)
    if end_dt:
        q = q.filter(KnowledgeBase.created_at <= end_dt)
    kbs = q.order_by(KnowledgeBase.created_at.desc()).all()
    return success([_info(k, db) for k in kbs])


@router.get("/{kb_id}")
def get_kb(kb_id: int, db: Session = Depends(get_db), cur: User = Depends(get_current_user)):
    kb = db.get(KnowledgeBase, kb_id)
    if not kb or kb.status != 1:
        raise BizError(msg="知识库不存在", code=404)
    ensure_kb_read(cur, kb_id, db)
    return success(_info(kb, db))


@router.get("/{kb_id}/access")
def list_kb_access(kb_id: int, db: Session = Depends(get_db), cur: User = Depends(require_admin)):
    kb = db.get(KnowledgeBase, kb_id)
    if not kb or kb.status != 1:
        raise BizError(msg="知识库不存在", code=404)
    ensure_kb_write(cur, kb_id, db)
    rows = db.query(KnowledgeBaseAccess).filter(KnowledgeBaseAccess.kb_id == kb_id).all()
    return success([
        {
            "id": row.id,
            "user_id": row.user_id,
            "kb_id": row.kb_id,
            "can_read": row.can_read,
            "can_write": row.can_write,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ])


@router.put("/{kb_id}/access")
def set_kb_access(kb_id: int, body: KBAccessIn, db: Session = Depends(get_db), cur: User = Depends(require_admin)):
    kb = db.get(KnowledgeBase, kb_id)
    if not kb or kb.status != 1:
        raise BizError(msg="知识库不存在", code=404)
    ensure_kb_write(cur, kb_id, db)
    target = db.get(User, body.user_id) if body.user_id > 0 else None
    if not target:
        raise BizError(msg="用户不存在", code=404)
    row = db.query(KnowledgeBaseAccess).filter(
        KnowledgeBaseAccess.kb_id == kb_id,
        KnowledgeBaseAccess.user_id == body.user_id,
    ).first()
    if not body.can_read and not body.can_write:
        if row:
            db.delete(row)
            db.commit()
        return success(msg="已移除授权")
    if row:
        row.can_read = body.can_read or body.can_write
        row.can_write = body.can_write
    else:
        row = KnowledgeBaseAccess(
            kb_id=kb_id,
            user_id=body.user_id,
            can_read=body.can_read or body.can_write,
            can_write=body.can_write,
        )
        db.add(row)
    db.commit()
    db.refresh(row)
    return success({
        "id": row.id,
        "user_id": row.user_id,
        "kb_id": row.kb_id,
        "can_read": row.can_read,
        "can_write": row.can_write,
    })


@router.put("/{kb_id}")
def update_kb(kb_id: int, body: KBUpdate, db: Session = Depends(get_db), cur: User = Depends(require_admin)):
    kb = db.get(KnowledgeBase, kb_id)
    if not kb or kb.status != 1:
        raise BizError(msg="知识库不存在", code=404)
    ensure_kb_write(cur, kb_id, db)
    old_name = kb.name
    renamed = False
    if body.name is not None:
        new_name = body.name.strip()
        if not new_name:
            raise BizError(msg="知识库名称不能为空", code=400)
        if new_name != kb.name:
            if db.query(KnowledgeBase).filter(KnowledgeBase.name == new_name).first():
                raise BizError(msg="知识库名已存在", code=400)
            # 向量集合按名称哈希命名，改名时必须迁移集合数据才能保留已有向量。
            try:
                chroma_client.rename_collection(kb.name, new_name)
            except Exception as exc:  # noqa: BLE001
                logger.exception("rename chroma collection failed: %s -> %s", kb.name, new_name)
                raise BizError(msg=f"知识库重命名失败：{exc}", code=500) from exc
            kb.name = new_name
            renamed = True
    if body.description is not None:
        kb.description = body.description
    if body.dept is not None:
        kb.dept = body.dept
    if body.owner is not None:
        kb.owner = body.owner
    if body.embedding_model is not None:
        kb.embedding_model = body.embedding_model  # 切换不影响已有向量
    try:
        db.commit()
    except Exception:
        db.rollback()
        if renamed:
            try:
                chroma_client.rename_collection(new_name, old_name)
            except Exception:  # noqa: BLE001
                logger.exception("rollback chroma collection name failed")
        raise
    return success(_info(kb, db))


@router.delete("/{kb_id}")
def delete_kb(
    kb_id: int,
    physical: bool = False,
    db: Session = Depends(get_db),
    cur: User = Depends(require_admin),
):
    kb = db.get(KnowledgeBase, kb_id)
    if not kb or kb.status != 1:
        raise BizError(msg="知识库不存在", code=404)
    ensure_kb_write(cur, kb_id, db)
    # 校验是否有文档引用
    doc_count = db.query(Document).filter(Document.kb_id == kb_id).count()
    if doc_count > 0 and not physical:
        raise BizError(msg=f"知识库下仍有 {doc_count} 个文档，无法删除；请先清空或使用物理删除", code=400)
    if physical:
        # 物理删除：清空 chroma 向量库
        doc_ids = [row[0] for row in db.query(Document.id).filter(Document.kb_id == kb_id).all()]
        chroma_client.delete_collection(kb.name)
        if doc_ids:
            db.query(DocumentVersion).filter(DocumentVersion.doc_id.in_(doc_ids)).delete(synchronize_session=False)
        db.query(Document).filter(Document.kb_id == kb_id).delete(synchronize_session=False)
        db.query(KnowledgeBaseAccess).filter(KnowledgeBaseAccess.kb_id == kb_id).delete(synchronize_session=False)
        db.delete(kb)
    else:
        kb.status = 0  # 逻辑删除
    db.commit()
    return success(msg="已删除")


@router.post("/{kb_id}/clone")
def clone_kb(kb_id: int, body: KBIn, db: Session = Depends(get_db), cur: User = Depends(require_admin)):
    """克隆知识库（复制配置 + 文档元数据 + 向量库）。"""
    src = db.get(KnowledgeBase, kb_id)
    if not src or src.status != 1:
        raise BizError(msg="源知识库不存在", code=404)
    ensure_kb_read(cur, kb_id, db)
    name = body.name.strip()
    if not name:
        raise BizError(msg="知识库名称不能为空", code=400)
    if db.query(KnowledgeBase).filter(KnowledgeBase.name == name).first():
        raise BizError(msg="知识库名已存在", code=400)
    new = KnowledgeBase(
        name=name,
        description=body.description or src.description,
        dept=body.dept or src.dept,
        owner=body.owner or src.owner,
        embedding_model=body.embedding_model or src.embedding_model,
    )
    db.add(new)
    db.flush()
    _grant_creator_access(db, new, cur)
    db.commit()
    db.refresh(new)

    src_docs = db.query(Document).filter(Document.kb_id == src.id).all()
    doc_id_map: dict[int, int] = {}
    for doc in src_docs:
        cloned_doc = Document(
            kb_id=new.id,
            name=doc.name,
            size=doc.size,
            format=doc.format,
            file_path=doc.file_path,
            chunk_count=doc.chunk_count,
            chunk_size=doc.chunk_size,
            chunk_overlap=doc.chunk_overlap,
            status=doc.status,
            uploaded_at=doc.uploaded_at,
        )
        db.add(cloned_doc)
        db.flush()
        doc_id_map[doc.id] = cloned_doc.id
        for version in db.query(DocumentVersion).filter(DocumentVersion.doc_id == doc.id).all():
            db.add(DocumentVersion(
                doc_id=cloned_doc.id,
                version=version.version,
                content=version.content,
                file_path=version.file_path,
                created_at=version.created_at,
            ))
    db.commit()

    # 复制 chroma collection，并把 metadata 中的 doc_id 改成新文档 id。
    try:
        src_col = chroma_client.get_or_create_collection(src.name)
        if src_col.count() > 0:
            data = src_col.get(include=["documents", "metadatas", "embeddings"])
            ids: list[str] = []
            metadatas: list[dict] = []
            for idx, meta in enumerate(data["metadatas"]):
                old_doc_id = int(meta.get("doc_id", 0) or 0)
                new_doc_id = doc_id_map.get(old_doc_id)
                if not new_doc_id:
                    continue
                new_meta = dict(meta)
                new_meta["doc_id"] = new_doc_id
                chunk_index = new_meta.get("chunk_index", idx)
                ids.append(f"{new_doc_id}_{chunk_index}")
                metadatas.append(new_meta)

            documents = [doc for doc, meta in zip(data["documents"], data["metadatas"]) if doc_id_map.get(int(meta.get("doc_id", 0) or 0))]
            embeddings = [
                emb.tolist() if hasattr(emb, "tolist") else emb
                for emb, meta in zip(data["embeddings"], data["metadatas"])
                if doc_id_map.get(int(meta.get("doc_id", 0) or 0))
            ]

            if not ids:
                return success(_info(new, db))
            chroma_client.upsert_vectors(
                new.name,
                ids=ids,
                embeddings=embeddings,
                documents=documents,
                metadatas=metadatas,
            )
        else:
            chroma_client.get_or_create_collection(new.name)
    except Exception as exc:  # noqa: BLE001
        logger.exception("clone chroma collection failed: %s -> %s", src.name, new.name)
        raise BizError(msg=f"克隆向量库失败：{exc}", code=500) from exc
    return success(_info(new, db))


def _info(kb: KnowledgeBase, db: Session) -> dict:
    doc_count = db.query(Document).filter(Document.kb_id == kb.id).count()
    vec_count = 0
    try:
        vec_count = chroma_client.get_or_create_collection(kb.name).count()
    except Exception:
        pass
    return {
        "id": kb.id,
        "name": kb.name,
        "description": kb.description,
        "dept": kb.dept,
        "owner": kb.owner,
        "embedding_model": kb.embedding_model,
        "doc_count": doc_count,
        "vec_count": vec_count,
        "status": kb.status,
        "created_at": kb.created_at.isoformat() if kb.created_at else None,
    }
