"""文档管理接口：上传 / 解析 / 拆分 / 预览 / 删除 / 向量生成。"""
from __future__ import annotations

import os
from difflib import SequenceMatcher
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.config import get_settings, resolve_storage_path
from app.core.database import SessionLocal, get_db
from app.core.date_utils import parse_iso_datetime
from app.core.deps import ensure_kb_read, ensure_kb_write, get_current_user
from app.core.exceptions import BizError
from app.core.response import success
from app.models import Document, DocumentVersion, KnowledgeBase, User
from app.rag import chroma_client, embedding, parser, splitter

router = APIRouter(prefix="/documents", tags=["文档管理"])

_VECTOR_TASKS: dict[str, dict] = {}


def _upload_dir() -> str:
    path = resolve_storage_path(str(get_settings().get("storage.upload_dir", "./storage/uploads")))
    os.makedirs(path, exist_ok=True)
    return path


def _stored_file(value: str) -> str:
    # 兼容旧库保存的 Windows 绝对路径，始终优先读取当前上传目录中的副本。
    filename = Path(value.replace('\\','/')).name
    local = Path(_upload_dir()) / filename
    if local.is_file(): return str(local)
    return str(local)


def _split_document(doc, text):
    split=splitter.split_markdown if doc.format=='md' else splitter.split_text
    return split(text,doc.chunk_size,doc.chunk_overlap)


def _version_dir() -> str:
    path = resolve_storage_path(str(get_settings().get("storage.version_dir", "./storage/versions")))
    os.makedirs(path, exist_ok=True)
    return path


def _allowed_formats() -> set[str]:
    raw = get_settings().get("document.allowed_formats", ["txt", "docx", "pdf", "md"]) or []
    return {str(item).lower().lstrip(".") for item in raw}


def _max_size_bytes() -> int:
    return int(get_settings().get("document.max_file_size_mb", 50)) * 1024 * 1024


def _chunk_params(chunk_size: int | None, chunk_overlap: int | None) -> tuple[int, int]:
    """解析本次上传/拆分参数，并返回夹紧后的有效值。"""
    settings = get_settings()
    cs = int(settings.get("document.default_chunk_size", 500)) if chunk_size is None else int(chunk_size)
    co = int(settings.get("document.default_chunk_overlap", 50)) if chunk_overlap is None else int(chunk_overlap)
    if cs <= 0:
        raise BizError(msg="chunk_size 必须大于 0", code=400)
    if co < 0:
        raise BizError(msg="chunk_overlap 不能为负数", code=400)
    if co >= cs:
        co = max(0, cs - 1)
    return cs, co


def _new_stored_path(suffix: str) -> str:
    """生成仅由随机名 + 已知后缀组成的存储路径，避免用户文件名参与路径拼接。"""
    return os.path.join(_upload_dir(), f"{uuid4().hex}{suffix}")


