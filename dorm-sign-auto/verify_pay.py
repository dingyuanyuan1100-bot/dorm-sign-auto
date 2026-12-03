# -*- coding: utf-8 -*-
"""
verify_pay.py — 支付模块自测（离线：不触网、不产生真实交易）

A. 会员期计算（services/subscription.py 纯函数）
B. 签名协议（services/ezfp.py，用真实商户私钥）
C. 接口链路（下单 → 异步通知 → 会员状态 → 查单兜底）

说明：本机缺 argon2/werkzeug 与内网 pip 源，测试用轻量替身注入，
      被测代码路径与线上一致；平台侧签名因没有平台私钥，用 patch 模拟"平台已签过"。
"""
import asyncio
import base64
import json
import os
import sys
import types
from datetime import datetime, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{(BASE / 'data' / 'verify_pay.db').as_posix()}"
os.environ["SCHEDULER_ENABLED"] = "false"
os.environ["EZFP_ENABLED"] = "false"

(BASE / "data").mkdir(exist_ok=True)
DB = BASE / "data" / "verify_pay.db"
for suffix in ("", "-wal", "-shm"):
    p = Path(str(DB) + suffix)
    if p.exists():
        p.unlink()

sys.path.insert(0, str(BASE))


# ---------------- 本机缺失依赖的替身 ----------------

def _install_stubs() -> None:
    try:
        import argon2  # noqa: F401
    except ImportError:
        mod = types.ModuleType("argon2")
        exc = types.ModuleType("argon2.exceptions")

        class VerificationError(Exception):
            pass

        class PasswordHasher:
            def hash(self, password: str) -> str:
                return "argon2$" + password

            def verify(self, hashed: str, password: str) -> bool:
                return hashed == "argon2$" + password

        mod.PasswordHasher = PasswordHasher
        exc.VerificationError = VerificationError
        mod.exceptions = exc
        sys.modules["argon2"] = mod
        sys.modules["argon2.exceptions"] = exc

    try:
        import werkzeug.security  # noqa: F401
    except ImportError:
        pkg = types.ModuleType("werkzeug")
        sec = types.ModuleType("werkzeug.security")
        sec.check_password_hash = lambda hashed, password: hashed == password
        pkg.security = sec
        sys.modules["werkzeug"] = pkg
        sys.modules["werkzeug.security"] = sec


_install_stubs()

import httpx  # noqa: E402
from cryptography.hazmat.primitives import hashes  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import padding  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.security import create_token, hash_password  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import async_session, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services import ezfp, subscription  # noqa: E402

OUT: list[str] = []
PASS = FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        OUT.append(f"  [OK]   {name} {detail}")
    else:
        FAIL += 1
        OUT.append(f"  [FAIL] {name} {detail}")


# ---------------- A. 会员期计算 ----------------

def test_subscription() -> None:
    at = datetime(2026, 3, 15, 10, 0, 0, tzinfo=subscription.TZ)

    check("1/31 + 1 月 → 2/28（不溢出）",
          subscription.add_months(datetime(2026, 1, 31, tzinfo=subscription.TZ), 1).date().isoformat()
          == "2026-02-28")
    check("12/31 + 12 月 → 次年 12/31",
          subscription.add_months(datetime(2026, 12, 31, tzinfo=subscription.TZ), 12).date().isoformat()
          == "2027-12-31")

    first = subscription.next_end_at(None, 1, at=at)
    check("首次开通从当下起算", first.date().isoformat() == "2026-04-15", first.isoformat())

    renew = subscription.next_end_at("2026-06-01 00:00:00", 12, at=at)
    check("续费从原到期日顺延（不打折）", renew.date().isoformat() == "2027-06-01", renew.isoformat())

    expired = subscription.next_end_at("2026-01-01 00:00:00", 1, at=at)
    check("已过期则从当下重算", expired.date().isoformat() == "2026-04-15", expired.isoformat())

    state = subscription.membership_state("2026-04-14 10:00:00", at=at)
    check("有效会员天数正确", state["active"] and state["days_left"] == 30, json.dumps(state, default=str))

    state = subscription.membership_state("2026-01-01 10:00:00", at=at)
    check("过期会员 active=false", state["active"] is False and state["days_left"] == 0)

    check("金额 200 分 → 2.00", subscription.yuan(200) == "2.00", subscription.yuan(200))
    check("金额 2200 分 → 22.00", subscription.yuan(2200) == "22.00", subscription.yuan(2200))
    check("金额 5 分 → 0.05", subscription.yuan(5) == "0.05", subscription.yuan(5))


