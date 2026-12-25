"""安全工具：密码加密（bcrypt）与 JWT token。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import secrets
import bcrypt
import jwt

from app.core.config import get_settings

# bcrypt 限制密码最长 72 字节
_MAX_PWD = 72


_process_secret=secrets.token_urlsafe(48)


def _secret() -> str:
    return get_settings().get('app.secret_key') or _process_secret


def _expire_minutes() -> int:
    return int(get_settings().get("app.token_expire_minutes", 1440))


def hash_password(password: str) -> str:
    pw = password.encode("utf-8")[:_MAX_PWD]
    return bcrypt.hashpw(pw, bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        pw = plain.encode("utf-8")[:_MAX_PWD]
        return bcrypt.checkpw(pw, hashed.encode("utf-8"))
    except Exception:
        return False


def create_token(payload: dict[str, Any]) -> str:
    data = payload.copy()
    expire = datetime.now(timezone.utc) + timedelta(minutes=_expire_minutes())
    data.update({"exp": expire})
    return jwt.encode(data, _secret(), algorithm="HS256")


def decode_token(token: str) -> dict[str, Any] | None:
    try:
        return jwt.decode(token, _secret(), algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