def _remove_file_quietly(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


class SplitPreviewIn(BaseModel):
    text: str
    chunk_size: int | None = None
    chunk_overlap: int | None = None


class DocEditIn(BaseModel):
    content: str


@router.post("/split-preview")
def split_preview(body: SplitPreviewIn, _: User = Depends(get_current_user)):
    """预览文本拆分结果。"""
    chunks = splitter.split_text(body.text, body.chunk_size, body.chunk_overlap)
    return success({"chunks": chunks, "count": len(chunks)})


@router.post("/kb/{kb_id}/upload")
async def upload_documents(
    kb_id: int,
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    chunk_size: int | None = Form(default=None),
    chunk_overlap: int | None = Form(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """批量上传文档，自动解析、拆分、生成向量。"""
    kb = db.get(KnowledgeBase, kb_id)
    if not kb or kb.status != 1:
        raise BizError(msg="知识库不存在", code=404)
    ensure_kb_write(user, kb_id, db)
    cs, co = _chunk_params(chunk_size, chunk_overlap)
    allowed_formats = _allowed_formats()
    max_size_bytes = _max_size_bytes()

    results = []
    for f in files:
        ext = Path(f.filename or "").suffix.lower().lstrip(".")
        if ext not in allowed_formats:
            results.append({"name": f.filename, "ok": False, "msg": f"不支持的格式: {ext}"})
            continue
        # 读取内容并校验大小
        content_bytes = await f.read()
        if len(content_bytes) > max_size_bytes:
            results.append({"name": f.filename, "ok": False, "msg": "文件过大"})
            continue
        # 保存原始文件
        save_path = _new_stored_path(f".{ext}")
        with open(save_path, "wb") as out:
            out.write(content_bytes)
        # 解析
        try:
            text = parser.parse_file(save_path)
        except Exception as e:
            _remove_file_quietly(save_path)
            results.append({"name": f.filename, "ok": False, "msg": f"解析失败: {e}"})
            continue
        # 拆分（md 文件按标题切分，条目更干净；其余按字符递归切分）
        if ext == "md":
            chunks = splitter.split_markdown(text, cs, co)
        else:
            chunks = splitter.split_text(text, cs, co)
        # 入库
        doc = Document(
            kb_id=kb_id,
            name=f.filename,
            size=len(content_bytes),
            format=ext,
            file_path=Path(save_path).name,
            chunk_count=len(chunks),
            chunk_size=cs,
            chunk_overlap=co,
            status="indexing",
        )
        db.add(doc)
        db.flush()
        # 首次上传也记录为版本 1，后续编辑/回滚 history 才完整。
        db.add(DocumentVersion(
            doc_id=doc.id,
            version=1,
            content=text,
            file_path=Path(save_path).name,
        ))
        db.commit()
        db.refresh(doc)
        results.append({"name": f.filename, "ok": True, "doc_id": doc.id, "chunk_count": len(chunks), "chunks": chunks, "format": ext})
    task_items = [item for item in results if item.get("ok")]
    task_id = _create_vector_task("upload", task_items) if task_items else ""
    if task_items:
        background_tasks.add_task(_run_vector_task, task_id, kb.name, kb.embedding_model, task_items)
    public_results = [{k: v for k, v in item.items() if k != "chunks"} for item in results]
    return success({"task_id": task_id, "items": public_results})


@router.get("/tasks/{task_id}")
def vector_task_status(task_id: str, _: User = Depends(get_current_user)):
    task = _VECTOR_TASKS.get(task_id)
    if not task:
        raise BizError(msg="任务不存在", code=404)
    return success(task)


@router.get("/kb/{kb_id}")
def list_documents(
    kb_id: int,
    name: str | None = None,
    uploaded_start: str | None = None,
    uploaded_end: str | None = None,
    db: Session = Depends(get_db),
    cur: User = Depends(get_current_user),
):
    ensure_kb_read(cur, kb_id, db)
    q = db.query(Document).filter(Document.kb_id == kb_id)
    if name:
        q = q.filter(Document.name.contains(name))
    start_dt = parse_iso_datetime(uploaded_start, field="上传开始时间")
    if start_dt:
        q = q.filter(Document.uploaded_at >= start_dt)
    end_dt = parse_iso_datetime(uploaded_end, field="上传结束时间", end_of_day=True)
    if end_dt:
        q = q.filter(Document.uploaded_at <= end_dt)
    docs = q.order_by(Document.uploaded_at.desc()).all()
    return success([_info(d) for d in docs])


@router.get("/{doc_id}")
def get_document(doc_id: int, db: Session = Depends(get_db), cur: User = Depends(get_current_user)):
    doc = db.get(Document, doc_id)
    if not doc:
        raise BizError(msg="文档不存在", code=404)
    ensure_kb_read(cur, doc.kb_id, db)
    # 读取原文
    raw = ""
    if doc.file_path and os.path.isfile(_stored_file(doc.file_path)):
        try:
            raw = parser.parse_file(_stored_file(doc.file_path))
        except Exception:
            raw = ""
    # 读取文本块
    chunks = _get_chunks(doc)
    return success({**_info(doc), "raw": raw, "chunks": chunks})


@router.put("/{doc_id}")
def edit_document(
    doc_id: int,
    body: DocEditIn,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    cur: User = Depends(get_current_user),
):
    """手动修改文档文本，修改后自动重新生成向量。"""
    doc = db.get(Document, doc_id)
    if not doc:
        raise BizError(msg="文档不存在", code=404)
    ensure_kb_write(cur, doc.kb_id, db)
    kb = db.get(KnowledgeBase, doc.kb_id)
    # 保存历史版本
    last_version = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.doc_id == doc_id)
        .order_by(DocumentVersion.version.desc())
        .first()
    )
    ver_num = (last_version.version if last_version else 0) + 1
    old_raw = ""
    if doc.file_path and os.path.isfile(_stored_file(doc.file_path)):
        try:
            old_raw = parser.parse_file(_stored_file(doc.file_path))
        except Exception:
            pass
    ver = DocumentVersion(doc_id=doc_id, version=ver_num, content=old_raw, file_path=doc.file_path)
    db.add(ver)
    # 覆盖保存新内容（txt 形式）
    new_path = _new_stored_path(".txt")
    with open(new_path, "w", encoding="utf-8") as f:
        f.write(body.content)
    doc.file_path = Path(new_path).name
    doc.size = Path(new_path).stat().st_size
    # 重新拆分 + 向量
    chunks = _split_document(doc,body.content)
    doc.chunk_count = len(chunks)
    doc.status = "indexing"
    db.commit()
    db.refresh(doc)
    task_items = [{
        "name": doc.name, "ok": True, "doc_id": doc.id, "chunk_count": len(chunks),
        "chunks": chunks, "format": doc.format,
    }]
    task_id = _create_vector_task("edit", task_items)
    background_tasks.add_task(_run_vector_task, task_id, kb.name, kb.embedding_model, task_items)
    return success({**_info(doc), "chunk_count": len(chunks), "task_id": task_id})


@router.delete("/{doc_id}")
def delete_document(doc_id: int, db: Session = Depends(get_db), cur: User = Depends(get_current_user)):
    doc = db.get(Document, doc_id)
    if not doc:
        raise BizError(msg="文档不存在", code=404)
    ensure_kb_write(cur, doc.kb_id, db)
    kb = db.get(KnowledgeBase, doc.kb_id)
    # 删除 chroma 中该文档的所有向量
    chroma_client.delete_vectors(kb.name, {"doc_id": doc.id})
    db.query(DocumentVersion).filter(DocumentVersion.doc_id == doc.id).delete(synchronize_session=False)
    db.delete(doc)
    db.commit()
    return success(msg="已删除")


@router.delete("/batch/{ids}")
def delete_documents_batch(ids: str, db: Session = Depends(get_db), cur: User = Depends(get_current_user)):
    """批量删除，ids 逗号分隔。"""
    doc_ids = list(dict.fromkeys(int(i) for i in ids.split(",") if i.strip().isdigit()))
    deleted = 0
    for did in doc_ids:
        doc = db.get(Document, did)
        if not doc:
            continue
        ensure_kb_write(cur, doc.kb_id, db)
        kb = db.get(KnowledgeBase, doc.kb_id)
        chroma_client.delete_vectors(kb.name, {"doc_id": doc.id})
        db.query(DocumentVersion).filter(DocumentVersion.doc_id == doc.id).delete(synchronize_session=False)
        db.delete(doc)
        deleted += 1
    db.commit()
    return success({"deleted": deleted}, msg=f"已删除 {deleted} 个文档")


@router.post("/{doc_id}/regenerate")
def regenerate_vectors(doc_id: int, background_tasks: BackgroundTasks, db: Session = Depends(get_db), cur: User = Depends(get_current_user)):
    """手动触发重新生成向量。"""
    doc = db.get(Document, doc_id)
    if not doc:
        raise BizError(msg="文档不存在", code=404)
    ensure_kb_write(cur, doc.kb_id, db)
    kb = db.get(KnowledgeBase, doc.kb_id)
    if not doc.file_path or not os.path.isfile(_stored_file(doc.file_path)):
        raise BizError(msg="原始文件不存在", code=400)
    text = parser.parse_file(_stored_file(doc.file_path))
    chunks = _split_document(doc,text)
    doc.chunk_count = len(chunks)
    doc.status = "indexing"
    db.commit()
    task_items = [{"name": doc.name, "ok": True, "doc_id": doc.id, "chunk_count": len(chunks), "chunks": chunks, "format": doc.format}]
    task_id = _create_vector_task("regenerate", task_items)
    background_tasks.add_task(_run_vector_task, task_id, kb.name, kb.embedding_model, task_items)
    return success({"chunk_count": len(chunks), "task_id": task_id})


@router.get("/{doc_id}/vectors")
def preview_vectors(doc_id: int, query: str | None = Query(default=None), db: Session = Depends(get_db), cur: User = Depends(get_current_user)):
    """预览文档向量调试信息：维度、块索引、向量头部、元数据。"""
    doc = db.get(Document, doc_id)
    if not doc:
        raise BizError(msg="文档不存在", code=404)
    ensure_kb_read(cur, doc.kb_id, db)
    kb = db.get(KnowledgeBase, doc.kb_id)
    try:
        col = chroma_client.get_or_create_collection(kb.name)
        data = col.get(where={"doc_id": doc.id}, include=["documents", "metadatas", "embeddings"])
    except Exception as e:
        raise BizError(msg=f"读取向量失败: {e}", code=500)
    ids = data.get("ids")
    docs = data.get("documents")
    metas = data.get("metadatas")
    embeddings = data.get("embeddings")
    ids = [] if ids is None else ids
    docs = [] if docs is None else docs
    metas = [] if metas is None else metas
    embeddings = [] if embeddings is None else embeddings
    query_emb = None
    if query:
        try:
            query_emb = embedding.embed_query(query, model_name=kb.embedding_model)
            if hasattr(query_emb, "tolist"):
                query_emb = query_emb.tolist()
        except Exception:
            query_emb = None
    items = []
    for idx, vector_id in enumerate(ids):
        emb = embeddings[idx] if idx < len(embeddings) else []
        if hasattr(emb, "tolist"):
            emb = emb.tolist()
        if emb is None:
            emb = []
        meta = metas[idx] if idx < len(metas) else {}
        text = docs[idx] if idx < len(docs) else ""
        similarity = _cosine_similarity(query_emb, emb) if query_emb is not None else None
        items.append({
            "id": vector_id,
            "chunk_index": meta.get("chunk_index", idx),
            "dimension": len(emb),
            "similarity": None if similarity is None else round(similarity, 4),
            "vector_head": [round(float(x), 6) for x in emb[:8]],
            "text_preview": (text or "")[:180],
            "metadata": meta,
        })
    items.sort(key=lambda item: item.get("chunk_index") or 0)
    return success({"doc_id": doc.id, "doc_name": doc.name, "count": len(items), "items": items})


@router.post("/{doc_id}/vectors/dedup")
def dedup_vectors(doc_id: int, db: Session = Depends(get_db), cur: User = Depends(get_current_user)):
    """按清洗后的文本块内容删除重复向量，保留排序靠前（通常得分更高）的块。"""
    doc = db.get(Document, doc_id)
    if not doc:
        raise BizError(msg="文档不存在", code=404)
    ensure_kb_write(cur, doc.kb_id, db)
    kb = db.get(KnowledgeBase, doc.kb_id)
    try:
        col = chroma_client.get_or_create_collection(kb.name)
        data = col.get(where={"doc_id": doc.id}, include=["documents", "metadatas"])
    except Exception as e:
        raise BizError(msg=f"读取向量失败: {e}", code=500)
    seen: set[str] = set()
    delete_ids: list[str] = []
    normalized_texts: list[tuple[str, str]] = []
    ids = data.get("ids") or []
    documents = data.get("documents") or []
    metadatas = data.get("metadatas") or []
    rows = list(zip(ids, documents, metadatas + [{}] * max(0, len(ids) - len(metadatas))))
    # 先按已有得分的降序、再按 chunk_index 升序，重复块保留排名更靠前的那个。
    rows.sort(key=lambda row: (-float((row[2] or {}).get("score") or 0), int((row[2] or {}).get("chunk_index") or 0)))
    for vector_id, text, _meta in rows:
        key = " ".join((text or "").split())
        if not key:
            continue
        duplicate = key in seen or any(SequenceMatcher(None, key, old_text).ratio() >= 0.96 for _, old_text in normalized_texts)
        if duplicate:
            delete_ids.append(vector_id)
        else:
            seen.add(key)
            normalized_texts.append((vector_id, key))
    if delete_ids:
        col.delete(ids=delete_ids)
        doc.chunk_count = max(0, doc.chunk_count - len(delete_ids))
        db.commit()
    return success({"doc_id": doc.id, "removed": len(delete_ids), "remaining": max(0, doc.chunk_count)})


@router.post("/{doc_id}/vectors/normalize")
def normalize_vectors(doc_id: int, db: Session = Depends(get_db), cur: User = Depends(get_current_user)):
    """归一化文档向量，保留原文本和 metadata。"""
    doc = db.get(Document, doc_id)
    if not doc:
        raise BizError(msg="文档不存在", code=404)
    ensure_kb_write(cur, doc.kb_id, db)
    kb = db.get(KnowledgeBase, doc.kb_id)
    try:
        col = chroma_client.get_or_create_collection(kb.name)
        data = col.get(where={"doc_id": doc.id}, include=["documents", "metadatas", "embeddings"])
    except Exception as e:
        raise BizError(msg=f"读取向量失败: {e}", code=500)
    ids = data.get("ids") or []
    docs = data.get("documents") or []
    metas = data.get("metadatas") or []
    embeddings = data.get("embeddings")
    embeddings = [] if embeddings is None else embeddings
    normalized = []
    for emb in embeddings:
        if hasattr(emb, "tolist"):
            emb = emb.tolist()
        normalized.append(_normalize_vector(emb or []))
    if ids:
        chroma_client.upsert_vectors(kb.name, ids, normalized, docs, metas)
    return success({"doc_id": doc.id, "normalized": len(ids)})


@router.get("/{doc_id}/versions")
def list_versions(doc_id: int, db: Session = Depends(get_db), cur: User = Depends(get_current_user)):
    doc = db.get(Document, doc_id)
    if not doc:
        raise BizError(msg="文档不存在", code=404)
    ensure_kb_read(cur, doc.kb_id, db)
    vers = db.query(DocumentVersion).filter(DocumentVersion.doc_id == doc_id).order_by(DocumentVersion.version.desc()).all()
    return success([
        {
            "id": v.id,
            "version": v.version,
            "size": len(v.content or ""),
            "content_preview": (v.content or "")[:120],
            "created_at": v.created_at.isoformat() if v.created_at else None,
        }
        for v in vers
    ])


@router.post("/{doc_id}/versions/{ver_id}/rollback")
def rollback_version(
    doc_id: int,
    ver_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    cur: User = Depends(get_current_user),
):
    ver = db.get(DocumentVersion, ver_id)
    if not ver or ver.doc_id != doc_id:
        raise BizError(msg="版本不存在", code=404)
    doc = db.get(Document, doc_id)
    if not doc:
        raise BizError(msg="文档不存在", code=404)
    ensure_kb_write(cur, doc.kb_id, db)
    kb = db.get(KnowledgeBase, doc.kb_id)
    content = ver.content
    # 回滚前把当前内容也存为一个版本，方便再次恢复。
    old_raw = ""
    if doc.file_path and os.path.isfile(_stored_file(doc.file_path)):
        try:
            old_raw = parser.parse_file(_stored_file(doc.file_path))
        except Exception:
            old_raw = ""
    last_version = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.doc_id == doc_id)
        .order_by(DocumentVersion.version.desc())
        .first()
    )
    db.add(DocumentVersion(
        doc_id=doc_id,
        version=(last_version.version if last_version else 0) + 1,
        content=old_raw,
        file_path=doc.file_path,
    ))
    # 保存为新文件
    new_path = _new_stored_path(".txt")
    with open(new_path, "w", encoding="utf-8") as f:
        f.write(content)
    doc.file_path = Path(new_path).name
    doc.size = Path(new_path).stat().st_size
    chunks = _split_document(doc,content)
    doc.chunk_count = len(chunks)
    doc.status = "indexing"
    db.commit()
    db.refresh(doc)
    task_items = [{
        "name": doc.name, "ok": True, "doc_id": doc.id, "chunk_count": len(chunks),
        "chunks": chunks, "format": doc.format,
    }]
    task_id = _create_vector_task("rollback", task_items)
    background_tasks.add_task(_run_vector_task, task_id, kb.name, kb.embedding_model, task_items)
    return success({**_info(doc), "chunk_count": len(chunks), "task_id": task_id})


