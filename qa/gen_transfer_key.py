# -*- coding: utf-8 -*-
"""生成传输层信封加密用的 RSA-2048 密钥对。

产物：
  dorm-sign-auto/keys/transfer_private.pem  私钥（PKCS#8，仅服务端，不入库）
  dorm-sign-auto/keys/transfer_public.b64   公钥（SPKI base64，供前端内置）
"""
import base64
import os
import stat
import sys
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa

ROOT = Path(__file__).resolve().parent.parent
KEY_DIR = ROOT / "dorm-sign-auto" / "keys"
PRIV = KEY_DIR / "transfer_private.pem"
PUB = KEY_DIR / "transfer_public.b64"


def main() -> int:
    KEY_DIR.mkdir(parents=True, exist_ok=True)

    if PRIV.exists() and "--force" not in sys.argv:
        print(f"[skip] 私钥已存在：{PRIV}")
        print("       如需轮换请加 --force（会使旧版 App 的加密请求全部失效）")
        return 0

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    priv_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    PRIV.write_bytes(priv_pem)
    try:
        os.chmod(PRIV, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass

    pub_der = key.public_key().public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    pub_b64 = base64.b64encode(pub_der).decode("ascii")
    PUB.write_text(pub_b64 + "\n", encoding="utf-8")

    # 指纹：用于前后端核对同一对密钥
    digest = hashes.Hash(hashes.SHA256())
    digest.update(pub_der)
    fp = digest.finalize().hex()

    print(f"[ok] 私钥：{PRIV}")
    print(f"[ok] 公钥：{PUB}")
    print(f"[fp] SHA-256 指纹：{fp}")
    print()
    print("公钥 base64（写入 dorm-app/src/crypto.js 的 TRANSFER_PUB_B64）：")
    print(pub_b64)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
