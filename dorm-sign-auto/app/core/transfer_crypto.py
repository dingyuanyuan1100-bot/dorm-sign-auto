# -*- coding: utf-8 -*-
"""core/transfer_crypto.py — 传输层信封加密（混合加密）

设计：
  客户端每次请求生成一次性 AES-256-GCM 密钥，用它加密业务 JSON；
  再用服务端 RSA 公钥（OAEP-SHA256）包裹该 AES 密钥，一起发出：

      {"_enc": 1, "k": b64(RSA(aesKey)), "iv": b64, "ct": b64(ciphertext||tag)}

  服务端中间件识别 `_enc`，用私钥解出 aesKey，再解出原始 JSON，
  把请求体替换为明文后交给下游路由 —— 现有路由零改动。

边界说明：
  这层是纵深防御，解决"抓包/代理/日志出现明文密码与学号"，
  不能替代 HTTPS，也不能防住能改 JS bundle 的主动中间人
  （公钥内置在客户端，能被替换）。真正的主动防护依赖证书绑定与签名自校验。
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import stat
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from starlette.responses import JSONResponse

from app.core.config import settings

logger = logging.getLogger("app.transfer_crypto")

# 单次请求体上限（解密前）：业务体最大的是反馈图片 base64，给足余量
MAX_BODY_BYTES = 8 * 1024 * 1024

# AES-GCM 的 IV 固定 12 字节；tag 由 WebCrypto 追加在密文尾部
IV_LEN = 12
TAG_LEN = 16

_private_key: rsa.RSAPrivateKey | None = None
_load_failed = False


class DecryptError(Exception):
    """信封无法解开：格式错误、密钥不匹配或被篡改。"""


def _key_path() -> Path:
    return Path(settings.TRANSFER_KEY_PATH)


def load_private_key() -> rsa.RSAPrivateKey | None:
    """懒加载私钥。文件缺失时返回 None，由中间件降级为不拦截。"""
    global _private_key, _load_failed
    if _private_key is not None:
        return _private_key
    if _load_failed:
        return None

    path = _key_path()
    if not path.exists():
        logger.warning("传输加密私钥不存在：%s（加密请求将不被受理，明文请求照常）", path)
        _load_failed = True
        return None

    try:
        data = path.read_bytes()
        key = serialization.load_pem_private_key(data, password=None)
        if not isinstance(key, rsa.RSAPrivateKey):
            raise ValueError("私钥类型不是 RSA")
        _private_key = key
        logger.info("传输加密私钥已加载：%s", path)
        return _private_key
    except Exception as e:
        logger.error("加载传输加密私钥失败：%s", e)
        _load_failed = True
        return None


def ensure_private_key() -> rsa.RSAPrivateKey:
    """取私钥；不存在则生成并落盘（仅在显式初始化时调用，不用于请求路径）。"""
    key = load_private_key()
    if key is not None:
        return key

    global _private_key, _load_failed
    path = _key_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    _private_key = key
    _load_failed = False
    logger.info("已生成新的传输加密私钥：%s", path)
    return key


def public_key_b64() -> str:
    """公钥 SPKI base64，供 /api/crypto/pubkey 与运维核对。"""
    key = load_private_key()
    if key is None:
        return ""
    der = key.public_key().public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return base64.b64encode(der).decode("ascii")


def public_key_fingerprint() -> str:
    """公钥 SHA-256 指纹（hex），前端可据此确认未走错密钥。"""
    key = load_private_key()
    if key is None:
        return ""
    der = key.public_key().public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    digest = hashes.Hash(hashes.SHA256())
    digest.update(der)
    return digest.finalize().hex()


def _b64decode(value: object, field: str) -> bytes:
    if not isinstance(value, str) or not value:
        raise DecryptError(f"字段 {field} 缺失")
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as e:
        raise DecryptError(f"字段 {field} 不是合法 base64") from e


def decrypt_envelope(env: dict) -> dict:
    """解开信封，返回原始业务 JSON（dict）。

    抛出 DecryptError 表示密文不可信（格式错、密钥不匹配或被篡改）。
    """
    key = load_private_key()
    if key is None:
        raise DecryptError("服务端未配置解密私钥")

    wrapped = _b64decode(env.get("k"), "k")
    iv = _b64decode(env.get("iv"), "iv")
    ct = _b64decode(env.get("ct"), "ct")

    if len(iv) != IV_LEN:
        raise DecryptError("iv 长度非法")
    if len(ct) < TAG_LEN + 2:
        raise DecryptError("密文长度非法")

    try:
        aes_key = key.decrypt(
            wrapped,
            padding.OAEP(
                mgf=padding.MGF1(algorithm=hashes.SHA256()),
                algorithm=hashes.SHA256(),
                label=None,
            ),
        )
    except Exception as e:
        raise DecryptError("会话密钥无法解开（密钥不匹配或密文损坏）") from e

    if len(aes_key) not in (16, 24, 32):
        raise DecryptError("会话密钥长度非法")

    try:
        plain = AESGCM(aes_key).decrypt(iv, ct, None)
    except Exception as e:
        raise DecryptError("业务密文校验失败（可能被篡改）") from e

    try:
        obj = json.loads(plain.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise DecryptError("解密结果不是合法 JSON") from e

    if not isinstance(obj, dict):
        raise DecryptError("解密结果不是 JSON 对象")
    return obj


def is_envelope(obj: object) -> bool:
    return isinstance(obj, dict) and bool(obj.get("_enc")) and "ct" in obj


class TransferDecryptMiddleware:
    """纯 ASGI 中间件：把带 `_enc` 的请求体还原为明文后再交给路由。

    只处理 JSON 写请求；GET/HEAD 与普通明文请求原样透传，
    因此线上老客户端（2.0.23 及更早）不受影响。
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or not settings.TRANSFER_ENCRYPT_ENABLED:
            return await self.app(scope, receive, send)

        method = (scope.get("method") or "").upper()
        if method in ("GET", "HEAD", "OPTIONS", "DELETE"):
            return await self.app(scope, receive, send)

        body = await self._read_body(receive)
        if not body:
            return await self._replay(scope, b"", send)

        if len(body) > MAX_BODY_BYTES:
            return await self._reject(scope, receive, send, 413, "请求体过大")

        try:
            obj = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            # 不是 JSON（例如静态资源），原样透传
            return await self._replay(scope, body, send)

        if not is_envelope(obj):
            return await self._replay(scope, body, send)

        try:
            plain_obj = decrypt_envelope(obj)
        except DecryptError as e:
            logger.warning("信封解密失败：%s", e)
            return await self._reject(scope, receive, send, 400, "加密请求无法解析", code="DECRYPT_FAILED")

        new_body = json.dumps(plain_obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return await self._replay(scope, new_body, send, fix_length=True)

    @staticmethod
    async def _read_body(receive) -> bytes:
        chunks: list[bytes] = []
        total = 0
        while True:
            msg = await receive()
            if msg.get("type") == "http.disconnect":
                break
            chunk = msg.get("body", b"") or b""
            chunks.append(chunk)
            total += len(chunk)
            if total > MAX_BODY_BYTES:
                break
            if not msg.get("more_body", False):
                break
        return b"".join(chunks)

    async def _replay(self, scope, body: bytes, send, fix_length: bool = False):
        if fix_length:
            headers = [(k, v) for k, v in scope.get("headers", []) if k.lower() != b"content-length"]
            headers.append((b"content-length", str(len(body)).encode("latin-1")))
            scope = dict(scope)
            scope["headers"] = headers

        sent = False

        async def receive_once():
            nonlocal sent
            if sent:
                return {"type": "http.disconnect"}
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, receive_once, send)

    @staticmethod
    async def _reject(scope, receive, send, status: int, msg: str, code: str = "BAD_REQUEST"):
        resp = JSONResponse(
            {"success": False, "code": code, "msg": msg, "data": None},
            status_code=status,
        )
        await resp(scope, receive, send)