def _create_vector_task(kind: str, items: list[dict]) -> str:
    task_id = uuid4().hex
    total = sum(int(item.get("chunk_count") or 0) for item in items) or len(items)
    _VECTOR_TASKS[task_id] = {
        "id": task_id,
        "kind": kind,
        "status": "queued",
        "progress": 0,
        "total": total,
        "done": 0,
        "message": "等待生成向量",
        "items": [{k: v for k, v in item.items() if k != "chunks"} for item in items],
        "error": "",
    }
    return task_id


def _set_task(task_id: str, **updates) -> None:
    task = _VECTOR_TASKS.get(task_id)
    if not task:
        return
    task.update(updates)
    total = int(task.get("total") or 1)
    done = int(task.get("done") or 0)
    if task.get("status") == "done":
        task["progress"] = 100
    else:
        task["progress"] = max(0, min(99, round(done / total * 100)))


def _run_vector_task(task_id: str, kb_name: str, model_name: str, items: list[dict]) -> None:
    db = SessionLocal()
    try:
        _set_task(task_id, status="running", message="正在生成向量")
        done = 0
        for item in items:
            doc_id = int(item["doc_id"])
            chunks = item.get("chunks") or []
            fmt = item.get("format") or "txt"
            name = item.get("name") or ""
            _set_task(task_id, message=f"正在处理 {name}", done=done)
            _build_vectors(kb_name, model_name, doc_id, name, fmt, chunks)
            done += len(chunks) or 1
            doc = db.get(Document, doc_id)
            if doc:
                doc.status = "ready"
                db.commit()
            _set_task(task_id, done=done)
        _set_task(task_id, status="done", done=int(_VECTOR_TASKS[task_id].get("total") or done), message="向量生成完成")
    except Exception as e:
        _set_task(task_id, status="error", error=str(e), message="向量生成失败")
        try:
            for item in items:
                doc = db.get(Document, int(item["doc_id"]))
                if doc:
                    doc.status = "error"
            db.commit()
        except Exception:
            pass
    finally:
        db.close()


