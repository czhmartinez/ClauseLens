"""北京时间展示与筛选边界；数据库的无时区时间按 UTC 存储。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo


SHANGHAI = ZoneInfo("Asia/Shanghai")


def shanghai_time(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(SHANGHAI)


def shanghai_day_boundary_utc(value: str | None, *, next_day: bool = False) -> datetime | None:
    """页面传来的北京时间日期/时刻 -> UTC 查询边界。"""
    if not value:
        return None
    try:
        local = datetime.fromisoformat(value)
    except ValueError:
        return None
    if local.tzinfo is None:
        local = local.replace(tzinfo=SHANGHAI)
    if next_day:
        local += timedelta(days=1)
    return local.astimezone(timezone.utc)
