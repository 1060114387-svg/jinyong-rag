"""FastAPI 应用入口。

启动：python run.py  （默认 8010） 或 uvicorn app.main:app --reload --port 8010
"""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager, suppress
from datetime import timedelta

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import api_router
from app.core.config import get_settings
from app.core.database import init_db
from app.core.date_utils import utc_now
from app.core.exceptions import register_exception_handlers

_settings = get_settings()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 启动：建表 + 初始化默认数据
    init_db()
    _seed_defaults()
    cleanup_task = asyncio.create_task(_log_cleanup_loop())
    try:
        yield
    finally:
        cleanup_task.cancel()
        with suppress(asyncio.CancelledError):
            await cleanup_task


def _cleanup_expired_logs() -> int:
    """按 logs.retention_days 自动清理过期对话日志；0 表示关闭自动清理。"""
    days = int(get_settings().get("logs.retention_days", 0) or 0)
    if days <= 0:
        return 0
    from app.core.database import SessionLocal
    from app.models import ChatLog

    db = SessionLocal()
    try:
        cutoff = utc_now() - timedelta(days=days)
        deleted = db.query(ChatLog).filter(ChatLog.created_at < cutoff).delete(synchronize_session=False)
        db.commit()
        if deleted:
            logger.info("auto cleaned %s expired chat logs (older than %s days)", deleted, days)
        return int(deleted or 0)
    finally:
        db.close()


async def _log_cleanup_loop() -> None:
    while True:
        try:
            await asyncio.to_thread(_cleanup_expired_logs)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("auto log cleanup failed")
        hours = max(1, int(get_settings().get("logs.auto_cleanup_hours", 6) or 6))
        await asyncio.sleep(hours * 3600)


app = FastAPI(
    title=_settings.get("app.name", "RAG 对话机器人平台"),
    version=_settings.get("app.version", "1.0.0"),
    description="基于 RAG 的金庸武侠对话机器人及智能体开发平台",
    lifespan=lifespan,
)

# 反向代理同源访问，开发端口通过白名单放行。
app.add_middleware(
    CORSMiddleware,
    allow_origins=_settings.get("app.cors_origins", ["http://127.0.0.1:5180", "http://localhost:5180"]),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 异常处理
register_exception_handlers(app)

# 路由
app.include_router(api_router, prefix="/api/v1")


def _initial_admin_password() -> str:
    """仅在首次创建管理员时读取环境变量，不写入配置文件。"""
    password = os.environ.get("INITIAL_ADMIN_PASSWORD", "")
    if len(password.strip()) < 12 or len(password.encode("utf-8")) > 72:
        raise RuntimeError(
            "请设置 INITIAL_ADMIN_PASSWORD 后启动（至少 12 个字符，最多 72 个 UTF-8 字节）。"
        )
    return password


def _seed_defaults() -> None:
    """初始化默认角色、超级管理员、默认 Embedding 模型记录。"""
    from app.core.database import SessionLocal
    from app.core.security import hash_password
    from app.models import EmbeddingModel, Role, User

    db = SessionLocal()
    try:
        # 角色
        if db.query(Role).count() == 0:
            db.add(Role(name="超级管理员", description="拥有全部权限",
                        permissions={"all": True}))
            db.add(Role(name="知识库管理员", description="管理知识库与文档",
                        permissions={"chat.use": True, "kb.manage": True, "document.manage": True, "logs.view_department": True}))
            db.add(Role(name="普通用户", description="仅可使用对话机器人",
                        permissions={"chat.use": True}))
            db.commit()
        else:
            defaults = {
                1: {"all": True},
                2: {"chat.use": True, "kb.manage": True, "document.manage": True, "logs.view_department": True},
                3: {"chat.use": True},
            }
            changed = False
            for role_id, permissions in defaults.items():
                role = db.get(Role, role_id)
                if role and (not role.permissions or any(k in role.permissions for k in ("kb", "document", "chat"))):
                    role.permissions = permissions
                    changed = True
            if changed:
                db.commit()
        # 超级管理员
        if db.query(User).filter(User.username == "admin").count() == 0:
            db.add(User(
                username="admin",
                password_hash=hash_password(_initial_admin_password()),
                email="admin@example.com",
                dept="管理部",
                role_id=1,
                status=1,
            ))
            db.commit()
        # 默认 Embedding 模型记录：与配置项 embedding.default_model 保持一致。
        if db.query(EmbeddingModel).count() == 0:
            default_model = str(_settings.get("embedding.default_model", "Qwen/Qwen3-Embedding-0.6B"))
            dim = 512 if "bge-small-zh" in default_model else 1024
            db.add(EmbeddingModel(
                name=default_model,
                path=default_model,
                dim=dim,
                description="默认检索 Embedding 模型",
                is_default=True,
            ))
            db.commit()
    finally:
        db.close()


@app.get("/")
def root():
    return {"msg": "金庸武侠 RAG 对话机器人平台 API", "docs": "/docs", "health": "/api/v1/health"}
