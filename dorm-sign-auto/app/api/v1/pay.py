# -*- coding: utf-8 -*-
"""
api/v1/pay.py — 订阅支付（易支付 V2，完全不涉及客户端持有密钥）

流程：
1. POST /api/pay/create        客户端（已登录）下单 → 返回平台支付跳转地址 + 发起形态
2. GET  /api/pay/notify        平台异步通知（GET 参数，RSA 验签）→ 置为已支付并计算到期时间
3. GET  /api/pay/return        支付完成后浏览器回落页（一键跳回 App）
4. GET  /api/pay/status/{no}   客户端轮询；通知丢失时主动查单兜底
5. GET  /api/pay/membership    当前会员状态

关于下单形态（method）：
- 固定用 jump，不用 app/web。
  · app 需要客户端接微信 OpenSDK / 支付宝 SDK 并在商户后台单独开通 APP 支付，
    当前渠道与打包链路都不具备，硬上只会让下单返回无法解析的参数。
  · web 会按 device 自动选「跳转 / 二维码 / 小程序」，手机上有概率退化成二维码，
    比 jump 更差。
  · jump 在 device=mobile 下返回来的是 H5 收银台地址，配合 type=wxpay/alipay
    可直接进对应渠道的 H5 支付，在手机浏览器里就能拉起微信/支付宝完成付款。
- 平台返回的 pay_type（jump/qrcode/scheme/html…）通过 pay_kind 原样透传给客户端，
  客户端据此决定「浏览器打开 / 直接唤起 App / 应用内二维码」。
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.common import fail, ok
from app.core.config import settings
from app.crud.pay_order import pay_order_crud
from app.db.session import get_db
from app.deps import get_current_user
from app.models.pay_order import (
    STATUS_CLOSED,
    STATUS_PAID,
    STATUS_PENDING,
    PayOrder,
)
from app.models.user import User
from app.schemas.pay import PayCreateIn
from app.services import ezfp
from app.services import paywall
from app.services.plans import get_plan, get_plans
from app.services.subscription import (
    FMT,
    TZ,
    membership_state,
    next_end_at,
    now as now_dt,
    parse_dt,
    yuan,
)

router = APIRouter(prefix="/api/pay", tags=["支付"])
logger = logging.getLogger("app.pay")

# 主动查单节流表：out_trade_no → 上次查单时间（单进程 uvicorn，无需跨进程共享）
_last_query_at: dict[str, datetime] = {}


# ---------- 工具 ----------

def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for") or ""
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    real_ip = request.headers.get("x-real-ip")
    if real_ip:
        return real_ip.strip()[:64]
    return (request.client.host if request.client else "")[:64]


def _new_out_trade_no() -> str:
    """DS + 秒级时间 + 4 位随机，长度 20，避免与历史订单碰撞。"""
    return "DS" + now_dt().strftime("%Y%m%d%H%M%S") + f"{random.randint(0, 9999):04d}"


async def _activate(db: AsyncSession, order: PayOrder, trade_no: str | None,
                    raw: dict | None = None) -> PayOrder:
    """把订单置为已支付，并把会员有效期延长到本单结束时间（续费顺延）。"""
    if order.status == STATUS_PAID:
        return order

    now = now_dt()
    current_end = await pay_order_crud.max_end_at(db, order.user_id)
    end_at = next_end_at(current_end, order.plan_months, at=now)

    order.status = STATUS_PAID
    order.paid_at = now.strftime(FMT)
    order.end_at = end_at.strftime(FMT)
    if trade_no:
        order.trade_no = trade_no
    if raw is not None:
        order.notify_raw = json.dumps(raw, ensure_ascii=False)[:4000]
    await pay_order_crud.save(db, order)
    logger.info("订单已支付 %s 用户=%s 到期=%s", order.out_trade_no, order.user_id, order.end_at)
    return order


def _kind_of(pay_info: str | None) -> str:
    """从 pay_info 的形态反推「发起支付类型」。

    平台在 create 时会返回 pay_type，但订单落库只存 pay_info；
    复用未支付订单、或读取历史订单时没有 pay_type 可用，这里按内容推断，
    保证前端拿到的 pay_kind 在两条路径下一致。
    """
    text = (pay_info or "").strip()
    if not text:
        return "jump"
    if text.startswith("<"):
        return "html"
    if text.lower().startswith(("http://", "https://")):
        return "jump"
    if "bizpayurl" in text.lower():
        # 微信扫码支付的二维码内容（weixin://wxpay/bizpayurl?pr=xxx），不能当跳转链接打开
        return "qrcode"
    # scheme 必须带 host 才能被系统唤起（weixin://dl/… 可以，残缺的 weixin:// 不行）
    if re.match(r"^(weixin|alipays|alipay|alipayqr)://[^/?#]", text, re.I):
        return "scheme"
    return "qrcode"


def _payload(order: PayOrder, kind: str | None = None) -> dict:
    return {
        "out_trade_no": order.out_trade_no,
        "trade_no": order.trade_no,
        "plan": order.plan_code,
        "name": order.name,
        "money": yuan(order.amount_cents),
        "status": order.status,
        "pay_url": order.pay_url,
        # 渠道：wxpay / alipay（订单列表展示用）
        "pay_type": order.pay_type,
        # 发起形态：jump / qrcode / scheme / html（决定客户端怎么打开 pay_url）
        "pay_kind": kind or _kind_of(order.pay_url),
        "created_at": order.created_at,
        "paid_at": order.paid_at,
        "end_at": order.end_at,
    }


async def _sync_from_platform(db: AsyncSession, order: PayOrder) -> None:
    """主动查单兜底：异步通知丢失时也能落地（仅在本地仍为待支付时执行）。

    客户端每 2.5 秒轮询一次 /status，若每次都转发查单，一个订单就能打几十次平台接口，
    等同刷接口、极易触发风控。这里按单节流，最短间隔 EZFP_QUERY_MIN_GAP_SECONDS。
    """
    if order.status != STATUS_PENDING:
        return
    created = parse_dt(order.created_at)
    if created and (now_dt() - created) < timedelta(seconds=3):
        return  # 刚下单，平台侧可能还没建单
    now = now_dt()
    gap = max(0, int(settings.EZFP_QUERY_MIN_GAP_SECONDS))
    last = _last_query_at.get(order.out_trade_no)
    if gap and last and (now - last) < timedelta(seconds=gap):
        return
    if len(_last_query_at) > 512:  # 防止长期运行后内存膨胀
        _last_query_at.clear()
    _last_query_at[order.out_trade_no] = now
    try:
        data = await asyncio.to_thread(ezfp.query_payment, out_trade_no=order.out_trade_no)
    except ezfp.EzfpError as e:
        logger.warning("查单失败 %s：%s", order.out_trade_no, e)
        return
    if int(data.get("status", 0)) == 1:
        await _activate(db, order, data.get("trade_no"), data)
        _last_query_at.pop(order.out_trade_no, None)


# ---------- 套餐 ----------

@router.get("/plans", summary="套餐列表（客户端展示用）")
async def plans():
    return ok({"enabled": bool(settings.EZFP_ENABLED), "plans": list(get_plans().values())})


# ---------- 下单 ----------

@router.post("/create", summary="创建支付订单，返回支付跳转地址")
async def create_pay(body: PayCreateIn,
                     request: Request,
                     user: User = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)):
    if not settings.EZFP_ENABLED:
        return fail("支付通道暂未开启", 503)

    plan = get_plan(body.plan)
    if not plan:
        return fail("套餐不存在", 404)

    pay_type = (body.type or "").strip() or None
    if pay_type and pay_type not in {"alipay", "wxpay"}:
        return fail("不支持的支付方式", 400)

    amount_cents = int((Decimal(plan["price"]) * 100).to_integral_value())

    # —— 1) 复用未支付订单：同一用户 + 同一套餐 + 同一支付方式，窗口内直接返回原单。
    #    避免用户连点/返回重进时反复向平台建单（平台侧待支付订单堆积会触发风控）。
    now = now_dt()
    prev = await pay_order_crud.latest_pending(db, user.id)
    if prev is not None:
        prev_at = parse_dt(prev.created_at)
        reuse_sec = max(0, int(settings.EZFP_ORDER_REUSE_SECONDS))
        same = (prev.plan_code == plan["code"] and prev.pay_type == pay_type
                and prev.amount_cents == amount_cents)
        fresh = prev_at is not None and (now - prev_at) <= timedelta(seconds=reuse_sec)
        if same and fresh and prev.pay_url:
            logger.info("复用未支付订单 %s（%s）", prev.out_trade_no, plan["code"])
            return ok(_payload(prev), msg="已复用未支付订单")
        # 不可复用（套餐/支付方式变了、或已超窗口）：本地关掉，保证同一用户最多一条 pending
        await pay_order_crud.close_pending(db, user.id)

    # —— 2) 建单失败退避：只对「刚才建单就失败」的情况拦一下，避免失败后疯狂重试。
    #    正常切换套餐/支付方式（有 pay_url）不受影响，不牺牲可用性。
    gap = max(0, int(settings.EZFP_ORDER_MIN_GAP_SECONDS))
    if gap:
        last = await pay_order_crud.latest(db, user.id, plan_code=plan["code"], pay_type=pay_type)
        failed = last is not None and last.status == STATUS_CLOSED and not last.pay_url
        last_at = parse_dt(last.created_at) if failed else None
        if last_at is not None:
            waited = (now - last_at).total_seconds()
            if waited < gap:
                wait = max(1, int(round(gap - waited)))
                logger.warning("建单过快 user=%s 间隔=%.1fs", user.id, waited)
                return fail(f"操作过于频繁，请 {wait} 秒后再试", 429)

    order = await pay_order_crud.create(
        db,
        out_trade_no=_new_out_trade_no(),
        user_id=user.id,
        plan_code=plan["code"],
        plan_months=plan["months"],
        name=plan["name"],
        amount_cents=amount_cents,
        pay_type=pay_type,
        status=STATUS_PENDING,
        clientip=_client_ip(request),
    )

    try:
        data = await asyncio.to_thread(
            ezfp.create_payment,
            out_trade_no=order.out_trade_no,
            money=yuan(amount_cents),
            name=plan["name"],
            clientip=order.clientip,
            pay_type=pay_type,
            method=(settings.EZFP_METHOD or "jump").strip() or "jump",
            device="mobile",
            param=str(user.id),
        )
    except ezfp.EzfpError as e:
        order.status = STATUS_CLOSED
        await pay_order_crud.save(db, order)
        logger.error("下单失败 %s：%s", order.out_trade_no, e)
        # 上游可能已留下一条废单，尽力关闭，避免平台侧堆积未支付订单
        try:
            await asyncio.to_thread(ezfp.close_payment, out_trade_no=order.out_trade_no)
        except Exception:  # noqa: BLE001 - 清理失败不影响主流程
            pass
        return fail(str(e), 502)

    order.trade_no = data.get("trade_no")
    order.pay_url = data.get("pay_info")
    await pay_order_crud.save(db, order)
    return ok(_payload(order, data.get("pay_type")), msg="下单成功")


# ---------- 异步通知 ----------

async def _notify_params(request: Request) -> dict[str, str]:
    """兼容三种通知投递方式：query string、form-urlencoded、JSON。

    不依赖 python-multipart：缺该依赖时 request.form() 会抛异常，改为手写解析，
    否则真实支付通知会 500 → 平台重试 → 用户付了钱但订单不入账。
    """
    params: dict[str, str] = dict(request.query_params)
    if request.method != "POST":
        return params
    ctype = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    body = await request.body()
    if not body:
        return params
    if ctype == "application/json":
        try:
            data = json.loads(body)
            if isinstance(data, dict):
                params.update({k: str(v) for k, v in data.items()})
        except (ValueError, TypeError):
            logger.warning("异步通知 JSON 解析失败")
        return params
    try:
        form = await request.form()
        params.update({k: str(v) for k, v in form.items()})
    except Exception:  # noqa: BLE001 - 缺 multipart 依赖时走手写解析
        params.update(dict(parse_qsl(body.decode("utf-8", "replace"))))
    return params


@router.api_route("/notify", methods=["GET", "POST"], summary="支付结果异步通知")
async def pay_notify(request: Request, db: AsyncSession = Depends(get_db)):
    params = await _notify_params(request)

    if not ezfp.verify(params):
        logger.warning("异步通知验签失败：%s", {k: v for k, v in params.items() if k != "sign"})
        return PlainTextResponse("fail", status_code=400)

    if str(params.get("pid", "")) != str(settings.EZFP_PID):
        logger.warning("异步通知商户号不符：%s", params.get("pid"))
        return PlainTextResponse("fail", status_code=400)

    out_trade_no = params.get("out_trade_no", "")
    order = await pay_order_crud.get_by_no(db, out_trade_no)
    if order is None:
        logger.warning("异步通知订单不存在：%s", out_trade_no)
        return PlainTextResponse("fail", status_code=404)

    if order.status == STATUS_PAID:
        return PlainTextResponse("success")  # 幂等

    if params.get("trade_status") != "TRADE_SUCCESS":
        logger.warning("异步通知状态非成功 %s：%s", out_trade_no, params.get("trade_status"))
        return PlainTextResponse("success")

    try:
        paid_cents = int((Decimal(str(params.get("money", "0"))) * 100).to_integral_value())
    except (InvalidOperation, ValueError):
        logger.error("异步通知金额非法 %s：%s", out_trade_no, params.get("money"))
        return PlainTextResponse("fail", status_code=400)

    if paid_cents != order.amount_cents:
        logger.error("异步通知金额不符 %s：通知=%s 订单=%s",
                     out_trade_no, params.get("money"), yuan(order.amount_cents))
        return PlainTextResponse("fail", status_code=400)

    await _activate(db, order, params.get("trade_no"), params)
    return PlainTextResponse("success")


# ---------- 浏览器回落页 ----------

@router.get("/return", summary="支付完成后回落页")
async def pay_return(out_trade_no: str = ""):
    order_no = out_trade_no.replace("<", "").replace(">", "")[:64]
    # 支付完成后浏览器停在平台页面，用户容易以为没结束。
    # 这里给一个直连 App 的入口（intent:// 免二次确认，scheme 兜底），
    # 并用 ?no= 把单号带回去，客户端回到前台后自己查单即可。
    scheme_deep = f"{settings.APP_SCHEME}://pay-return?no={order_no}"
    intent_deep = (
        f"intent://pay-return#Intent;scheme={settings.APP_SCHEME};"
        f"package={settings.ANDROID_PACKAGE};S.no={order_no};end"
    )
    html = f"""<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>支付结果</title>
