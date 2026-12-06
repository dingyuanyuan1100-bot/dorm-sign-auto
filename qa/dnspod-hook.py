#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""certbot manual DNS-01 钩子：用 DNSPod API 增删 _acme-challenge TXT 记录。

用法（certbot 调用）：
    dnspod-hook.py auth      # 创建 TXT，并等待权威 NS 生效
    dnspod-hook.py cleanup   # 删除 TXT

凭据从 /etc/letsencrypt/dnspod.env 读取（Tencent_SecretId / Tencent_SecretKey）。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = os.environ.get("DNSPOD_ROOT", "wuxianshitu.icu")
ENV_FILE = "/etc/letsencrypt/dnspod.env"
STATE = "/tmp/.dnspod_hook_state"


def load_creds() -> tuple[str, str]:
    ak = os.environ.get("Tencent_SecretId", "")
    sk = os.environ.get("Tencent_SecretKey", "")
    if ak and sk:
        return ak, sk
    with open(ENV_FILE) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            v = v.strip().strip('"').strip("'")
            if k.strip() == "Tencent_SecretId":
                ak = v
            elif k.strip() == "Tencent_SecretKey":
                sk = v
    if not ak or not sk:
        sys.exit("缺 Tencent_SecretId / Tencent_SecretKey")
    return ak, sk


AK, SK = load_creds()
SERVICE, HOST, VERSION = "dnspod", "dnspod.tencentcloudapi.com", "2021-03-23"


def _h(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def tc3(action: str, payload: dict) -> dict:
    body = json.dumps(payload, ensure_ascii=False)
    ts = int(time.time())
    date = time.strftime("%Y-%m-%d", time.gmtime(ts))
    ct = "application/json; charset=utf-8"
    ch = "content-type:%s\nhost:%s\nx-tc-action:%s\n" % (ct, HOST, action.lower())
    sh = "content-type;host;x-tc-action"
    hp = hashlib.sha256(body.encode()).hexdigest()
    cr = "POST\n/\n\n%s\n%s\n%s" % (ch, sh, hp)
    scope = "%s/%s/tc3_request" % (date, SERVICE)
    sts = "TC3-HMAC-SHA256\n%d\n%s\n%s" % (ts, scope, hashlib.sha256(cr.encode()).hexdigest())
    sig = hmac.new(_h(_h(_h(("TC3" + SK).encode(), date), SERVICE), "tc3_request"),
                   sts.encode(), hashlib.sha256).hexdigest()
    auth = "TC3-HMAC-SHA256 Credential=%s/%s, SignedHeaders=%s, Signature=%s" % (
        AK, scope, sh, sig)
    req = urllib.request.Request(
        "https://%s/" % HOST, data=body.encode(), method="POST",
        headers={"Authorization": auth, "Content-Type": ct, "X-TC-Action": action,
                 "X-TC-Version": VERSION, "X-TC-Timestamp": str(ts)},
    )
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return json.loads(r.read().decode()).get("Response", {})
    except urllib.error.HTTPError as e:
        return {"Error": {"Code": "HTTP%d" % e.code,
                          "Message": e.read().decode(errors="replace")[:400]}}


def subdomain(domain: str) -> str:
    if domain == ROOT:
        return "_acme-challenge"
    if domain.endswith("." + ROOT):
        return "_acme-challenge." + domain[: -(len(ROOT) + 1)]
    sys.exit("域名 %s 不在 %s 下" % (domain, ROOT))


def authoritative_ns() -> list[str]:
    """从 DNSPod 拿权威 NS，用于本地校验生效。"""
    r = tc3("DescribeDomain", {"Domain": ROOT})
    info = r.get("DomainInfo", {})
    return [n for n in (info.get("NameServers") or []) if n]


def txt_values(ns: str, name: str) -> list[str]:
    try:
        out = subprocess.run(["nslookup", "-type=TXT", name, ns],
                             capture_output=True, text=True, timeout=15).stdout
    except Exception:
        return []
    vals = []
    for line in out.splitlines():
        line = line.strip()
        if "text = " in line:
            v = line.split("text = ", 1)[1].strip().strip('"')
            vals.append(v)
    return vals


def doh_txt(name: str) -> list[str]:
    """用阿里 DoH 查 TXT（服务器直连 53 端口不通，DoH 走 443 可用）。"""
    url = "https://dns.alidns.com/resolve?name=%s&type=TXT" % name
    try:
        with urllib.request.urlopen(url, timeout=8) as r:
            d = json.loads(r.read().decode())
    except Exception:
        return []
    return [a.get("data", "").strip('"') for a in d.get("Answer") or []
            if a.get("type") == 16]


def do_auth() -> None:
    domain = os.environ["CERTBOT_DOMAIN"]
    token = os.environ["CERTBOT_VALIDATION"]
    sub = subdomain(domain)
    print("[hook] 创建 TXT %s.%s = %s" % (sub, ROOT, token[:16] + "..."))
    r = tc3("CreateRecord", {"Domain": ROOT, "SubDomain": sub, "RecordType": "TXT",
                             "RecordLine": "默认", "Value": token, "TTL": 600})
    rid = r.get("RecordId")
    if not rid:
        print("[hook] CreateRecord 返回:", json.dumps(r, ensure_ascii=False)[:400])
        sys.exit(1)
    with open(STATE, "w") as f:
        json.dump({"domain": domain, "sub": sub, "record_id": rid}, f)
    print("[hook] RecordId =", rid)

    # 等 DNS 生效。服务器直连外部 53 端口不通，改用 DoH 查询，失败就只按时间等。
    target = "%s.%s" % (sub, ROOT)
    for i in range(12):
        time.sleep(5)
        if any(token in v for v in doh_txt(target)):
            print("[hook] DoH 已看到 TXT（第 %d 次，约 %ds）" % (i + 1, (i + 1) * 5))
            time.sleep(3)
            return
    print("[hook] 未通过 DoH 确认到 TXT，按 60s 兜底等待后继续")


def do_cleanup() -> None:
    if not os.path.exists(STATE):
        print("[hook] 无状态文件，跳过清理")
        return
    st = json.load(open(STATE))
    r = tc3("DeleteRecord", {"Domain": ROOT, "RecordId": st["record_id"]})
    print("[hook] 删除 TXT RecordId=%s -> %s" % (
        st["record_id"], "OK" if not r.get("Error") else r["Error"]))
    try:
        os.remove(STATE)
    except OSError:
        pass


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "auth"
    {"auth": do_auth, "cleanup": do_cleanup}[mode]()
