#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Authing 自定义域名的 DNSPod 记录配置（TXT 校验 + CNAME 指向）。

背景：Authing「域名配置 → DNS 配置」要求在自有域名下加两条记录
    TXT    _authing_verification.<sub>
    CNAME  <sub>  ->  <tenant>.authing.cloud

默认只做预演（plan）：列出同名的现有记录，说明将 Create / Modify / 保持不变。
加 --apply 才真正写。

凭据读取顺序：环境变量 Tencent_SecretId / Tencent_SecretKey → --env-file
（默认 /etc/letsencrypt/dnspod.env，服务器上已有的那份）。

用法：
    python3 qa/authing_dns.py --txt 8e8820b7-... --cname gymc48l0sk1v.authing.cloud
    python3 qa/authing_dns.py --txt 8e8820b7-... --cname gymc48l0sk1v.authing.cloud --apply
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

SERVICE, HOST, VERSION = "dnspod", "dnspod.tencentcloudapi.com", "2021-03-23"
DEFAULT_ENV = "/etc/letsencrypt/dnspod.env"
TTL = int(os.environ.get("AUTHING_DNS_TTL", "600"))

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 绕本机代理


def load_creds(env_file: str) -> tuple[str, str] | tuple[None, None]:
    ak = os.environ.get("Tencent_SecretId", "")
    sk = os.environ.get("Tencent_SecretKey", "")
    if ak and sk:
        return ak, sk
    if env_file and os.path.isfile(env_file):
        with open(env_file, encoding="utf-8") as f:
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
    return (ak, sk) if (ak and sk) else (None, None)