# ---------------- B. 签名协议 ----------------

def test_crypto() -> None:
    params = {
        "pid": "9103",
        "method": "jump",
        "out_trade_no": "DS20261203210000001",
        "money": "9.90",
        "name": "晚寝提醒 · 包月",
        "notify_url": settings.EZFP_NOTIFY_URL,
        "timestamp": "1798900000",
        "sign_type": "RSA",
        "empty": "",
        "none_field": None,
    }
    raw = ezfp.build_sign_string(params)
    keys = [seg.split("=", 1)[0] for seg in raw.split("&")]
    check("待签名串按 key ASCII 升序", keys == sorted(keys), "&".join(keys))
    check("剔除 sign_type / 空值 / None",
          "sign_type" not in raw and "empty=" not in raw and "None" not in raw)

    sig = ezfp.sign(params)
    merchant_pub = ezfp._private_key().public_key()
    try:
        merchant_pub.verify(base64.b64decode(sig), raw.encode(), padding.PKCS1v15(), hashes.SHA256())
        ok_sig = True
    except Exception:  # noqa: BLE001
        ok_sig = False
    check("商户私钥签名可被配对公司验签", ok_sig, f"sign={sig[:20]}…")

    tampered = ezfp.build_sign_string(dict(params, money="0.01"))
    try:
        merchant_pub.verify(base64.b64decode(sig), tampered.encode(), padding.PKCS1v15(), hashes.SHA256())
        tamper_rejected = False
    except Exception:  # noqa: BLE001
        tamper_rejected = True
    check("篡改金额后验签失败", tamper_rejected)

    check("回环 IP 不下发（网关会报系统异常）", ezfp._public_ip("127.0.0.1") is None)
    check("内网 IP 不下发", ezfp._public_ip("192.168.1.9") is None and ezfp._public_ip("10.0.0.2") is None)
    check("公网 IP 原样下发", ezfp._public_ip("175.24.230.58") == "175.24.230.58")

    check("平台公钥可加载", ezfp._platform_public_key() is not None)
    check("缺 sign 时 verify 返回 False", ezfp.verify({"pid": "9103"}) is False)
    check("非法 sign 时 verify 返回 False", ezfp.verify(dict(params, sign="!!!!")) is False)

    pem = ("-----BEGIN PRIVATE KEY-----\n"
           + settings.EZFP_PRIVATE_KEY + "\n-----END PRIVATE KEY-----\n")
    check("已带 PEM 头的私钥可解析", ezfp._to_pem(pem, "private").startswith(b"-----BEGIN PRIVATE KEY-----"))

    # 下单报文拼装（不触网：替换 _post）
    captured = {}

    def fake_post(path, payload, **kwargs):
        captured["path"] = path
        captured["payload"] = dict(payload)
        return {"code": 0, "trade_no": "T1", "pay_type": "jump", "pay_info": "https://pay"}

    original_post = ezfp._post
    ezfp._post = fake_post
    try:
        ezfp.create_payment(out_trade_no="DS1", money="2.00", name="晚寝提醒 · 包月",
                            clientip="1.2.3.4", pay_type="alipay")
        p = captured["payload"]
        check("下单路径 /api/pay/create", captured["path"] == "/api/pay/create", str(captured["path"]))
        check("请求带 notify_url / return_url",
              p.get("notify_url") == settings.EZFP_NOTIFY_URL
              and p.get("return_url") == settings.EZFP_RETURN_URL)
        check("请求带 clientip", p.get("clientip") == "1.2.3.4", str(p.get("clientip")))

        def reject(path, payload, **kwargs):
            return {"code": 1, "msg": "商户余额不足"}

        ezfp._post = reject
        try:
            ezfp.create_payment(out_trade_no="DS2", money="2.00", name="x")
            raised = False
        except ezfp.EzfpError as e:
            raised = "商户余额不足" in str(e)
        check("网关返回 code!=0 时抛 EzfpError", raised)
    finally:
        ezfp._post = original_post

    # 实际发出去的表单：商户号 / 时间戳 / 签名 是否补齐
    sent = {}

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"code": 0, "trade_no": "T9", "pay_type": "jump", "pay_info": "https://pay"}

    original_http = ezfp.requests.post
    ezfp.requests.post = lambda url, data=None, timeout=None: (
        sent.update(url=url, data=dict(data or {})), _Resp())[1]
    try:
        ezfp.create_payment(out_trade_no="DS3", money="2.00", name="x", pay_type="alipay")
        form = sent["data"]
        check("表单补齐 pid / timestamp / sign_type / sign",
              form.get("pid") == settings.EZFP_PID and form.get("sign_type") == "RSA"
              and form.get("timestamp", "").isdigit() and bool(form.get("sign")))
        check("请求地址 = 网关 + /api/pay/create",
              sent["url"] == settings.EZFP_GATEWAY.rstrip("/") + "/api/pay/create", sent["url"])
    finally:
        ezfp.requests.post = original_http


