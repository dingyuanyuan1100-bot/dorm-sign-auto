# -*- coding: utf-8 -*-
"""核验证书绑定配置与 APK 完整性设置。

做的事：
  1) 实时抓 www.wuxianshitu.icu 的证书链，逐层算 SPKI SHA-256 pin
  2) 解析 APK 内的 res/xml/network_security_config.xml，取出配置的 pin
  3) 断言：配置的每个 pin 都真实存在于当前链上（防止 pin 抄错导致全体断连）
  4) 断言：manifest 引用了 networkSecurityConfig、allowBackup=false、版本号正确
  5) 断言：官方证书指纹字符串确实打进了 dex（签名自校验逻辑在包内）

用法：
  python qa/verify_pinning.py [apk路径]
"""
import base64
import hashlib
import re
import subprocess
import sys
import zipfile
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization

PROJ = Path(__file__).resolve().parent.parent
AAPT = Path("C:/Users/Administrator/Android/build-tools/35.0.0/aapt.exe")
HOST = "www.wuxianshitu.icu"
OFFICIAL_FP = "5e0a41184917b05c3f27c199f5434b6cdcfbb2a3e7517c39988ed4002809cecc"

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


def spki_pin(pem_block: bytes) -> str:
    cert = x509.load_pem_x509_certificate(pem_block)
    spki = cert.public_key().public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return base64.b64encode(hashlib.sha256(spki).digest()).decode()


def fetch_chain(host: str) -> list[tuple[str, str]]:
    """返回 [(subject, pin), ...]，顺序为叶子 → 根。"""
    out = subprocess.run(
        ["openssl", "s_client", "-connect", f"{host}:443", "-servername", host, "-showcerts"],
        input="", capture_output=True, text=True, timeout=30,
    ).stdout
    blocks = re.findall(
        r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----",
        out, re.S,
    )
    res = []
    for b in blocks:
        pem = (b.strip() + "\n").encode()
        cert = x509.load_pem_x509_certificate(pem)
        subject = cert.subject.rfc4514_string()
        res.append((subject, spki_pin(pem)))
    return res


def apk_xmltree(apk: Path, inner: str) -> str:
    return subprocess.run(
        [str(AAPT), "dump", "xmltree", str(apk), inner],
        capture_output=True, text=True,
    ).stdout


def find_nsc(apk: Path) -> tuple[str, str]:
    """AGP 资源优化会把 res/xml/*.xml 重命名成 res/XX.xml，只能按内容定位。"""
    names = subprocess.run(
        [str(AAPT), "list", str(apk)], capture_output=True, text=True
    ).stdout.splitlines()
    for n in names:
        n = n.strip()
        if not re.match(r"^res/[^/]+\.xml$", n):
            continue
        out = apk_xmltree(apk, n)
        if "pin-set" in out:
            return n, out
    return "", ""


