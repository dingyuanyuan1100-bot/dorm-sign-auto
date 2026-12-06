# -*- coding: utf-8 -*-
"""services/paywall.py — 签到付费墙

只做一件事：判断「现在是否该校验订阅」，需要时给出拦截信息。

作用面严格限制在签到：
    - 手动「立即签到」  api/v1/schedule.py::run_schedule
    - 自动调度执行      services/scheduler.py::_scan
其他接口（任务增删改、位置库、日志、反馈、支付）都不调用本模块，
所以未订阅用户的日常功能完全不受影响。

时间窗（PAYWALL_START_AT）：
    为空   → 立即校验（默认语义，配置漏写也不会变成永久免费）
    有值   → 到点前一律放行，到点后开始校验。这就是「先上线、缓一天再收费」的实现。
"""
from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.crud.pay_order import pay_order_crud
from app.services.subscription import FMT, TZ, membership_state, now

logger = logging.getLogger("app.paywall")

# 容忍几种常见写法，避免因为少个 T 或补零导致「永远不生效」
_FORMATS = ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d")


def start_at() -> datetime | None:
    """解析生效时间；为空返回 None（= 立即生效）。"""
    raw = (settings.PAYWALL_START_AT or "").strip()
    if not raw:
        return None
    for fmt in _FORMATS:
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=TZ)
        except ValueError:
            continue
    logger.error("PAYWALL_START_AT 格式非法：%r，按「立即生效」处理", raw)
    return None


def enforced(at: datetime | None = None) -> bool:
    """此刻是否应该校验订阅。"""
    if not settings.PAYWALL_ENABLED:
        return False
    at = at or now()
    begin = start_at()
    return begin is None or at >= begin


def info(at: datetime | None = None) -> dict:
    """给客户端与部署自检用的状态快照（不含任何用户数据）。"""
    at = at or now()
    begin = start_at()
    return {
        "enabled": bool(settings.PAYWALL_ENABLED),
        "start_at": begin.strftime(FMT) if begin else None,
        "enforced": enforced(at),
        "seconds_left": max(0, int((begin - at).total_seconds())) if begin and at < begin else 0,
    }


async def membership_of(db: AsyncSession, user_id: int) -> dict:
    """会员状态：唯一来源是已支付订单的最晚 end_at。"""
    end_at = await pay_order_crud.max_end_at(db, user_id)
    return membership_state(end_at)


async def blocked(db: AsyncSession, user_id: int) -> dict | None:
    """需要拦下签到时返回拦截信息，否则返回 None。"""
    if not enforced():
        return None
    state = await membership_of(db, user_id)
    if state["active"]:
        return None
    return {
        "code": "PAYWALL",
        "msg": "晚寝提醒订阅已到期，开通后可继续签到",
        "paywall": info(),
        "membership": state,
    }
