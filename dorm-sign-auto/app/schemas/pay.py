# -*- coding: utf-8 -*-
"""schemas/pay.py — 支付相关入参"""
from pydantic import BaseModel, Field


class PayCreateIn(BaseModel):
    plan: str = Field(..., description="套餐标识：month / year")
    type: str | None = Field(
        None, description="支付方式：alipay / wxpay；留空走平台收银台")
