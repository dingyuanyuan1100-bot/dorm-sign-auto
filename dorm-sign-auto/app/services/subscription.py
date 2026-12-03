# -*- coding: utf-8 -*-
"""
services/subscription.py — 会员有效期计算（纯函数，不依赖 Web 层，便于单测）

规则：
- 首次开通：从当前时间起算 N 个月
- 续费：从「原到期时间」顺延，而不是从今天重算（用户不会因为提前续费而损失时长）
- 已过期：从今天起算
- 月末对齐：1 月 31 日 + 1 个月 → 2 月最后一天，不溢出到下个月
"""
from __future__ import annotations

import calendar
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.core.config import settings

FMT = "%Y-%m-%d %H:%M:%S"
TZ = ZoneInfo(settings.TIMEZONE)


def now() -> datetime:
    return datetime.now(TZ)


def parse_dt(stamp: str | None) -> datetime | None:
    if not stamp:
        return None
    try:
        return datetime.strptime(stamp, FMT).replace(tzinfo=TZ)
    except ValueError:
        return None


def add_months(base: datetime, months: int) -> datetime:
    """按月推进，日号超界时取当月最后一天（1/31 + 1M = 2/28）。"""
    year = base.year + (base.month - 1 + months) // 12
    month = (base.month - 1 + months) % 12 + 1
    day = min(base.day, calendar.monthrange(year, month)[1])
    return base.replace(year=year, month=month, day=day)


def next_end_at(current_end: str | None, months: int, at: datetime | None = None) -> datetime:
    """计算本单生效后的到期时间：有效期未过则顺延，否则从当下起算。"""
    at = at or now()
    current = parse_dt(current_end)
    base = current if current and current > at else at
    return add_months(base, months)


def membership_state(expire_at: str | None, at: datetime | None = None) -> dict:
    at = at or now()
    end = parse_dt(expire_at)
    active = bool(end and end > at)
    return {
        "active": active,
        "expire_at": expire_at if active else None,
        "days_left": max(0, (end - at).days) if active else 0,
    }


def yuan(cents: int) -> str:
    """分 → 元，保留两位小数（协议要求字符串）。"""
    return str((Decimal(cents) / 100).quantize(Decimal("0.01")))
