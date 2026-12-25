"""角色管理接口。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import require_super_admin
from app.core.exceptions import BizError
from app.core.response import success
from app.models import Role, User

router = APIRouter(prefix="/roles", tags=["角色管理"])


DEFAULT_PERMISSIONS = {
    "chat.use": "使用对话机器人",
    "kb.manage": "管理被授权的知识库",
    "document.manage": "管理被授权知识库的文档",
    "user.manage": "管理用户和角色",
    "system.manage": "管理系统配置",
    "logs.view_all": "查看全部对话日志",
    "logs.view_department": "查看本部门对话日志",
}


class RoleIn(BaseModel):
    name: str
    description: str = ""
    permissions: dict = {}


class RoleUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    permissions: dict | None = None


@router.get("/permissions")
def permission_options(_: User = Depends(require_super_admin)):
    return success(DEFAULT_PERMISSIONS)


@router.get("")
def list_roles(db: Session = Depends(get_db), _: User = Depends(require_super_admin)):
    roles = db.query(Role).order_by(Role.id.asc()).all()
    return success([_info(r) for r in roles])


@router.post("")
def create_role(body: RoleIn, db: Session = Depends(get_db), _: User = Depends(require_super_admin)):
    if db.query(Role).filter(Role.name == body.name).first():
        raise BizError(msg="角色名已存在", code=400)
    role = Role(name=body.name, description=body.description, permissions=_normalize_permissions(body.permissions))
    db.add(role)
    db.commit()
    db.refresh(role)
    return success(_info(role))


@router.put("/{role_id}")
def update_role(role_id: int, body: RoleUpdate, db: Session = Depends(get_db), _: User = Depends(require_super_admin)):
    role = db.get(Role, role_id)
    if not role:
        raise BizError(msg="角色不存在", code=404)
    if body.name is not None:
        existed = db.query(Role).filter(Role.name == body.name, Role.id != role_id).first()
        if existed:
            raise BizError(msg="角色名已存在", code=400)
        role.name = body.name
    if body.description is not None:
        role.description = body.description
    if body.permissions is not None:
        role.permissions = _normalize_permissions(body.permissions)
    db.commit()
    return success(_info(role))


@router.delete("/{role_id}")
def delete_role(role_id: int, db: Session = Depends(get_db), _: User = Depends(require_super_admin)):
    if role_id in (1, 2, 3):
        raise BizError(msg="默认角色不可删除", code=400)
    role = db.get(Role, role_id)
    if not role:
        raise BizError(msg="角色不存在", code=404)
    if role.users:
        raise BizError(msg="仍有用户使用该角色，无法删除", code=400)
    db.delete(role)
    db.commit()
    return success(msg="已删除")


def _normalize_permissions(permissions: dict | None) -> dict:
    if not isinstance(permissions, dict):
        return {}
    if permissions.get("all") is True:
        return {"all": True}
    allowed = set(DEFAULT_PERMISSIONS)
    return {key: bool(value) for key, value in permissions.items() if key in allowed and value is True}


def _info(role: Role) -> dict:
    return {
        "id": role.id,
        "name": role.name,
        "description": role.description,
        "permissions": role.permissions or {},
    }
