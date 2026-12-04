# -*- coding: utf-8 -*-
"""本地验证 JWT 登出吊销：临时 SQLite，不连线上、不发任何支付请求。

运行：
  C:/Users/Administrator/AppData/Local/Programs/Python/Python312/python qa/test_token_revocation.py
"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "dorm-sign-auto"
sys.path.insert(0, str(ROOT))

_TMP = tempfile.mkdtemp(prefix="dorm-revoke-")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP}/test.db"
os.environ["SECRET_KEY"] = "qa-local-secret-do-not-use-in-prod"
os.environ["DORM_PASSWORD_ENCRYPT_KEY"] = "qa-local-encrypt-do-not-use-in-prod"
os.environ["SCHEDULER_ENABLED"] = "false"

from fastapi.testclient import TestClient  # noqa: E402
from jose import jwt  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.security import create_token  # noqa: E402
from app.crud.user import user_crud  # noqa: E402
from app.db.session import async_session  # noqa: E402
from app.main import app  # noqa: E402


def check(name, cond, detail=""):
    print(("PASS" if cond else "FAIL"), name, detail)
    if not cond:
        raise SystemExit(1)


with TestClient(app) as c:
    r = c.post("/api/auth/register", json={"username": "qa_alice", "password": "abc12345"})
    check("注册 A", r.status_code in (200, 201), r.text[:100])
    r = c.post("/api/auth/register", json={"username": "qa_bob", "password": "abc12345"})
    check("注册 B", r.status_code in (200, 201), r.text[:100])

    la = c.post("/api/auth/login", json={"username": "qa_alice", "password": "abc12345"})
    check("登录 A", la.status_code == 200, la.text[:100])
    ta = la.json()["data"]["token"]
    payload = jwt.decode(ta, settings.SECRET_KEY, algorithms=["HS256"])
    check("新令牌带 jti", bool(payload.get("jti")), str(payload.get("jti")))

    lb = c.post("/api/auth/login", json={"username": "qa_bob", "password": "abc12345"})
    check("登录 B", lb.status_code == 200, lb.text[:100])
    tb = lb.json()["data"]["token"]

    r = c.get("/api/auth/me", headers={"Authorization": f"Bearer {ta}"})
    check("登出前 me=200", r.status_code == 200, str(r.status_code))

    lo = c.post("/api/auth/logout", headers={"Authorization": f"Bearer {ta}"})
    check(
        "登出成功且 revoked=true",
        lo.status_code == 200 and lo.json()["data"]["revoked"] is True,
        lo.text[:100],
    )

    r = c.get("/api/auth/me", headers={"Authorization": f"Bearer {ta}"})
    check("旧令牌立即 401", r.status_code == 401, str(r.status_code))

    r = c.get("/api/auth/me", headers={"Authorization": f"Bearer {tb}"})
    check("用户 B 不受影响", r.status_code == 200, str(r.status_code))

    # 老客户端签发的无 jti 令牌必须继续可用（线上旧版本兼容）
    async def make_legacy():
        from datetime import datetime, timedelta, timezone

        async with async_session() as db:
            u = await user_crud.get_by_username(db, "qa_alice")
            return jwt.encode(
                {
                    "sub": str(u.id),
                    "exp": datetime.now(timezone.utc) + timedelta(days=1),
                    "iat": datetime.now(timezone.utc),
                },
                settings.SECRET_KEY,
                algorithm="HS256",
            )

    legacy = asyncio.run(make_legacy())
    lp = jwt.decode(legacy, settings.SECRET_KEY, algorithms=["HS256"])
    check("构造的旧令牌无 jti", not lp.get("jti"))
    r = c.get("/api/auth/me", headers={"Authorization": f"Bearer {legacy}"})
    check("旧令牌仍可用", r.status_code == 200, str(r.status_code))

    r = c.post("/api/auth/logout", headers={"Authorization": f"Bearer {ta}"})
    check("已吊销令牌再登出=401", r.status_code == 401, str(r.status_code))

print("ALL_PASS")
