"""系统管理与配置管理接口：模型配置 / 系统参数 / 检索参数 / 回答配置。"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.config import get_settings, reload_settings, resolve_storage_path, update_config
from app.core.database import get_db
from app.core.deps import require_super_admin
from app.core.exceptions import BizError
from app.core.response import success
from app.models import EmbeddingModel, User

router = APIRouter(prefix="/system", tags=["系统管理"])
logger = logging.getLogger(__name__)

_DEFAULT_EMBEDDING_NAME = "Qwen/Qwen3-Embedding-0.6B"
_KNOWN_MODEL_DIMS = {
    "Qwen/Qwen3-Embedding-0.6B": 1024,
    "Qwen/Qwen3-Embedding-4B": 2560,
    "Qwen/Qwen3-Embedding-8B": 4096,
    "BAAI/bge-small-zh-v1.5": 512,
    "BAAI/bge-base-zh-v1.5": 768,
}


class ParamsIn(BaseModel):
    app: dict | None = None
    document: dict | None = None
    embedding: dict | None = None
    retrieval: dict | None = None
    chat: dict | None = None
    llm: dict | None = None
    security: dict | None = None
    storage: dict | None = None
    cache: dict | None = None
    logs: dict | None = None


class ModelIn(BaseModel):
    name: str
    path: str = ""
    dim: int = 1024
    description: str = ""
    is_default: bool = False


class ModelUpdate(BaseModel):
    name: str | None = None
    path: str | None = None
    dim: int | None = None
    description: str | None = None
    is_default: bool | None = None


_ALLOWED_PARAM_KEYS = {
    "app": {"request_timeout", "login_max_fail", "login_lock_minutes", "token_expire_minutes"},
    "document": {"default_chunk_size", "default_chunk_overlap", "max_file_size_mb", "allowed_formats"},
    "embedding": {"default_model", "batch_size", "cache_dir"},
    "retrieval": {"default_top_k", "default_score_threshold", "max_answer_length", "timeout_seconds"},
    "chat": {"max_context_turns", "max_context_tokens"},
    "llm": {"enabled", "base_url", "model", "temperature", "max_tokens", "timeout"},
    "security": {
        "sensitive_words", "refusal_keywords", "refusal_message",
        "dialogue_rules", "corrections", "question_rewrites",
    },
    "storage": {"chroma_dir", "upload_dir", "version_dir"},
    "cache": {"enabled", "vector_ttl"},
    "logs": {"retention_days", "auto_cleanup_hours"},
}


def _model_info(m: EmbeddingModel) -> dict:
    return {
        "id": m.id, "name": m.name, "path": m.path,
        "dim": m.dim, "description": m.description, "is_default": m.is_default,
    }


def _cache_dir_path() -> Path:
    return Path(resolve_storage_path(str(get_settings().get("embedding.cache_dir", "./storage/models"))))


def _candidate_model_name(entry: Path) -> str | None:
    """从本地目录名推断模型名：支持 HF 缓存 models--Org--Model 与普通模型目录。"""
    name = entry.name
    if name.startswith("."):
        return None
    if name.startswith("models--"):
        inferred = name[len("models--"):].replace("--", "/")
        return inferred or None
    if (
        (entry / "config.json").exists()
        or (entry / "modules.json").exists()
        or any(entry.glob("snapshots/*/config.json"))
    ):
        return name
    return None


def _local_model_dim(cache_dir: Path, name: str) -> int:
    if name in _KNOWN_MODEL_DIMS:
        return _KNOWN_MODEL_DIMS[name]
    patterns = [f"models--{name.replace('/', '--')}/snapshots/*/config.json", f"{name}/config.json"]
    for pattern in patterns:
        for config_path in cache_dir.glob(pattern):
            try:
                data = json.loads(config_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for key in ("hidden_size", "embedding_dim", "dim"):
                value = data.get(key)
                if isinstance(value, int) and value > 0:
                    return value
    return 0


def _scan_local_model_names(cache_dir: Path) -> list[str]:
    if not cache_dir.exists():
        return []
    names: set[str] = set()
    for entry in cache_dir.iterdir():
        if not entry.is_dir():
            continue
        candidate = _candidate_model_name(entry)
        if candidate:
            names.add(candidate)
    return sorted(names)


def _apply_default_model_config(model: EmbeddingModel) -> None:
    """把模型管理中选定的默认模型同步到全局配置（失败只记录，不回滚选择）。"""
    try:
        update_config({"embedding": {"default_model": model.path or model.name}})
    except Exception:  # noqa: BLE001
        logger.exception("failed to persist default embedding model to config")


def _ensure_default_model(db: Session) -> None:
    has_default = db.query(EmbeddingModel).filter(EmbeddingModel.is_default.is_(True)).first()
    if has_default:
        return
    model = db.query(EmbeddingModel).order_by(EmbeddingModel.id.asc()).first()
    if not model:
        default_name = str(get_settings().get("embedding.default_model", _DEFAULT_EMBEDDING_NAME))
        model = EmbeddingModel(
            name=default_name,
            path=default_name,
            dim=_KNOWN_MODEL_DIMS.get(default_name, 0),
            description="默认 Embedding 模型",
        )
        db.add(model)
    model.is_default = True
    db.commit()


@router.get("/models")
def list_models(db: Session = Depends(get_db), _: User = Depends(require_super_admin)):
    models = db.query(EmbeddingModel).order_by(EmbeddingModel.id.asc()).all()
    return success([_model_info(m) for m in models])


@router.post("/models")
def add_model(body: ModelIn, db: Session = Depends(get_db), _: User = Depends(require_super_admin)):
    name = body.name.strip()
    path = body.path.strip() or name
    if not name:
        raise BizError(msg="模型名称不能为空", code=400)
    if body.dim < 1:
        raise BizError(msg="向量维度必须大于 0", code=400)
    if db.query(EmbeddingModel).filter(EmbeddingModel.name == name).first():
        raise BizError(msg="模型名称已存在", code=400)
    m = EmbeddingModel(
        name=name,
        path=path,
        dim=body.dim,
        description=body.description,
        is_default=False,
    )
    db.add(m)
    db.flush()
    if body.is_default or not db.query(EmbeddingModel).filter(EmbeddingModel.is_default.is_(True)).first():
        db.query(EmbeddingModel).filter(EmbeddingModel.id != m.id).update({EmbeddingModel.is_default: False})
        m.is_default = True
    db.commit()
    db.refresh(m)
    if m.is_default:
        _apply_default_model_config(m)
    return success(_model_info(m))


@router.put("/models/{model_id}")
def update_model(
    model_id: int,
    body: ModelUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_super_admin),
):
    m = db.get(EmbeddingModel, model_id)
    if not m:
        raise BizError(msg="模型不存在", code=404)
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise BizError(msg="模型名称不能为空", code=400)
        if name != m.name and db.query(EmbeddingModel).filter(EmbeddingModel.name == name).first():
            raise BizError(msg="模型名称已存在", code=400)
        m.name = name
    if body.path is not None:
        m.path = body.path.strip() or m.name
    if body.dim is not None:
        if body.dim < 1:
            raise BizError(msg="向量维度必须大于 0", code=400)
        m.dim = body.dim
    if body.description is not None:
        m.description = body.description
    if body.is_default is True:
        db.query(EmbeddingModel).filter(EmbeddingModel.id != m.id).update({EmbeddingModel.is_default: False})
        m.is_default = True
    elif body.is_default is False and m.is_default:
        raise BizError(msg="请先将其他模型设为默认，再取消当前默认模型", code=400)
    db.commit()
    db.refresh(m)
    if body.is_default is True:
        _apply_default_model_config(m)
    return success(_model_info(m))


@router.delete("/models/{model_id}")
def delete_model(model_id: int, db: Session = Depends(get_db), _: User = Depends(require_super_admin)):
    m = db.get(EmbeddingModel, model_id)
    if not m:
        raise BizError(msg="模型不存在", code=404)
    if m.is_default:
        raise BizError(msg="默认模型不能删除，请先设置其他模型为默认", code=400)
    if db.query(EmbeddingModel).count() <= 1:
        raise BizError(msg="至少保留一个 Embedding 模型", code=400)
    db.delete(m)
    db.commit()
    return success(msg="已删除")


@router.post("/models/scan")
def scan_local_models(db: Session = Depends(get_db), _: User = Depends(require_super_admin)):
    """扫描本地模型目录（HF 缓存目录或普通模型文件夹），同步到模型管理列表。"""
    cache_dir = _cache_dir_path()
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

    items: list[dict] = []
    for name in _scan_local_model_names(cache_dir):
        model = db.query(EmbeddingModel).filter(EmbeddingModel.name == name).first()
        created = False
        dim = _local_model_dim(cache_dir, name)
        if not model:
            model = EmbeddingModel(
                name=name,
                path=name,
                dim=dim or 0,
                description="本地模型目录扫描发现",
                is_default=False,
            )
            db.add(model)
            db.flush()
            created = True
        else:
            model.path = name
            if dim:
                model.dim = dim
        items.append({"id": model.id, "name": model.name, "path": model.path, "created": created})

    # 目录里暂时没有可用模型时，至少保留配置中的默认 Embedding 记录（首次部署体验）。
    if db.query(EmbeddingModel).count() == 0:
        default_name = str(get_settings().get("embedding.default_model", _DEFAULT_EMBEDDING_NAME))
        model = EmbeddingModel(
            name=default_name,
            path=default_name,
            dim=_KNOWN_MODEL_DIMS.get(default_name, 0),
            description="默认 Embedding 模型",
            is_default=True,
        )
        db.add(model)
        db.flush()
        items.append({"id": model.id, "name": model.name, "path": model.path, "created": True})
    db.commit()
    _ensure_default_model(db)
    return success({
        "cache_dir": str(cache_dir),
        "count": len(items),
        "items": items,
    })


@router.put("/models/{model_id}/default")
def set_default_model(model_id: int, db: Session = Depends(get_db), _: User = Depends(require_super_admin)):
    m = db.get(EmbeddingModel, model_id)
    if not m:
        raise BizError(msg="模型不存在", code=404)
    db.query(EmbeddingModel).filter(EmbeddingModel.id != m.id).update({EmbeddingModel.is_default: False})
    m.is_default = True
    db.commit()
    db.refresh(m)
    _apply_default_model_config(m)
    return success(_model_info(m), msg="已设为默认")


@router.get("/params")
def get_params(_: User = Depends(require_super_admin)):
    """读取系统参数与检索/回答配置（来自 config.yaml）。"""
    s = get_settings()
    data: dict = {}
    for section, keys in _ALLOWED_PARAM_KEYS.items():
        data[section] = {key: s.get(f"{section}.{key}") for key in keys}
    data["security"]["refusal_message"] = data["security"].get("refusal_message") or "这个问题暂不支持回答。"
    return success(data)


@router.put("/params")
def update_params(body: ParamsIn, _: User = Depends(require_super_admin), db: Session = Depends(get_db)):
    """保存允许在线修改的系统参数。密钥类配置只允许通过环境变量设置。"""
    updates = _filter_params(body.model_dump(exclude_none=True))
    update_config(updates)
    # 通过系统参数修改默认 Embedding 模型时，同步模型管理中的默认标记。
    new_default = updates.get("embedding", {}).get("default_model")
    if new_default:
        m = (
            db.query(EmbeddingModel)
            .filter((EmbeddingModel.name == new_default) | (EmbeddingModel.path == new_default))
            .first()
        )
        if m:
            db.query(EmbeddingModel).filter(EmbeddingModel.id != m.id).update({EmbeddingModel.is_default: False})
            m.is_default = True
            db.commit()
    return get_params(_)


@router.post("/reload")
def reload_config(_: User = Depends(require_super_admin)):
    """热加载配置。"""
    reload_settings()
    return success(msg="配置已重新加载")


def _filter_params(data: dict) -> dict:
    cleaned: dict = {}
    for section, values in data.items():
        if section not in _ALLOWED_PARAM_KEYS or not isinstance(values, dict):
            continue
        allowed = _ALLOWED_PARAM_KEYS[section]
        picked = {key: value for key, value in values.items() if key in allowed}
        if picked:
            cleaned[section] = picked
    return cleaned
