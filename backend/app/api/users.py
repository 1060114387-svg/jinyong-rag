"""用户与角色管理接口。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user, require_admin, require_super_admin
from app.core.exceptions import BizError
from app.core.response import success
from app.core.security import hash_password
from app.models import Role, User

router = APIRouter(prefix="/users", tags=["用户管理"])


class UserIn(BaseModel):
    username: str
    password: str
    email: str = ""
    dept: str = ""
    role_id: int = 3
    status: int = 1


class UserUpdate(BaseModel):
    email: str | None = None
    dept: str | None = None
    role_id: int | None = None
    status: int | None = None
    password: str | None = None


@router.get("")
def list_users(
    keyword: str | None = Query(default=None),
    db: Session = Depends(get_db),
    _: User = Depends(require_super_admin),
):
    q = db.query(User)
    if keyword:
        q = q.filter(or_(User.username.contains(keyword), User.email.contains(keyword), User.dept.contains(keyword)))
    users = q.all()
    return success([_info(u) for u in users])


@router.get("/options")
def list_user_options(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """知识库授权弹窗使用的精简用户列表（不暴露邮箱等敏感字段）。"""
    users = db.query(User).filter(User.status == 1).order_by(User.id.asc()).all()
    return success([
        {"id": u.id, "username": u.username, "dept": u.dept, "role_id": u.role_id}
        for u in users
    ])


@router.post("")
def create_user(body: UserIn, db: Session = Depends(get_db), _: User = Depends(require_super_admin)):
    username = body.username.strip()
    if not username:
        raise BizError(msg="用户名不能为空", code=400)
    if len(body.password) < 6:
        raise BizError(msg="密码至少 6 位", code=400)
    if not db.get(Role, body.role_id):
        raise BizError(msg="角色不存在", code=400)
    if db.query(User).filter(User.username == username).first():
        raise BizError(msg="用户名已存在", code=400)
    user = User(
        username=username,
        password_hash=hash_password(body.password),
        email=body.email,
        dept=body.dept,
        role_id=body.role_id,
        status=body.status,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return success(_info(user))


@router.put("/{user_id}")
def update_user(user_id: int, body: UserUpdate, db: Session = Depends(get_db), _: User = Depends(require_super_admin)):
    user = db.get(User, user_id)
    if not user:
        raise BizError(msg="用户不存在", code=404)
    if body.email is not None:
        user.email = body.email
    if body.dept is not None:
        user.dept = body.dept
    if body.role_id is not None:
        if not db.get(Role, body.role_id):
            raise BizError(msg="角色不存在", code=400)
        user.role_id = body.role_id
    if body.status is not None:
        if body.status not in (0, 1):
            raise BizError(msg="状态只能是启用或禁用", code=400)
        user.status = body.status
    if body.password:
        if len(body.password) < 6:
            raise BizError(msg="密码至少 6 位", code=400)
        user.password_hash = hash_password(body.password)
    db.commit()
    return success(_info(user))


@router.delete("/{user_id}")
def delete_user(user_id: int, db: Session = Depends(get_db), _: User = Depends(require_super_admin)):
    user = db.get(User, user_id)
    if not user:
        raise BizError(msg="用户不存在", code=404)
    if user.role_id == 1:
        raise BizError(msg="不可删除超级管理员", code=400)
    db.delete(user)
    db.commit()
    return success(msg="已删除")


@router.get("/roles")
def list_roles(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    roles = db.query(Role).all()
    return success([{"id": r.id, "name": r.name, "description": r.description, "permissions": r.permissions} for r in roles])


def _info(u: User) -> dict:
    return {
        "id": u.id, "username": u.username, "email": u.email,
        "dept": u.dept, "role_id": u.role_id, "status": u.status,
        "created_at": u.created_at.isoformat() if u.created_at else None,
    }
