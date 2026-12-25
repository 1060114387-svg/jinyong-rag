"""全局异常处理与自定义业务异常。"""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.response import ErrorResponse


class BizError(Exception):
    """业务异常基类。"""

    def __init__(self, msg: str = "业务异常", code: int = -1, status_code: int | None = None):
        self.msg = msg
        self.code = code
        # 多数调用只传业务 code（如 404/403）。未显式指定 HTTP 状态时按标准
        # 状态码映射，避免所有业务错误都返回 HTTP 400。
        if status_code is None:
            status_code = code if 400 <= code <= 599 else 400
        self.status_code = status_code
        super().__init__(msg)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(BizError)
    async def _biz_error_handler(_: Request, exc: BizError):
        return ErrorResponse(msg=exc.msg, code=exc.code, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(_: Request, exc: RequestValidationError):
        return ErrorResponse(msg="参数校验失败", code=422, status_code=422, data=[{"loc":list(e["loc"]),"msg":e["msg"],"type":e["type"]} for e in exc.errors()])

    @app.exception_handler(StarletteHTTPException)
    async def _http_handler(_: Request, exc: StarletteHTTPException):
        return ErrorResponse(msg=str(exc.detail), code=exc.status_code, status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def _global_handler(_: Request, exc: Exception):
        import logging
        logging.getLogger(__name__).exception('请求处理失败')
        return ErrorResponse(msg="服务器内部错误，请检查后端日志", code=500, status_code=500)
