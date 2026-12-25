"""鉴权与 RBAC 依赖。"""
from __future__ import annotations

from fastapi import Depends, Header
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.exceptions import BizError
from app.core.security import decode_token
from app.models import KnowledgeBase, KnowledgeBaseAccess, User

LEGACY_PERMISSION_MAP = {
    "kb.manage": "kb",
    "document.manage": "document",
    "chat.use": "chat",
}


def get_current_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    """解析 Bearer token，返回当前用户。失败抛业务异常。"""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise BizError(msg="未登录或 token 缺失", code=401, status_code=401)
    token = authorization.split(" ", 1)[1].strip()
    payload = decode_token(token)
    if not payload or "user_id" not in payload:
        raise BizError(msg="token 无效或已过期", code=401, status_code=401)
    user = db.get(User, int(payload["user_id"]))
    if not user or user.status != 1:
        raise BizError(msg="用户不存在或已禁用", code=401, status_code=401)
    return user


def role_permissions(user: User) -> dict:
    role = getattr(user, "role", None)
    permissions = getattr(role, "permissions", None) or {}
    return permissions if isinstance(permissions, dict) else {}


def has_permission(user: User, key: str) -> bool:
    """检查角色权限，兼容早期 kb/document/chat 布尔权限。"""
    # 预设的超级管理员角色（role_id=1）始终拥有全部权限，避免误操作把自己锁在系统外。
    if user.role_id == 1:
        return True
    permissions = role_permissions(user)
    if permissions.get("all") is True:
        return True
    if permissions.get(key) is True:
        return True
    legacy_key = LEGACY_PERMISSION_MAP.get(key)
    if legacy_key and permissions.get(legacy_key) is True:
        return True
    return False


def is_super_admin(user: User) -> bool:
    """超级管理员：预设角色或拥有 all 权限的自定义角色。"""
    return user.role_id == 1 or role_permissions(user).get("all") is True


def require_permission(permission: str):
    def _dep(user: User = Depends(get_current_user)) -> User:
        if not has_permission(user, permission):
            raise BizError(msg="权限不足", code=403, status_code=403)
        return user
    return _dep


def require_admin(user: User = Depends(get_current_user)) -> User:
    """要求具备知识库/文档管理能力。"""
    if not (has_permission(user, "kb.manage") or has_permission(user, "document.manage")):
        raise BizError(msg="权限不足", code=403, status_code=403)
    return user


def require_super_admin(user: User = Depends(get_current_user)) -> User:
    """要求具备系统/用户管理能力。"""
    if not (has_permission(user, "system.manage") or has_permission(user, "user.manage")):
        raise BizError(msg="需要超级管理员权限", code=403, status_code=403)
    return user


def can_read_kb(user: User, kb_id: int, db: Session) -> bool:
    if is_super_admin(user):
        return True
    access = db.query(KnowledgeBaseAccess).filter(
        KnowledgeBaseAccess.user_id == user.id,
        KnowledgeBaseAccess.kb_id == kb_id,
        or_(KnowledgeBaseAccess.can_read.is_(True), KnowledgeBaseAccess.can_write.is_(True)),
    ).first()
    return access is not None


def can_write_kb(user: User, kb_id: int, db: Session) -> bool:
    if is_super_admin(user):
        return True
    access = db.query(KnowledgeBaseAccess).filter(
        KnowledgeBaseAccess.user_id == user.id,
        KnowledgeBaseAccess.kb_id == kb_id,
        KnowledgeBaseAccess.can_write.is_(True),
    ).first()
    return access is not None


def accessible_kb_ids(user: User, db: Session) -> list[int] | None:
    """返回可访问知识库 id；None 表示超级管理员可访问全部。

    知识库管理员也只访问被授权的知识库（需求：知识库管理→指定范围）。
    读写授权行均可访问；写权限由 can_write_kb 单独判断。
    """
    if is_super_admin(user):
        return None
    rows = db.query(KnowledgeBaseAccess).filter(
        KnowledgeBaseAccess.user_id == user.id,
        or_(KnowledgeBaseAccess.can_read.is_(True), KnowledgeBaseAccess.can_write.is_(True)),
    ).all()
    return [row.kb_id for row in rows]


def ensure_kb_read(user: User, kb_id: int, db: Session) -> None:
    kb = db.get(KnowledgeBase, kb_id)
    if not kb or kb.status != 1:
        raise BizError(msg="知识库不存在", code=404)
    if not can_read_kb(user, kb_id, db):
        raise BizError(msg="无权访问该知识库", code=403, status_code=403)


def ensure_kb_write(user: User, kb_id: int, db: Session) -> None:
    kb = db.get(KnowledgeBase, kb_id)
    if not kb or kb.status != 1:
        raise BizError(msg="知识库不存在", code=404)
    if not can_write_kb(user, kb_id, db):
        raise BizError(msg="无权管理该知识库", code=403, status_code=403)
