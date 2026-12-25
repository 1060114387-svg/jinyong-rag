"""Chroma 向量库客户端封装（按知识库名隔离 collection）。"""

from __future__ import annotations

import hashlib
import os
from threading import Lock
from typing import Any

import chromadb
from chromadb.config import Settings

from app.core.config import get_settings, resolve_storage_path

# 单例 client
_client_lock = Lock()
_client: chromadb.api.ClientAPI | None = None
_client_path: str | None = None


def _native_path(folder: str) -> str:
    """Windows 原生 HNSW 对含中文的绝对路径写入不完整。优先使用等价相对路径。"""
    if os.name != "nt" or folder.isascii():
        return folder
    try:
        relative = os.path.relpath(folder)
        if relative.isascii():
            return relative
    except ValueError:
        pass
    import ctypes

    buf = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetShortPathNameW(folder, buf, len(buf))
    if length and length < len(buf) and buf.value.isascii():
        return buf.value
    raise RuntimeError("请从 backend 目录启动，或将 Chroma 存储目录设置为纯英文路径。")


def get_client() -> chromadb.api.ClientAPI:
    """返回持久化 Chroma 客户端；chroma_dir 在线修改后会自动切换目录。"""
    global _client, _client_path
    chroma_dir = resolve_storage_path(str(get_settings().get("storage.chroma_dir", "./storage/chroma")))
    with _client_lock:
        if _client is None or _client_path != chroma_dir:
            os.makedirs(chroma_dir, exist_ok=True)
            _client = chromadb.PersistentClient(
                path=_native_path(chroma_dir),
                settings=Settings(anonymized_telemetry=False, allow_reset=True),
            )
            _client_path = chroma_dir
        return _client


def _safe_collection_name(kb_name: str) -> str:
    """将知识库名映射为合法 collection 名（chroma 1.x 要求 [a-zA-Z0-9._-]，
    首尾为字母数字，3-512 字符）。用 kb_ + 名称 md5 哈希，稳定且合法。"""
    h = hashlib.md5(kb_name.encode("utf-8")).hexdigest()
    return f"kb_{h}"


def get_or_create_collection(kb_name: str):
    """获取/创建某知识库对应的 collection（按知识库名隔离）。

    使用 cosine 距离空间，便于把距离直接换算为余弦相似度。
    """
    return get_client().get_or_create_collection(
        name=_safe_collection_name(kb_name),
        metadata={"hnsw:space": "cosine"},
    )


def delete_collection(kb_name: str) -> None:
    """删除某知识库的整个 collection（物理删除向量）。"""
    try:
        get_client().delete_collection(name=_safe_collection_name(kb_name))
    except Exception:
        # collection 不存在时静默
        pass


def rename_collection(old_name: str, new_name: str) -> None:
    """迁移某知识库的整个 collection，用于知识库重命名时保留已有向量。"""
    old_key = _safe_collection_name(old_name)
    new_key = _safe_collection_name(new_name)
    if old_key == new_key:
        return
    client = get_client()
    try:
        src = client.get_collection(name=old_key)
    except Exception:
        # 源集合不存在（例如知识库还没有任何文档）时，确保新集合可创建即可。
        get_or_create_collection(new_name)
        return

    if src.count() == 0:
        try:
            client.delete_collection(name=old_key)
        except Exception:
            pass
        get_or_create_collection(new_name)
        return

    data = src.get(include=["documents", "metadatas", "embeddings"])
    ids = list(data.get("ids") or [])
    documents = list(data.get("documents") or [])
    metadatas = list(data.get("metadatas") or [])
    raw_embeddings = data.get("embeddings")
    embeddings = list(raw_embeddings) if raw_embeddings is not None else []
    # 目标集合可能有上次失败留下的残留数据，先清空再完整复制。
    try:
        client.delete_collection(name=new_key)
    except Exception:
        pass
    dest = client.get_or_create_collection(name=new_key, metadata={"hnsw:space": "cosine"})
    batch = 256
    for start in range(0, len(ids), batch):
        end = start + batch
        embs = [emb.tolist() if hasattr(emb, "tolist") else emb for emb in embeddings[start:end]]
        dest.upsert(
            ids=ids[start:end],
            embeddings=embs,
            documents=documents[start:end],
            metadatas=metadatas[start:end],
        )
    try:
        client.delete_collection(name=old_key)
    except Exception:
        # 新集合已经复制完成；旧集合清理失败不阻断重命名。
        pass


def upsert_vectors(
    kb_name: str,
    ids: list[str],
    embeddings: list[list[float]],
    documents: list[str],
    metadatas: list[dict[str, Any]],
) -> None:
    """批量写入/更新向量。"""
    col = get_or_create_collection(kb_name)
    col.upsert(ids=ids, embeddings=embeddings, documents=documents, metadatas=metadatas)


def delete_vectors(kb_name: str, where: dict[str, Any]) -> None:
    """按 metadata 条件删除向量（如 where={"doc_id": 1}）。"""
    col = get_or_create_collection(kb_name)
    col.delete(where=where)


def count_vectors(kb_name: str, where: dict[str, Any] | None = None) -> int:
    col = get_or_create_collection(kb_name)
    return col.count() if where is None else col.count(where=where)
