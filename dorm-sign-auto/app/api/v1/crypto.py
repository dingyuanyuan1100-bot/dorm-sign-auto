# -*- coding: utf-8 -*-
"""传输加密公钥下发。

公钥本身不是秘密；暴露它的目的是让客户端/运维能核对当前服务端
用的是哪一对密钥（指纹比对），避免前后端密钥错配导致所有加密请求失败。
"""
from fastapi import APIRouter

from app.api.common import ok
from app.core.config import settings
from app.core.transfer_crypto import public_key_b64, public_key_fingerprint

router = APIRouter(prefix="/api/crypto", tags=["传输加密"])


@router.get("/pubkey", summary="传输加密公钥")
async def pubkey():
    return ok({
        "enabled": bool(settings.TRANSFER_ENCRYPT_ENABLED),
        "alg": "RSA-OAEP-SHA256 + AES-256-GCM",
        "pub": public_key_b64(),
        "fp": public_key_fingerprint(),
    })