# ---------------- C. 接口链路 ----------------

async def seed_user() -> tuple[int, str]:
    hashed = await hash_password("Payer#2026")
    async with async_session() as db:
        user = User(username="payer", password_hash=hashed)
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user.id, create_token({"sub": str(user.id)})


async def test_api() -> None:
    await init_db(Base)  # ASGITransport 不触发 lifespan，手动建表
    user_id, token = await seed_user()
    headers = {"Authorization": f"Bearer {token}"}
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get("/api/pay/plans")
        data = r.json()["data"]
        check("套餐接口返回 month/year",
              [p["code"] for p in data["plans"]] == ["month", "year"] and r.status_code == 200)
        check("未开启通道时 enabled=false", data["enabled"] is False)

        r = await client.post("/api/pay/create", json={"plan": "month"}, headers=headers)
        check("通道未开启下单返回 503", r.status_code == 503, r.text[:60])

        settings.EZFP_ENABLED = True
        seen = {}
        made: list[dict] = []

        def fake_create(**kwargs):
            seen.update(kwargs)
            made.append(kwargs)
            return {"code": 0, "trade_no": "PLAT20261203001",
                    "pay_type": "jump", "pay_info": "https://www.ezfp.cn/pay/xxx"}

        original_create, original_query, original_verify = (
            ezfp.create_payment, ezfp.query_payment, ezfp.verify)
        ezfp.create_payment = fake_create

        r = await client.post("/api/pay/create", json={"plan": "month", "type": "alipay"}, headers=headers)
        body = r.json()
        order_no = body["data"]["out_trade_no"]
        check("下单成功且为待支付", r.status_code == 200 and body["data"]["status"] == 0, body.get("msg", ""))
        check("下单金额 2.00", body["data"]["money"] == "2.00", body["data"]["money"])
        check("下单透传 method=jump / device=mobile / 金额",
              seen.get("method") == "jump" and seen.get("device") == "mobile"
              and seen.get("money") == "2.00" and seen.get("pay_type") == "alipay")
        check("返回支付跳转地址", body["data"]["pay_url"] == "https://www.ezfp.cn/pay/xxx")
        check("订单号格式 DS + 时间 + 4 位", order_no.startswith("DS") and len(order_no) == 20, order_no)

        # 连点/返回重进：同一套餐+同一支付方式，窗口内复用原单，不再向平台建单
        r = await client.post("/api/pay/create", json={"plan": "month", "type": "alipay"}, headers=headers)
        again = r.json()
        check("重复下单复用未支付订单（单号不变）",
              r.status_code == 200 and again["data"]["out_trade_no"] == order_no
              and again.get("msg") == "已复用未支付订单", again.get("msg", ""))
        check("复用不再请求平台建单", len(made) == 1, f"{len(made)} 次")

        # 换支付方式：不复用，但也不该被限流拦下
        r = await client.post("/api/pay/create", json={"plan": "month", "type": "wxpay"}, headers=headers)
        other = r.json()["data"]["out_trade_no"]
        check("换支付方式不复用旧单", r.status_code == 200 and other != order_no, r.text[:60])
        check("换支付方式后旧待支付单被本地关闭",
              (await client.get(f"/api/pay/status/{order_no}", headers=headers)).json()["data"]["status"] == 2)
        # 回到 alipay：原单已关闭，允许重新建单（不受退避影响）
        r = await client.post("/api/pay/create", json={"plan": "month", "type": "alipay"}, headers=headers)
        order_no = r.json()["data"]["out_trade_no"]
        check("关闭后重开可建新单", r.status_code == 200, r.text[:60])
        check("同一用户最多保留一条待支付单",
              (await client.get(f"/api/pay/status/{other}", headers=headers)).json()["data"]["status"] == 2)

        r = await client.post("/api/pay/create", json={"plan": "month", "type": "paypal"}, headers=headers)
        check("拒绝白名单外支付方式", r.status_code == 400, r.text[:60])
        r = await client.post("/api/pay/create", json={"plan": "forever"}, headers=headers)
        check("未知套餐返回 404", r.status_code == 404, r.text[:60])

        notify = {
            "pid": str(settings.EZFP_PID), "trade_no": "PLAT20261203001",
            "out_trade_no": order_no, "type": "alipay", "trade_status": "TRADE_SUCCESS",
            "money": "2.00", "timestamp": "1798900000", "sign": "AAAA", "sign_type": "RSA",
        }
        r = await client.get("/api/pay/notify", params=notify)
        check("伪造签名被拒（400 fail）", r.status_code == 400 and r.text == "fail", r.text)

        ezfp.verify = lambda p: True
        r = await client.get("/api/pay/notify", params=dict(notify, money="0.01"))
        check("金额不符被拒（400 fail）", r.status_code == 400 and r.text == "fail", r.text)
        r = await client.get("/api/pay/notify", params=dict(notify, pid="1000"))
        check("商户号不符被拒（400 fail）", r.status_code == 400 and r.text == "fail", r.text)
        r = await client.get("/api/pay/notify", params=dict(notify, out_trade_no="DS_NOT_EXIST"))
        check("订单不存在返回 fail", r.status_code == 404 and r.text == "fail", r.text)
        r = await client.get("/api/pay/notify", params=dict(notify, trade_status="WAIT"))
        check("非成功状态不置为已支付", r.text == "success"
              and (await client.get(f"/api/pay/status/{order_no}", headers=headers)).json()["data"]["status"] == 0)

        r = await client.get("/api/pay/notify", params=notify)
        check("正常通知返回 success", r.status_code == 200 and r.text == "success", r.text)

        paid = (await client.get(f"/api/pay/status/{order_no}", headers=headers)).json()["data"]
        check("订单置为已支付", paid["status"] == 1, str(paid["status"]))
        now = subscription.now()
        end = subscription.parse_dt(paid["end_at"])
        check("到期时间 ≈ 1 个月后", 27 <= (end - now).days <= 32, f"{(end - now).days} 天")

        r = await client.get("/api/pay/notify", params=notify)
        again = (await client.get(f"/api/pay/status/{order_no}", headers=headers)).json()["data"]
        check("重复通知幂等（到期时间不变）", again["end_at"] == paid["end_at"], again["end_at"])

        member = (await client.get("/api/pay/membership", headers=headers)).json()["data"]
        check("会员状态有效", member["active"] and member["days_left"] >= 27, json.dumps(member))

        r = await client.post("/api/pay/create", json={"plan": "year"}, headers=headers)
        order2 = r.json()["data"]["out_trade_no"]
        check("包年金额 22.00", r.json()["data"]["money"] == "22.00", r.json()["data"]["money"])
        await client.get("/api/pay/notify", params=dict(
            notify, out_trade_no=order2, money="22.00", trade_no="PLAT20261203002"))
        after = subscription.parse_dt(
            (await client.get("/api/pay/membership", headers=headers)).json()["data"]["expire_at"])
        check("包年从原到期日顺延（≈13 个月）", 390 <= (after - now).days <= 400, f"{(after - now).days} 天")

        r = await client.get(f"/api/pay/status/{order_no}")
        check("未登录查订单返回 401", r.status_code == 401, str(r.status_code))

        r = await client.post("/api/pay/create", json={"plan": "month"}, headers=headers)
        order3 = r.json()["data"]["out_trade_no"]
        ezfp.query_payment = lambda **kw: {"code": 0, "status": 1, "trade_no": "PLAT20261203003",
                                           "out_trade_no": kw["out_trade_no"], "money": "2.00"}
        async with async_session() as db:
            from sqlalchemy import text
            await db.execute(text("UPDATE pay_orders SET created_at = :t WHERE out_trade_no = :n"),
                             {"t": (now - timedelta(seconds=30)).strftime(subscription.FMT), "n": order3})
            await db.commit()
        r = await client.get(f"/api/pay/status/{order3}", headers=headers)
        check("通知丢失时查单兜底入账", r.json()["data"]["status"] == 1, str(r.json()["data"]["status"]))

        r = await client.get("/api/pay/orders", headers=headers)
        check("订单列表返回 5 条", len(r.json()["data"]) == 5, str(len(r.json()["data"])))

        # ---- 复用窗口过期：建新单，旧单本地关闭 ----
        r = await client.post("/api/pay/create", json={"plan": "month", "type": "wxpay"}, headers=headers)
        stale_no = r.json()["data"]["out_trade_no"]
        async with async_session() as db:
            from sqlalchemy import text
            await db.execute(text("UPDATE pay_orders SET created_at = :t WHERE out_trade_no = :n"),
                             {"t": (now - timedelta(hours=2)).strftime(subscription.FMT), "n": stale_no})
            await db.commit()
        before = len(made)
        r = await client.post("/api/pay/create", json={"plan": "month", "type": "wxpay"}, headers=headers)
        fresh_no = r.json()["data"]["out_trade_no"]
        check("超出复用窗口后新建订单", r.status_code == 200 and fresh_no != stale_no, r.text[:60])
        check("超窗旧单被本地关闭",
              (await client.get(f"/api/pay/status/{stale_no}", headers=headers)).json()["data"]["status"] == 2)
        check("超窗后确实又请求了一次平台", len(made) == before + 1, f"{len(made) - before} 次")

        # ---- 查单节流：轮询不能每次都打到平台 ----
        queries: list[str] = []

        def counting_query(**kw):
            queries.append(kw["out_trade_no"])
            return {"code": 0, "status": 0, "out_trade_no": kw["out_trade_no"], "money": "2.00"}

        ezfp.query_payment = counting_query
        async with async_session() as db:
            from sqlalchemy import text
            await db.execute(text("UPDATE pay_orders SET created_at = :t WHERE out_trade_no = :n"),
                             {"t": (now - timedelta(seconds=30)).strftime(subscription.FMT), "n": fresh_no})
            await db.commit()
        for _ in range(5):
            await client.get(f"/api/pay/status/{fresh_no}", headers=headers)
        check("5 次轮询只查单 1 次（节流生效）", len(queries) == 1, f"{len(queries)} 次")

        # ---- 建单失败退避：失败后立刻重试被 429 拦下 ----
        def boom(**kwargs):
            raise ezfp.EzfpError("平台返回错误（模拟）")

        original_close = ezfp.close_payment
        ezfp.create_payment = boom
        ezfp.close_payment = lambda **kw: True
        r = await client.post("/api/pay/create", json={"plan": "year", "type": "wxpay"}, headers=headers)
        check("建单失败返回 502", r.status_code == 502, r.text[:60])
        r = await client.post("/api/pay/create", json={"plan": "year", "type": "wxpay"}, headers=headers)
        check("失败后立刻重试被 429 拦下", r.status_code == 429, r.text[:80])
        ezfp.create_payment = fake_create
        ezfp.close_payment = original_close

        r = await client.get("/api/pay/return", params={"out_trade_no": order_no})
        check("回落页返回 HTML", r.status_code == 200 and "返回" in r.text)

        ezfp.create_payment, ezfp.query_payment, ezfp.verify = (
            original_create, original_query, original_verify)


if __name__ == "__main__":
    test_subscription()
    test_crypto()
    asyncio.run(test_api())
    print("\n".join(OUT))
    print(f"\n结果：{PASS} 通过 / {FAIL} 失败")
    sys.exit(1 if FAIL else 0)