def main() -> int:
    apk = Path(sys.argv[1]) if len(sys.argv) > 1 else (
        PROJ / "dorm-app" / "dist-apk" / "dorm-sign-2.0.25-release.apk"
    )
    if not apk.exists():
        sys.exit(f"APK 不存在：{apk}")

    print(f"APK: {apk.name}")
    print(f"目标域名: {HOST}")

    # ---------- 1. 实时证书链 ----------
    chain = fetch_chain(HOST)
    print(f"\n== 当前证书链（{len(chain)} 层）==")
    for i, (subj, pin) in enumerate(chain):
        print(f"  [{i}] {subj[:70]}")
        print(f"      {pin}")
    live_pins = {pin for _, pin in chain}
    check("抓到证书链", len(chain) >= 2, f"len={len(chain)}")

    # ---------- 2. APK 内配置 ----------
    nsc_path, xml = find_nsc(apk)
    if not xml.strip():
        check("APK 内含 pin-set 配置", False, "所有 res/*.xml 均未找到 pin-set")
        print(f"\nHAS_FAILURE {failed}")
        return 1
    check("APK 内含 pin-set 配置", True, nsc_path)
    print(f"   配置文件：{nsc_path}")

    cfg_pins = re.findall(r'^\s*C: "([A-Za-z0-9+/=]{40,})"', xml, re.M)
    print(f"\n== 配置的 pin（{len(cfg_pins)} 个）==")
    for p in cfg_pins:
        print(f"  {p}")

    # 自定义属性（无 android: 命名空间）aapt 输出为 A: expiration="..."，
    # 系统属性才带 (0x...) 类型标注，两种都要兼容
    exp = re.search(r'expiration(?:\([^)]*\))?="([^"]+)"', xml)
    m_dom = re.search(r'C: "([a-z0-9.\-]+\.[a-z]{2,})"', xml)
    dom = m_dom.group(1) if m_dom else ""
    print(f"  域名: {dom or '(未解析)'}")
    print(f"  expiration: {exp.group(1) if exp else '(未设置)'}")

    check("至少配置 1 个 pin", len(cfg_pins) >= 1)
    check("配置了备份 pin（≥2）", len(cfg_pins) >= 2, "单 pin 时证书轮换即断连")
    check("设置了 expiration（防自锁）", bool(exp), "缺失时 pin 永不过期，换证书即锁死")

    # ---------- 3. pin 必须存在于当前链 ----------
    bad = [p for p in cfg_pins if p not in live_pins]
    check("所有配置 pin 都在当前链上", not bad, f"不匹配: {bad}")
    leaf_hit = bool(cfg_pins) and cfg_pins[0] in live_pins
    check("主 pin 对应叶子证书", leaf_hit, "主 pin 与叶子不匹配")

    # ---------- 4. manifest ----------
    mani = apk_xmltree(apk, "AndroidManifest.xml")
    check("manifest 引用 networkSecurityConfig",
          "networkSecurityConfig" in mani, "未引用则 pinning 不生效")
    check("allowBackup=false", re.search(r"allowBackup\([^)]*\)=\(type 0x12\)0x0", mani) is not None)
    # debuggable=true 会让签名自校验直接跳过（isDebuggable 分支），必须确认为 false
    check("非 debuggable（否则跳过自校验）",
          not re.search(r"debuggable\([^)]*\)=\(type 0x12\)0xffffffff", mani),
          "release 包不应可调试")
    vc = re.search(r"versionCode\([^)]*\)=\(type 0x10\)0x([0-9a-f]+)", mani)
    vn = re.search(r'versionName\([^)]*\)="([^"]+)"', mani)
    print(f"\n  versionCode=0x{vc.group(1) if vc else '?'}  versionName={vn.group(1) if vn else '?'}")
    check("versionName 为 2.0.25", vn is not None and vn.group(1) == "2.0.25", vn.group(1) if vn else "")

    # ---------- 5. 签名指纹字符串在 dex 内 ----------
    found_fp = False
    with zipfile.ZipFile(apk) as z:
        for name in z.namelist():
            if name.endswith(".dex"):
                if OFFICIAL_FP.encode() in z.read(name):
                    found_fp = True
                    break
    check("官方证书指纹已编入 dex", found_fp, "签名自校验逻辑可能未打包")

    # ---------- 6. 常量必须等于真实签名证书，否则正版用户会被挡在门外 ----------
    apksigner = AAPT.parent / "apksigner.bat"
    signer_fp = ""
    if apksigner.exists():
        r = subprocess.run(
            [str(apksigner), "verify", "--print-certs", str(apk)],
            capture_output=True, text=True,
        )
        m = re.search(r"SHA-256 digest:\s*([0-9a-f]{64})", r.stdout, re.I)
        signer_fp = m.group(1).lower() if m else ""
    check("APK 实际签名证书可读", bool(signer_fp), "apksigner 未输出指纹")
    check("自校验常量 == 实际签名证书", signer_fp == OFFICIAL_FP,
          f"apk={signer_fp[:16]}… const={OFFICIAL_FP[:16]}…")

    print()
    print(f"ALL_PASS {passed}/{passed + failed}" if failed == 0 else f"HAS_FAILURE {failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
