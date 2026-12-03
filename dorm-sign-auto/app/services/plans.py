# -*- coding: utf-8 -*-
"""
services/plans.py — 订阅套餐定义

价格是【占位值】，上线前必须在 .env 用 EZFP_PLANS 覆盖为实际定价，例如：
    EZFP_PLANS={"month":{"price":"9.90"},"year":{"price":"68.00","orig_price":"118.80"}}
"""
from __future__ import annotations

import json
import logging
from decimal import Decimal, InvalidOperation

from app.core.config import settings

logger = logging.getLogger("app.plans")

# 默认套餐与设计稿「08 支付 · 开通晚寝提醒」(137:1) 一致：包月 ￥2.00 / 包年 ￥22.00（原价 ￥24.00）。
# 改价仍在 .env 用 EZFP_PLANS 覆盖，例如：
#     EZFP_PLANS={"month":{"price":"9.90"},"year":{"price":"68.00","orig_price":"118.80"}}
DEFAULT_PLANS: dict[str, dict] = {
    "month": {
        "code": "month",
        "name": "晚寝提醒 · 包月",
        "months": 1,
        "price": "2.00",
        "orig_price": "",
        "badge": "",
    },
    "year": {
        "code": "year",
        "name": "晚寝提醒 · 包年",
        "months": 12,
        "price": "22.00",
        "orig_price": "24.00",
        "badge": "推荐",
    },
}


def _money(value: object) -> str:
    """金额统一成两位小数字符串（协议要求，避免浮点误差）。"""
    try:
        return str(Decimal(str(value)).quantize(Decimal("0.01")))
    except (InvalidOperation, ValueError):
        raise ValueError(f"金额格式非法：{value!r}")


def get_plans() -> dict[str, dict]:
    plans = {code: dict(p) for code, p in DEFAULT_PLANS.items()}
    raw = (settings.EZFP_PLANS or "").strip()
    if raw:
        try:
            override = json.loads(raw)
            if isinstance(override, dict):
                for code, patch in override.items():
                    if code in plans and isinstance(patch, dict):
                        plans[code].update(patch)
                    elif isinstance(patch, dict):
                        plans[code] = dict(patch, code=code)
        except ValueError as e:
            logger.error("EZFP_PLANS 解析失败，沿用默认套餐：%s", e)
    for plan in plans.values():
        plan["price"] = _money(plan["price"])
        if plan.get("orig_price"):
            plan["orig_price"] = _money(plan["orig_price"])
        plan["months"] = int(plan["months"])
    return plans


def get_plan(code: str) -> dict | None:
    return get_plans().get(code)
