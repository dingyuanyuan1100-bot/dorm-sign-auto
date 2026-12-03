# -*- coding: utf-8 -*-
"""crud/pay_order.py — 支付订单查询"""
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.pay_order import STATUS_CLOSED, STATUS_PAID, STATUS_PENDING, PayOrder

_UNSET: object = object()


class CRUDPayOrder:
    async def create(self, db: AsyncSession, **kwargs) -> PayOrder:
        obj = PayOrder(**kwargs)
        db.add(obj)
        await db.commit()
        await db.refresh(obj)
        return obj

    async def get_by_no(self, db: AsyncSession, out_trade_no: str) -> PayOrder | None:
        res = await db.execute(
            select(PayOrder).where(PayOrder.out_trade_no == out_trade_no)
        )
        return res.scalar_one_or_none()

    async def list_by_user(self, db: AsyncSession, user_id: int, limit: int = 20) -> list[PayOrder]:
        res = await db.execute(
            select(PayOrder)
            .where(PayOrder.user_id == user_id)
            .order_by(PayOrder.id.desc())
            .limit(limit)
        )
        return list(res.scalars().all())

    async def max_end_at(self, db: AsyncSession, user_id: int) -> str | None:
        """该用户已支付订单中的最晚到期时间（会员有效期的唯一来源）。"""
        res = await db.execute(
            select(func.max(PayOrder.end_at)).where(
                PayOrder.user_id == user_id,
                PayOrder.status == STATUS_PAID,
                PayOrder.end_at.is_not(None),
            )
        )
        return res.scalar()

    async def save(self, db: AsyncSession, obj: PayOrder) -> PayOrder:
        db.add(obj)
        await db.commit()
        await db.refresh(obj)
        return obj

    async def latest(
        self,
        db: AsyncSession,
        user_id: int,
        plan_code: str | None = _UNSET,
        pay_type: str | None = _UNSET,
        status: int | None = _UNSET,
    ) -> PayOrder | None:
        """该用户最近一条订单（可按套餐/支付方式/状态过滤），用于复用与限流判断。

        默认 _UNSET = 不过滤；显式传 None 表示「筛选该字段为 NULL 的记录」。
        """
        stmt = select(PayOrder).where(PayOrder.user_id == user_id)
        if plan_code is not _UNSET:
            stmt = stmt.where(PayOrder.plan_code == plan_code)
        if pay_type is not _UNSET:
            stmt = stmt.where(PayOrder.pay_type == pay_type)
        if status is not _UNSET:
            stmt = stmt.where(PayOrder.status == status)
        res = await db.execute(stmt.order_by(PayOrder.id.desc()).limit(1))
        return res.scalar_one_or_none()

    async def latest_pending(
        self,
        db: AsyncSession,
        user_id: int,
        plan_code: str | None = _UNSET,
        pay_type: str | None = _UNSET,
    ) -> PayOrder | None:
        return await self.latest(
            db, user_id, plan_code=plan_code, pay_type=pay_type, status=STATUS_PENDING)

    async def close_pending(self, db: AsyncSession, user_id: int, keep_id: int | None = None) -> int:
        """把该用户其余待支付订单在本地置为已关闭，避免同一用户堆积多条 pending。

        不调用平台关单接口：这些单本就没有付款，平台侧会按其规则自然过期；
        多打一次接口只会增加频次，反而更容易触发风控。
        """
        stmt = update(PayOrder).where(
            PayOrder.user_id == user_id, PayOrder.status == STATUS_PENDING)
        if keep_id is not None:
            stmt = stmt.where(PayOrder.id != keep_id)
        res = await db.execute(stmt.values(status=STATUS_CLOSED))
        await db.commit()
        return res.rowcount or 0


pay_order_crud = CRUDPayOrder()
