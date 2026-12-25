"""数据库连接与会话管理（SQLAlchemy 2.0 + SQLite）。"""
from __future__ import annotations

import os
from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings, resolve_storage_path

_settings = get_settings()
_db_url: str = _settings.get("database.url", "sqlite:///./storage/app.db")
_echo: bool = _settings.get("database.echo", False)

# 确保 SQLite 的文件目录存在
if _db_url.startswith("sqlite:///"):
    _db_file = _db_url.replace("sqlite:///", "", 1)
    if _db_file != ":memory:" and not os.path.isabs(_db_file):
        _db_file=resolve_storage_path(_db_file)
        _db_url="sqlite:///"+_db_file.replace("\\","/")
    _db_dir = os.path.dirname(_db_file)
    if _db_dir:
        os.makedirs(_db_dir, exist_ok=True)

# SQLite 需要禁用线程检查以支持 FastAPI 的多线程
connect_args = {"check_same_thread": False} if _db_url.startswith("sqlite") else {}

engine = create_engine(_db_url, echo=_echo, connect_args=connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    """ORM 模型基类。"""
    pass


def get_db() -> Generator[Session, None, None]:
    """FastAPI 依赖：获取数据库会话，请求结束自动关闭。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """创建所有表（开发期使用；生产建议用 Alembic 迁移）。"""
    # 触发模型导入，确保 metadata 已注册
    from app.models import models  # noqa: F401
    Base.metadata.create_all(bind=engine)
    _ensure_sqlite_columns()


def _ensure_sqlite_columns() -> None:
    """给已有 SQLite 库补上后续新增的可空字段（轻量前向兼容迁移）。"""
    if engine.url.get_backend_name() != "sqlite":
        return
    from sqlalchemy import inspect

    existing = {column["name"] for column in inspect(engine).get_columns("chat_sessions")}
    additions = {"top_k": "INTEGER", "score_threshold": "FLOAT"}
    with engine.begin() as connection:
        for name, ddl in additions.items():
            if name not in existing:
                connection.exec_driver_sql(f"ALTER TABLE chat_sessions ADD COLUMN {name} {ddl}")
