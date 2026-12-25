"""认证接口：注册 / 登录 / 登出 / 当前用户信息。"""
from __future__ import annotations

import re
from datetime import timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.date_utils import utc_now
from app.core.deps import get_current_user
from app.core.exceptions import BizError
from app.core.response import success
from app.core.security import create_token, hash_password, verify_password
from app.models import User

router = APIRouter(prefix="/auth", tags=["认证"])

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_\u4e00-\u9fa5]{3,32}$")


class LoginIn(BaseModel):
    username: str
    password: str


class RegisterIn(BaseModel):
    username: str
    password: str
    email: str = ""


@router.post("/register")
def register(body: RegisterIn, db: Session = Depends(get_db)):
    username = body.username.strip()
    email = body.email.strip()
    if not _USERNAME_RE.match(username):
        raise BizError(msg="用户名需为 3-32 位中文、字母、数字或下划线", code=400)
    if len(body.password) < 6:
        raise BizError(msg="密码至少 6 位", code=400)
    if email and ("@" not in email or len(email) > 128):
        raise BizError(msg="邮箱格式不正确", code=400)
    if db.query(User).filter(User.username == username).first():
        raise BizError(msg="用户名已存在", code=400)

    user = User(
        username=username,
        password_hash=hash_password(body.password),
        email=email,
        dept="普通用户",
        role_id=3,
        status=1,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    token = create_token({"user_id": user.id, "username": user.username, "role_id": user.role_id})
    return success({"token": token, "user": _user_info(user)}, msg="注册成功")


@router.post("/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    settings = get_settings()
    login_max_fail = int(settings.get("app.login_max_fail", 5))
    lock_minutes = int(settings.get("app.login_lock_minutes", 15))
    user = db.query(User).filter(User.username == body.username).first()
    if not user:
        raise BizError(msg="用户名或密码错误", code=401, status_code=401)
    if user.status != 1:
        raise BizError(msg="账号已被禁用", code=403, status_code=403)
    # 锁定检查
    now = utc_now()
    if user.lock_until and user.lock_until > now:
        remain = int((user.lock_until - now).total_seconds() / 60) + 1
        raise BizError(msg=f"账号已被锁定，请 {remain} 分钟后再试", code=403, status_code=403)

    if not verify_password(body.password, user.password_hash):
        user.fail_count += 1
        if user.fail_count >= login_max_fail:
            user.lock_until = utc_now() + timedelta(minutes=lock_minutes)
            user.fail_count = 0
        db.commit()
        raise BizError(msg="用户名或密码错误", code=401, status_code=401)

    # 登录成功，重置失败计数
    user.fail_count = 0
    user.lock_until = None
    db.commit()

    token = create_token({"user_id": user.id, "username": user.username, "role_id": user.role_id})
    return success({"token": token, "user": _user_info(user)})


@router.post("/logout")
def logout(user: User = Depends(get_current_user)):
    # 无状态 token，前端删除即可；这里仅返回成功
    return success(msg="已登出")


@router.get("/profile")
def profile(user: User = Depends(get_current_user)):
    return success(_user_info(user))


def _user_info(user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "dept": user.dept,
        "role_id": user.role_id,
    }
