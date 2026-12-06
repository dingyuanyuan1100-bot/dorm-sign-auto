# -*- coding: utf-8 -*-
"""解一个信封文件，与期望 JSON 比对。供 qa/test_front_crypto.mjs 调用。"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "dorm-sign-auto"
sys.path.insert(0, str(ROOT))

from app.core.transfer_crypto import DecryptError, decrypt_envelope  # noqa: E402


def main() -> int:
    env_path, expect_path = sys.argv[1], sys.argv[2]
    env = json.loads(Path(env_path).read_text(encoding="utf-8"))
    expect = json.loads(Path(expect_path).read_text(encoding="utf-8"))
    try:
        got = decrypt_envelope(env)
    except DecryptError as e:
        print(f"FAIL 解密失败：{e}")
        return 1
    if got != expect:
        print(f"FAIL 内容不一致 got={json.dumps(got, ensure_ascii=False)[:200]}")
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