<style>
  *{{box-sizing:border-box}}
  body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
       background:#F5F5F7;font-family:-apple-system,"Noto Sans SC",sans-serif;color:#1A1A1A;
       padding:24px}}
  .card{{background:#fff;border-radius:22px;padding:32px 26px;text-align:center;width:100%;max-width:330px;
        box-shadow:0 12px 32px rgba(0,0,0,.06)}}
  .dot{{width:56px;height:56px;border-radius:50%;background:#BEF22F;margin:0 auto 18px;
       display:flex;align-items:center;justify-content:center}}
  .dot svg{{width:26px;height:26px}}
  h1{{font-size:18px;margin:0 0 10px}}
  p{{font-size:13px;color:#5A5A60;line-height:1.65;margin:0}}
  .btn{{display:block;margin:22px 0 0;padding:15px 0;border-radius:14px;background:#1A1A1A;color:#fff;
       font-size:15px;font-weight:600;text-decoration:none}}
  .btn:active{{opacity:.86}}
  code{{display:block;margin-top:14px;font-size:11px;color:#A8A8B0}}
</style></head>
<body><div class="card">
  <div class="dot"><svg viewBox="0 0 24 24" fill="none">
    <path d="M5 12.5l4.5 4.5L19 7" stroke="#1A1A1A" stroke-width="3.2"
          stroke-linecap="round" stroke-linejoin="round"/></svg></div>
  <h1>支付流程已结束</h1>
  <p>请回到「晚寝签到」查看开通结果。<br>若刚完成付款，返回 App 后会自动刷新。</p>
  <a class="btn" id="back" href="{scheme_deep}">返回 App</a>
  <code>{order_no}</code>
</div>
<script>
  var back = document.getElementById("back");
  function goApp() {{
    try {{ location.href = "{intent_deep}"; }} catch (e) {{}}
    setTimeout(function () {{
      try {{ location.href = "{scheme_deep}"; }} catch (e) {{}}
    }}, 500);
  }}
  back.addEventListener("click", function (e) {{ e.preventDefault(); goApp(); }});
  // 自动回跳：浏览器可能因无用户手势而忽略，失败也不影响下面的按钮。
  setTimeout(goApp, 900);
</script>
</body></html>"""
    return HTMLResponse(html)


# ---------- 客户端轮询与会员状态 ----------

@router.get("/status/{out_trade_no}", summary="查询订单状态（含查单兜底）")
async def pay_status(out_trade_no: str,
                     user: User = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)):
    order = await pay_order_crud.get_by_no(db, out_trade_no)
    if order is None or order.user_id != user.id:
        return fail("订单不存在", 404)
    if order.status == STATUS_PENDING:
        await _sync_from_platform(db, order)
    return ok(_payload(order))


@router.get("/membership", summary="当前会员状态")
async def membership(user: User = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)):
    end_at = await pay_order_crud.max_end_at(db, user.id)
    data = membership_state(end_at)
    # 客户端据此展示「X 天后开始校验」，避免用户以为已经不能用了
    data["paywall"] = paywall.info()
    return ok(data)


@router.get("/paywall", summary="签到校验状态（部署自检用，无用户数据）")
async def paywall_state():
    return ok(paywall.info())


@router.get("/orders", summary="我的订单")
async def my_orders(user: User = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)):
    rows = await pay_order_crud.list_by_user(db, user.id)
    return ok([_payload(o) for o in rows])
