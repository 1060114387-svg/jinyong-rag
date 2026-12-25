"""统一响应格式。

所有接口返回：{ "code": 0, "msg": "ok", "data": {...} }
"""
from __future__ import annotations

from typing import Any

from fastapi.responses import JSONResponse


def success(data: Any = None, msg: str = "ok") -> dict[str, Any]:
    return {"code": 0, "msg": msg, "data": data}


def error(msg: str = "error", code: int = -1, data: Any = None) -> dict[str, Any]:
    return {"code": code, "msg": msg, "data": data}


class SuccessResponse(JSONResponse):
    def __init__(self, data: Any = None, msg: str = "ok", status_code: int = 200):
        super().__init__(status_code=status_code, content=success(data, msg))


class ErrorResponse(JSONResponse):
    def __init__(self, msg: str = "error", code: int = -1, status_code: int = 400, data: Any = None):
        super().__init__(status_code=status_code, content=error(msg, code, data))
