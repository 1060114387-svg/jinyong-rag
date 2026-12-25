"""健康检查接口。"""
from __future__ import annotations

from fastapi import APIRouter

from app.core.config import get_settings
from app.core.response import success

router = APIRouter(tags=["系统"])


@router.get("/health")
def health():
    """健康检查。"""
    s = get_settings()
    return success({
        "status": "ok",
        "app": s.get("app.name"),
        "version": s.get("app.version"),
    })