# ============ 向量构建辅助 ============

def _build_vectors(kb_name: str, model_name: str, doc_id: int, doc_name: str, fmt: str, chunks: list[str]) -> None:
    """编码成功后再替换向量，模型异常时旧索引仍然可读。"""
    if not chunks:
        chroma_client.delete_vectors(kb_name, {"doc_id": doc_id})
        return
    vecs = embedding.embed_texts(chunks, model_name=model_name)
    ids = [f"{doc_id}_{i}" for i in range(len(chunks))]
    metas = [
        {
            "doc_id": doc_id,
            "doc_name": doc_name,
            "format": fmt,
            "chunk_index": i,
            **splitter.chunk_metadata(chunk, doc_name),
        }
        for i, chunk in enumerate(chunks)
    ]
    col=chroma_client.get_or_create_collection(kb_name)
    old_ids=col.get(where={'doc_id':doc_id},include=[])['ids']
    chroma_client.upsert_vectors(kb_name, ids, vecs.tolist(), chunks, metas)
    stale=set(old_ids)-set(ids)
    if stale:col.delete(ids=list(stale))


def _normalize_vector(vector: list[float]) -> list[float]:
    values = [float(x) for x in vector]
    norm = sum(x * x for x in values) ** 0.5
    if norm <= 0:
        return values
    return [x / norm for x in values]


