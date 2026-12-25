"""运行时修复点的回归测试。"""

import threading
import time
from datetime import datetime, timezone

import pytest

from app.core.date_utils import parse_iso_datetime, utc_now
from app.core.exceptions import BizError
from app.services.chat.runtime import _call_with_timeout


def test_call_with_timeout_returns_value():
    assert _call_with_timeout(lambda: 42, 1) == 42


def test_call_with_timeout_propagates_normal_exception():
    def boom():
        raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        _call_with_timeout(boom, 1)


def test_call_with_timeout_returns_on_time_without_waiting_for_slow_task():
    """原实现的 with 会在 __exit__ 等待慢任务结束，超时形同虚设。"""
    gate = threading.Event()
    started = time.perf_counter()
    try:
        with pytest.raises(TimeoutError):
            _call_with_timeout(lambda: gate.wait(5), 1)
        elapsed = time.perf_counter() - started
    finally:
        gate.set()  # 放行后台线程，避免留下阻塞任务
    assert elapsed < 2.5, f"超时耗时 {elapsed:.2f}s，说明仍在等待慢任务"


def test_parse_iso_datetime():
    assert parse_iso_datetime(None) is None
    assert parse_iso_datetime("  ") is None
    assert parse_iso_datetime("2024-01-02T03:04:05") == datetime(2024, 1, 2, 3, 4, 5)
    assert parse_iso_datetime("2024-01-02", end_of_day=True) == datetime(2024, 1, 2, 23, 59, 59, 999999)
    with pytest.raises(BizError) as exc_info:
        parse_iso_datetime("not-a-date", field="开始时间")
    assert exc_info.value.code == 400
    assert exc_info.value.status_code == 400
    assert "开始时间" in exc_info.value.msg


def test_database_utc_matches_offset_filter():
    before = datetime.now(timezone.utc).replace(tzinfo=None)
    value = utc_now()
    assert value.tzinfo is None and before <= value <= datetime.now(timezone.utc).replace(tzinfo=None)
    assert parse_iso_datetime("2026-12-25T08:00:00+08:00") == datetime(2026, 12, 25)
