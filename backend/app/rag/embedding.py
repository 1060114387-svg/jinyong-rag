"""Embedding 模型封装。

默认使用 fastembed 的中文 BGE 小模型。
Qwen3-Embedding 通过 sentence-transformers 加载，输出向量会归一化，适配 Chroma cosine 检索。
"""

from __future__ import annotations

import os
import time
from threading import Lock
from typing import Any

import numpy as np

from app.core.config import get_settings, resolve_storage_path

_DEFAULT_MODEL = "BAAI/bge-small-zh-v1.5"
_FASTEMBED_MODELS = {"BAAI/bge-small-zh-v1.5", "BAAI/bge-base-zh-v1.5"}
_QWEN_MODELS = {
    "Qwen/Qwen3-Embedding-0.6B",
    "Qwen/Qwen3-Embedding-4B",
    "Qwen/Qwen3-Embedding-8B",
}
_SUPPORTED = _FASTEMBED_MODELS | _QWEN_MODELS

_model_cache: dict[str, tuple[Any, str]] = {}
_model_lock = Lock()
_cache_lock = Lock()
_query_cache: dict[tuple[str, str], tuple[float, np.ndarray]] = {}
_QUERY_CACHE_MAX = 512


def _cache_dir() -> str | None:
    raw = get_settings().get("embedding.cache_dir")
    if not raw:
        return None
    path = resolve_storage_path(str(raw))
    os.makedirs(path, exist_ok=True)
    return path


def _normalize_model_name(model_name: str | None = None) -> str:
    name = model_name or get_settings().get("embedding.default_model") or _DEFAULT_MODEL
    if name not in _SUPPORTED:
        raise ValueError(f"尚未支持该向量模型：{name}，请使用已适配的模型。")
    return name


def _get_model(model_name: str | None = None):
    """惰性加载 embedding 模型，返回 (model, backend, name)。"""
    name = _normalize_model_name(model_name)
    # 加载只执行一次，避免并发冷启动时重复分配内存或读到未完成的模型状态。
    with _model_lock:
        if name not in _model_cache:
            _model_cache[name] = _load_model(name)
        model, backend = _model_cache[name]
    return model, backend, name


def _load_model(name: str) -> tuple[Any, str]:
    if name in _FASTEMBED_MODELS:
        from fastembed import TextEmbedding

        model = TextEmbedding(model_name=name, cache_dir=_cache_dir())
        backend = "fastembed"
    else:
        from sentence_transformers import SentenceTransformer

        model = SentenceTransformer(name, cache_folder=_cache_dir(), trust_remote_code=False)
        backend = "sentence_transformers"

    return model, backend


def _encode_sentence_transformers(model: Any, texts: list[str], *, is_query: bool) -> np.ndarray:
    kwargs = {
        "batch_size": int(get_settings().get("embedding.batch_size", 32)),
        "normalize_embeddings": True,
        "show_progress_bar": False,
    }
    if is_query and hasattr(model, "encode_query"):
        vecs = model.encode_query(texts, **kwargs)
    elif (not is_query) and hasattr(model, "encode_document"):
        vecs = model.encode_document(texts, **kwargs)
    elif is_query:
        # Qwen3-Embedding 的 sentence-transformers 配置通常内置 query prompt；
        # encode_query 不存在时用 prompt_name=query 尝试，失败再退回普通 encode。
        try:
            vecs = model.encode(texts, prompt_name="query", **kwargs)
        except Exception:
            vecs = model.encode(texts, **kwargs)
    else:
        vecs = model.encode(texts, **kwargs)
    return np.asarray(vecs, dtype=np.float32)


def embed_texts(texts: list[str], model_name: str | None = None) -> np.ndarray:
    """批量编码文档文本为向量。返回 shape=(n, dim) 的 numpy 数组（已归一化）。"""
    if not texts:
        return np.zeros(
            (
                0,
                {
                    "BAAI/bge-small-zh-v1.5": 512,
                    "BAAI/bge-base-zh-v1.5": 768,
                    "Qwen/Qwen3-Embedding-4B": 2560,
                    "Qwen/Qwen3-Embedding-8B": 4096,
                }.get(_normalize_model_name(model_name), 1024),
            ),
            dtype=np.float32,
        )
    model, backend, _ = _get_model(model_name)
    if backend == "fastembed":
        vecs = list(model.embed(texts))
        return np.asarray(vecs, dtype=np.float32)
    return _encode_sentence_transformers(model, texts, is_query=False)


def embed_query(query: str, model_name: str | None = None) -> np.ndarray:
    """编码用户查询；cache.enabled 时按 cache.vector_ttl 复用查询向量。"""
    settings = get_settings()
    ttl = int(settings.get("cache.vector_ttl", 3600) or 0) if settings.get("cache.enabled") else 0
    key = (_normalize_model_name(model_name), query)
    if ttl > 0:
        with _cache_lock:
            cached = _query_cache.get(key)
            if cached and cached[0] > time.monotonic():
                return cached[1].copy()
    # 模型推理可能很慢，不能占用缓存锁。
    model, backend, _ = _get_model(key[0])
    if backend == "fastembed":
        vec = np.asarray(list(model.query_embed([query]))[0], dtype=np.float32)
    else:
        vec = _encode_sentence_transformers(model, [query], is_query=True)[0]
    if ttl > 0:
        with _cache_lock:
            now = time.monotonic()
            if key not in _query_cache and len(_query_cache) >= _QUERY_CACHE_MAX:
                expired = [k for k, (end, _) in _query_cache.items() if end <= now]
                for k in expired:
                    del _query_cache[k]
                if len(_query_cache) >= _QUERY_CACHE_MAX:
                    _query_cache.pop(next(iter(_query_cache)))
            _query_cache[key] = (now + ttl, vec.copy())
    return vec


def get_dim(model_name: str | None = None) -> int:
    """获取模型输出维度。"""
    return int(embed_texts(["维度探测"], model_name=model_name).shape[1])
