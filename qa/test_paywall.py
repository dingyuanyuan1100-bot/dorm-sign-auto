# -*- coding: utf-8 -*-
"""本地验证「签到付费墙 + 到点强制更新」：临时 SQLite，不连线上、不打晚寝上游。

运行：
  C:/Users/Administrator/AppData/Local/Programs/Python/Python312/python qa/test_paywall.py
"""
import asyncio
import json
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "dorm-sign-auto"
sys.path.insert(0, str(ROOT))

_TMP = tempfile.mkdtemp(prefix="dorm-paywall-")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP}/test.db"
os.environ["SECRET_KEY"] = "qa-local-secret-do-not-use-in-prod"
os.environ["DORM_PASSWORD_ENCRYPT_KEY"] = "qa-local-encrypt-do-not-use-in-prod"
os.environ["SCHEDULER_ENABLED"] = "false"
os.environ["PAYWALL_ENABLED"] = "true"
os.environ["PAYWALL_START_AT"] = ""
os.environ["FORCE_UPDATE_AT"] = ""

from fastapi.testclient import TestClient  # noqa: E402

import app.api.v1.schedule as schedule_api  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.db.session import async_session  # noqa: E402
from app.main import app  # noqa: E402
from app.models.dorm_account import DormAccount  # noqa: E402
from app.models.pay_order import PayOrder  # noqa: E402
from app.services import force_update, paywall  # noqa: E402
from app.services.scheduler import SignScheduler  # noqa: E402
from app.services.subscription import FMT, now  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("PASS" if cond else "FAIL"), name, detail)
    if not cond:
        FAILS.append(name)


class FakeSched:
    """替身调度器：绝不触达晚寝上游。"""

    def __init__(self):
        self.calls = []

    async def run_now(self, sid, user_id):
        self.calls.append(sid)
        return {"success": True, "msg": "已触发执行，结果请稍后查看日志"}

    async def recompute(self, sid):
        return None


fake = FakeSched()
schedule_api.get_scheduler = lambda: fake


async def seed_account(user_id, student_id="2024001"):
    async with async_session() as db:
        acc = DormAccount(user_id=user_id, student_id=student_id, enc_password="dummy")
        db.add(acc)
        await db.commit()
        await db.refresh(acc)
        return acc.id


async def seed_schedule(user_id, acc_id, sign_time, mode="daily"):
    from app.crud.schedule import schedule_crud

    async with async_session() as db:
        s = await schedule_crud.create_schedule(
            db, user_id, acc_id, mode, sign_time, None, "qa", None)
        return s.id


async def seed_paid_order(user_id, days=30):
    async with async_session() as db:
        end = (now() + timedelta(days=days)).strftime(FMT)
        db.add(PayOrder(user_id=user_id, out_trade_no=f"QA{user_id}{days}",
                        plan_code="month", plan_months=1, name="晚寝提醒 · 包月",
                        amount_cents=200, status=1, end_at=end))
        await db.commit()
        return end


def login(c, name):
    c.post("/api/auth/register", json={"username": name, "password": "abc12345"})
    r = c.post("/api/auth/login", json={"username": name, "password": "abc12345"})
    token = r.json()["data"]["token"]
    me = c.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    return token, me.json()["data"]["id"]


