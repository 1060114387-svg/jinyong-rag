"""API 查询参数中的 ISO 8601 时间解析。"""
from __future__ import annotations

from datetime import datetime, timezone

from app.core.exceptions import BizError


def utc_now() -> datetime:
    """数据库统一保存不带时区标记的 UTC 时间，与旧数据和日期筛选保持一致。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def parse_iso_datetime(value: str | None, *, field: str = "时间", end_of_day: bool = False) -> datetime | None:
    """解析可选时间参数；非法格式返回 400 业务错误，而不是让接口 500。

    只传日期（YYYY-MM-DD）且作为区间右端点时，按当天 23:59:59.999999 处理，
    避免“上传截止 2026-12-24”漏掉当天白天的文档。
    """
    if not value or not value.strip():
        return None
    text = value.strip()
    try:
        parsed = datetime.fromisoformat(text)
    except (TypeError, ValueError) as exc:
        raise BizError(msg=f"{field}格式不正确，请使用 ISO 8601 格式", code=400) from exc
    if end_of_day and len(text) == 10:
        parsed = parsed.replace(hour=23, minute=59, second=59, microsecond=999999)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed
