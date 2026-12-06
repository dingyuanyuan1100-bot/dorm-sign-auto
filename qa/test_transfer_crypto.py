# -*- coding: utf-8 -*-
"""传输层信封加密验证：WebCrypto 生成信封 → Python 私钥解开。

覆盖：
  1. 跨语言兼容（node WebCrypto AES-GCM + RSA-OAEP → cryptography）
  2. 篡改检测（改密文 / 改 iv / 改包裹密钥 必须失败）
  3. 错误密钥（另一对 RSA 生成的信封必须失败）
  4. 明文请求兼容（老客户端不受影响）
  5. TestClient 端到端：加密登录成功、篡改被拒 400

不连线上、不发支付请求。
"""
import asyncio
import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "dorm-sign-auto"
PROJ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_TMP = tempfile.mkdtemp(prefix="dorm-crypto-")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP}/test.db"
os.environ["SECRET_KEY"] = "qa-local-secret-do-not-use-in-prod"
os.environ["DORM_PASSWORD_ENCRYPT_KEY"] = "qa-local-encrypt-do-not-use-in-prod"
os.environ["SCHEDULER_ENABLED"] = "false"
os.environ["TRANSFER_ENCRYPT_ENABLED"] = "true"

from fastapi.testclient import TestClient  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.transfer_crypto import (  # noqa: E402
    DecryptError,
    decrypt_envelope,
    public_key_b64,
    public_key_fingerprint,
)
from app.main import app  # noqa: E402

NODE = "node"
MAKER = PROJ / "qa" / "make_envelope.mjs"

passed = 0
failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"PASS {name}")
    else:
        failed += 1
        print(f"FAIL {name} {detail}")


def make_envelope(payload: dict, pub_b64: str) -> dict:
    r = subprocess.run(
        [NODE, str(MAKER), pub_b64, json.dumps(payload, ensure_ascii=False)],
        capture_output=True,
        text=True,
        cwd=str(PROJ),
    )
    if r.returncode != 0:
        raise RuntimeError(f"node 生成信封失败：{r.stderr[:300]}")
    return json.loads(r.stdout)


def b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def main() -> int:
    pub = public_key_b64()
    fp = public_key_fingerprint()
    check("公钥可导出", len(pub) > 300, f"len={len(pub)}")
    check("指纹长度 64", len(fp) == 64, fp)

    # ---------- 1. 跨语言兼容 ----------
    payload = {"username": "qa_alice", "password": "Pa55w0rd!中文"}
    env = make_envelope(payload, pub)
    check("信封结构完整", env.get("_enc") == 1 and all(k in env for k in ("k", "iv", "ct")))
    plain = decrypt_envelope(env)
    check("跨语言解密一致", plain == payload, str(plain))
    check("中文未损坏", plain.get("password") == "Pa55w0rd!中文")

    # ---------- 2. 篡改检测 ----------
    tampered = dict(env)
    raw_ct = bytearray(base64.b64decode(env["ct"]))
    raw_ct[0] ^= 0xFF
    tampered["ct"] = b64(bytes(raw_ct))
    try:
        decrypt_envelope(tampered)
        check("篡改密文被拒", False, "居然解开了")
    except DecryptError as e:
        check("篡改密文被拒", True, str(e)[:40])

    tampered_iv = dict(env)
    raw_iv = bytearray(base64.b64decode(env["iv"]))
    raw_iv[0] ^= 0xFF
    tampered_iv["iv"] = b64(bytes(raw_iv))
    try:
        decrypt_envelope(tampered_iv)
        check("篡改 iv 被拒", False, "居然解开了")
    except DecryptError as e:
        check("篡改 iv 被拒", True, str(e)[:40])

    tampered_k = dict(env)
    raw_k = bytearray(base64.b64decode(env["k"]))
    raw_k[-1] ^= 0xFF
    tampered_k["k"] = b64(bytes(raw_k))
    try:
        decrypt_envelope(tampered_k)
        check("篡改包裹密钥被拒", False, "居然解开了")
    except DecryptError as e:
        check("篡改包裹密钥被拒", True, str(e)[:40])

    # ---------- 3. 错误密钥 ----------
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    other_pub = b64(
        other.public_key().public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )
    env_other = make_envelope(payload, other_pub)
    try:
        decrypt_envelope(env_other)
        check("异对密钥被拒", False, "居然解开了")
    except DecryptError as e:
        check("异对密钥被拒", True, str(e)[:40])

    # ---------- 4/5. 端到端 ----------
    settings.TRANSFER_ENCRYPT_ENABLED = True
    with TestClient(app) as c:
        # 明文注册（老客户端兼容）
        r = c.post("/api/auth/register", json={"username": "qa_plain", "password": "abc12345"})
        check("明文注册兼容", r.status_code in (200, 201), r.text[:120])

        # 加密注册
        env_reg = make_envelope({"username": "qa_cipher", "password": "abc12345"}, pub)
        r = c.post("/api/auth/register", json=env_reg)
        check("加密注册成功", r.status_code in (200, 201), r.text[:120])

        # 加密登录
        env_login = make_envelope({"username": "qa_cipher", "password": "abc12345"}, pub)
        r = c.post("/api/auth/login", json=env_login)
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        check("加密登录成功", r.status_code == 200 and bool(body.get("data", {}).get("token")), r.text[:120])

        # 明文登录（老客户端兼容）
        r = c.post("/api/auth/login", json={"username": "qa_cipher", "password": "abc12345"})
        check("明文登录兼容", r.status_code == 200, r.text[:120])

        # 篡改信封 → 400 DECRYPT_FAILED
        r = c.post("/api/auth/login", json=tampered)
        check("篡改信封返回 400", r.status_code == 400, r.text[:120])
        check("错误码为 DECRYPT_FAILED", (r.json() or {}).get("code") == "DECRYPT_FAILED", r.text[:120])

        # 公钥接口
        r = c.get("/api/crypto/pubkey")
        j = r.json() if r.status_code == 200 else {}
        check("公钥接口可用", r.status_code == 200 and j.get("data", {}).get("fp") == fp, r.text[:120])

    # ---------- 关闭开关后信封不被处理 ----------
    settings.TRANSFER_ENCRYPT_ENABLED = False
    with TestClient(app) as c:
        env_login = make_envelope({"username": "qa_cipher", "password": "abc12345"}, pub)
        r = c.post("/api/auth/login", json=env_login)
        check("开关关闭时信封按明文处理（失败）", r.status_code in (400, 401, 422), r.text[:100])

    print()
    print(f"ALL_PASS {passed}/{passed + failed}" if failed == 0 else f"HAS_FAILURE {failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