def _cosine_similarity(left: list[float] | None, right: list[float] | None) -> float | None:
    if not left or not right:
        return None
    n = min(len(left), len(right))
    if n == 0:
        return None
    lvals = [float(x) for x in left[:n]]
    rvals = [float(x) for x in right[:n]]
    denom = (sum(x * x for x in lvals) ** 0.5) * (sum(x * x for x in rvals) ** 0.5)
    if denom <= 0:
        return None
    return sum(a * b for a, b in zip(lvals, rvals)) / denom


def _get_chunks(doc: Document) -> list[dict]:
    """从 chroma 读取该文档的文本块。"""
    try:
        col = chroma_client.get_or_create_collection(doc.kb.name)  # type: ignore[arg-type]
        data = col.get(where={"doc_id": doc.id}, include=["documents", "metadatas"])
        items = []
        for i, (t, m) in enumerate(zip(data["documents"], data["metadatas"])):
            items.append({"index": m.get("chunk_index", i), "text": t})
        items.sort(key=lambda x: x["index"])
        return items
    except Exception:
        return []


def _info(d: Document) -> dict:
    return {
        "id": d.id,
        "kb_id": d.kb_id,
        "name": d.name,
        "size": d.size,
        "format": d.format,
        "chunk_count": d.chunk_count,
        "chunk_size": d.chunk_size,
        "chunk_overlap": d.chunk_overlap,
        "status": d.status,
        "uploaded_at": d.uploaded_at.isoformat() if d.uploaded_at else None,
    }