def _h(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def tc3(action: str, payload: dict, ak: str, sk: str) -> dict:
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
    sig = hmac.new(_h(_h(_h(("TC3" + sk).encode(), date), SERVICE), "tc3_request"),
                   sts.encode(), hashlib.sha256).hexdigest()
    auth = "TC3-HMAC-SHA256 Credential=%s/%s, SignedHeaders=%s, Signature=%s" % (
        ak, scope, sh, sig)
    req = urllib.request.Request(
        "https://%s/" % HOST, data=body.encode(), method="POST",
        headers={"Authorization": auth, "Content-Type": ct, "X-TC-Action": action,
                 "X-TC-Version": VERSION, "X-TC-Timestamp": str(ts)},
    )
    try:
        with _OPENER.open(req, timeout=40) as r:
            return json.loads(r.read().decode()).get("Response", {})
    except urllib.error.HTTPError as e:
        return {"Error": {"Code": "HTTP%d" % e.code,
                          "Message": e.read().decode(errors="replace")[:400]}}
    except Exception as e:  # noqa: BLE001
        return {"Error": {"Code": "NETWORK", "Message": repr(e)[:300]}}


def describe(domain: str, sub: str, rtype: str, ak: str, sk: str) -> list[dict]:
    r = tc3("DescribeRecordList", {"Domain": domain, "Subdomain": sub,
                                  "RecordType": rtype, "Limit": 100}, ak, sk)
    if "Error" in r:
        err = r["Error"]
        # 无记录时该接口返回 ResourceNotFound.NoDataOfRecord，按空处理
        if "NoData" in str(err.get("Code", "")):
            return []
        raise SystemExit("查记录失败：%s %s" % (err.get("Code"), err.get("Message")))
    return r.get("RecordList") or []


def create(domain: str, sub: str, rtype: str, value: str, ak: str, sk: str, ttl: int) -> dict:
    # 注意：DescribeRecordList 用 Subdomain，Create/ModifyRecord 用 SubDomain，大小写不一致
    return tc3("CreateRecord", {"Domain": domain, "SubDomain": sub, "RecordType": rtype,
                                "RecordLine": "默认", "Value": value, "TTL": ttl}, ak, sk)


def modify(domain: str, rid: int, sub: str, rtype: str, value: str, ak: str, sk: str,
           ttl: int) -> dict:
    return tc3("ModifyRecord", {"Domain": domain, "RecordId": rid, "SubDomain": sub,
                                "RecordType": rtype, "RecordLine": "默认",
                                "Value": value, "TTL": ttl}, ak, sk)


def doh(name: str, rtype: str, want: str, tries: int = 1, gap: int = 10) -> bool:
    url = "https://dns.alidns.com/resolve?name=%s&type=%s" % (
        urllib.parse.quote(name), rtype)
    for i in range(tries):
        try:
            with _OPENER.open(url, timeout=8) as r:
                d = json.loads(r.read().decode())
            got = [(a.get("data") or "").strip('"') for a in (d.get("Answer") or [])]
            print("   查 %s %s -> %s" % (name, rtype, got or "无记录"))
            if any(want in g or g in want for g in got):
                return True
        except Exception as e:  # noqa: BLE001
            print("   DoH 查询异常：%r" % (e,))
        if i + 1 < tries:
            time.sleep(gap)
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description="Authing 自定义域名 DNS 记录配置")
    ap.add_argument("--domain", default="wuxianshitu.icu")
    ap.add_argument("--sub", default="auth", help="自定义域名的子域前缀，默认 auth")
    ap.add_argument("--txt-host", default="", help="覆盖 TXT 主机记录（默认 _authing_verification.<sub>）")
    ap.add_argument("--txt", required=True, help="Authing 给出的 TXT 校验值")
    ap.add_argument("--cname", required=True, help="Authing 给出的 CNAME 目标")
    ap.add_argument("--env-file", default=DEFAULT_ENV)
    ap.add_argument("--ttl", type=int, default=TTL, help="记录 TTL，验证阶段建议 60")
    ap.add_argument("--apply", action="store_true", help="真正写入（默认只预演）")
    ap.add_argument("--wait", type=int, default=0, help="写入后轮询 DoH 的秒数上限")
    a = ap.parse_args()

    txt_host = a.txt_host or "_authing_verification.%s" % a.sub
    plan = [(txt_host, "TXT", a.txt), (a.sub, "CNAME", a.cname)]
    print("域名 %s   自定义域 %s.%s   模式 %s" % (
        a.domain, a.sub, a.domain, "APPLY" if a.apply else "PLAN(dry-run)"))

    ak, sk = load_creds(a.env_file)
    for host, rtype, value in plan:
        print("\n[%s] %s.%s" % (rtype, host, a.domain))
        print("   目标值: %s" % value)
        if ak is None:
            print("   缺凭据（%s / 环境变量），跳过现有记录对比，仅显示待写入内容。" % a.env_file)
            action, rid, cur = "create", None, None
        else:
            recs = describe(a.domain, host, rtype, ak, sk)
            norm = lambda v: (v or "").strip('"').rstrip(".")
            exact = [r for r in recs if norm(r.get("Value")) == norm(value)]
            rid = int(recs[0]["RecordId"]) if recs else None
            cur = recs[0].get("Value") if recs else None
            if exact:
                action = "nochg"
            elif recs:
                action = "modify"
            else:
                action = "create"
            print("   现有记录: %s" % ([(r.get("RecordId"), r.get("Value")) for r in recs] or "无"))

        if action == "nochg":
            print("   => 已存在且值一致，不动")
            continue
        print("   => %s" % ("将修改 RecordId=%s（原 %s）" % (rid, cur) if action == "modify"
                            else "将新建"))
        if not a.apply:
            continue
        if ak is None:
            print("   !! 缺凭据，无法写入")
            return 2
        res = (modify(a.domain, rid, host, rtype, value, ak, sk, a.ttl) if action == "modify"
               else create(a.domain, host, rtype, value, ak, sk, a.ttl))
        if "Error" in res:
            print("   !! 失败：%s %s" % (res["Error"].get("Code"), res["Error"].get("Message")))
            return 1
        print("   ok RecordId=%s" % res.get("RecordId"))

    if not a.apply:
        print("\n预演结束，加 --apply 执行。")
        return 0

    if a.wait:
        print("\n等待生效（DoH 轮询，上限 %ds）…" % a.wait)
        deadline = time.time() + a.wait
        pending = list(plan)
        while pending and time.time() < deadline:
            pending = [p for p in pending if not doh("%s.%s" % (p[0], a.domain), p[1], p[2])]
            if pending:
                time.sleep(10)
        print("\n仍未见记录：" if pending else "\n全部记录已可查询。")
        if pending:
            for p in pending:
                print("   - %s %s" % (p[1], p[0]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
