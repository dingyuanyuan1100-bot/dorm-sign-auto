# -*- coding: utf-8 -*-
"""
models/pay_order.py — 支付订单（易支付 V2）

字段约定：
- amount_cents 用整数存分，避免浮点误差；展示时再除 100
- status：0 待支付 / 1 已支付 / 2 已关闭 / 3 已退款
- end_at：本单生效后的会员到期时间（已支付才有）
"""
from sqlalchemy import Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import BaseModel

STATUS_PENDING = 0
STATUS_PAID = 1
STATUS_CLOSED = 2
STATUS_REFUNDED = 3


class PayOrder(BaseModel):
    __tablename__ = "pay_orders"

    out_trade_no: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False, comment="商户订单号")
    trade_no: Mapped[str | None] = mapped_column(
        String(64), index=True, nullable=True, comment="平台订单号")
    user_id: Mapped[int] = mapped_column(
        Integer, index=True, nullable=False, comment="下单用户 id")
    plan_code: Mapped[str] = mapped_column(String(16), nullable=False, comment="套餐标识")
    plan_months: Mapped[int] = mapped_column(Integer, nullable=False, default=1, comment="时长(月)")
    name: Mapped[str] = mapped_column(String(128), nullable=False, comment="商品名称")
    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False, comment="金额(分)")
    pay_type: Mapped[str | None] = mapped_column(String(16), nullable=True, comment="支付方式")
    status: Mapped[int] = mapped_column(
        Integer, nullable=False, default=STATUS_PENDING, index=True, comment="0待支付 1已支付 2关闭 3退款")
    clientip: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="下单 IP")
    pay_url: Mapped[str | None] = mapped_column(Text, nullable=True, comment="支付跳转地址")
    notify_raw: Mapped[str | None] = mapped_column(Text, nullable=True, comment="异步通知原文")
    paid_at: Mapped[str | None] = mapped_column(String(19), nullable=True, comment="支付时间")
    end_at: Mapped[str | None] = mapped_column(String(19), nullable=True, comment="会员到期时间")