with TestClient(app) as c:
    # ---------- 1. 时间窗语义 ----------
    settings.PAYWALL_ENABLED = True
    settings.PAYWALL_START_AT = ""
    check("空时间 = 立即生效", paywall.enforced() is True)
    check("空时间时 start_at 为 None", paywall.info()["start_at"] is None)

    future = (now() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S")
    settings.PAYWALL_START_AT = future
    check("未到点 = 不校验", paywall.enforced() is False)
    info = paywall.info()
    check("未到点返回倒计时", info["seconds_left"] > 86000, str(info["seconds_left"]))

    r = c.get("/api/pay/paywall")
    check("状态接口可匿名读", r.status_code == 200, str(r.status_code))
    check("状态接口 enforced=false", r.json()["data"]["enforced"] is False, r.text[:120])

    past = (now() - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%S")

    # ---------- 2. 缓冲期内：签到照常 ----------
    ta, uid_a = login(c, "qa_wall_a")
    acc_a = asyncio.run(seed_account(uid_a))
    sid_a = asyncio.run(seed_schedule(uid_a, acc_a, "07:30"))
    h = {"Authorization": f"Bearer {ta}"}

    settings.PAYWALL_START_AT = future
    before = len(fake.calls)
    r = c.post(f"/api/schedules/{sid_a}/run", headers=h)
    check("缓冲期内立即签到放行", r.status_code == 200 and r.json()["success"] is True, r.text[:160])
    check("缓冲期内确实执行了", len(fake.calls) == before + 1)

    # ---------- 3. 到点后：未订阅被拦 ----------
    settings.PAYWALL_START_AT = past
    before = len(fake.calls)
    r = c.post(f"/api/schedules/{sid_a}/run", headers=h)
    body = r.json()
    check("到点后立即签到 402", r.status_code == 402, str(r.status_code))
    check("拦截码为 PAYWALL", body.get("data", {}).get("code") == "PAYWALL", r.text[:160])
    check("拦截文案提到订阅", "订阅" in body.get("msg", ""), body.get("msg", ""))
    check("被拦时未触达执行", len(fake.calls) == before)

    # ---------- 4. 其他功能不受影响 ----------
    check("任务列表照常", c.get("/api/schedules", headers=h).status_code == 200)
    check("日志照常", c.get("/api/logs", headers=h).status_code == 200)
    check("会员状态照常", c.get("/api/pay/membership", headers=h).status_code == 200)
    r = c.post("/api/locations", headers=h,
               json={"name": "QA 位置", "lat": "31.68", "lng": "118.5"})
    check("新增位置照常", r.status_code in (200, 201), r.text[:120])
    r = c.post("/api/feedback", headers=h, json={"type": "体验建议", "content": "这是一条测试反馈内容", "images": []})
    check("提交反馈照常", r.status_code in (200, 201), r.text[:120])
    r = c.post("/api/schedules", headers=h,
               json={"mode": "daily", "sign_time": "08:00", "remark": "qa"})
    check("新建任务照常", r.status_code in (200, 201), r.text[:160])

    # ---------- 5. 有订阅：放行 ----------
    asyncio.run(seed_paid_order(uid_a))
    before = len(fake.calls)
    r = c.post(f"/api/schedules/{sid_a}/run", headers=h)
    check("有效订阅放行", r.status_code == 200 and r.json()["success"] is True, r.text[:160])
    check("有效订阅确实执行", len(fake.calls) == before + 1)

    # ---------- 6. 自动调度：到期不执行、只记一次 ----------
    tb, uid_b = login(c, "qa_wall_b")
    acc_b = asyncio.run(seed_account(uid_b, "2024002"))
    due = (now() - timedelta(minutes=5)).strftime("%H:%M")
    sid_b = asyncio.run(seed_schedule(uid_b, acc_b, due))

    sched = SignScheduler(client=None, scan_interval=20)
    executed = []

    async def fake_exec(s, trigger):
        executed.append(s["id"])

    sched._execute_wrapper = fake_exec
    asyncio.run(sched._scan())
    check("到期用户自动签到被跳过", sid_b not in executed, str(executed))

    async def read_logs():
        from sqlalchemy import select

        from app.models.sign_log import SignLog
        async with async_session() as db:
            res = await db.execute(select(SignLog).where(SignLog.user_id == uid_b))
            return [(x.msg, x.detail) for x in res.scalars().all()]

    logs = asyncio.run(read_logs())
    check("跳过时写了说明日志", any("订阅已到期" in m for m, _ in logs), str(logs))
    asyncio.run(sched._scan())
    logs2 = asyncio.run(read_logs())
    check("同一天不重复记录", len(logs2) == len(logs), f"{len(logs)} -> {len(logs2)}")

    # 有订阅的用户自动签到正常触发
    tc, uid_c = login(c, "qa_wall_c")
    acc_c = asyncio.run(seed_account(uid_c, "2024003"))
    asyncio.run(seed_schedule(uid_c, acc_c, due))
    asyncio.run(seed_paid_order(uid_c, days=10))
    executed.clear()
    asyncio.run(sched._scan())
    for _ in range(20):
        if executed:
            break
        import time
        time.sleep(0.05)
    check("有订阅用户自动签到正常", len(executed) == 1, str(executed))

    # ---------- 7. 关闭开关：完全不拦 ----------
    settings.PAYWALL_ENABLED = False
    before = len(fake.calls)
    r = c.post(f"/api/schedules/{sid_b}/run", headers={"Authorization": f"Bearer {tb}"})
    check("开关关闭时放行", r.status_code == 200, str(r.status_code))
    settings.PAYWALL_ENABLED = True

    # ---------- 8. 强制更新：到点翻转 ----------
    manifest = Path(_TMP) / "version.json"
    manifest.write_text(json.dumps({
        "version": "2.0.25", "versionCode": 70, "force": False,
        "url": "https://example.test/x.apk", "notes": ["a"],
    }, ensure_ascii=False), encoding="utf-8")
    settings.UPDATE_MANIFEST_PATH = str(manifest)

    settings.FORCE_UPDATE_AT = (now() + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%S")
    check("未到点不翻转", force_update.apply_once() is False)
    check("未到点 force 仍为 false",
          json.loads(manifest.read_text(encoding="utf-8"))["force"] is False)

    settings.FORCE_UPDATE_AT = (now() - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%S")
    check("到点翻转成功", force_update.apply_once() is True)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    check("force 已置 true", data["force"] is True)
    check("其余字段未被改动", data["versionCode"] == 70 and data["version"] == "2.0.25")
    check("留下了备份", (Path(str(manifest)) ).with_suffix(".json.bak").exists())
    check("重复执行幂等", force_update.apply_once() is True)

    settings.FORCE_UPDATE_AT = ""
    check("未配置时间则不启用", force_update.apply_once() is False)

if FAILS:
    print("\nHAS_FAILURE", len(FAILS), FAILS)
    sys.exit(1)
print("\nALL_PASS")
