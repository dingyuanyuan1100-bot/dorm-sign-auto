# -*- coding: utf-8 -*-
"""给 COS 桶绑自定义域名：DNS 加 CNAME + COS 侧绑定。

为什么：腾讯云禁止用 COS 默认域名（*.cos.*.myqcloud.com）在公网分发 APK，
必须走自定义域名。

用法（在服务器上）：
    COS_SECRET_ID=xxx COS_SECRET_KEY=xxx python3 cos_bind_domain.py [--apply]
默认只读：列出域名、现有解析、尝试读取绑定状态。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.request

AK = os.environ["COS_SECRET_ID"]
SK = os.environ["COS_SECRET_KEY"]
REGION = os.environ.get("COS_REGION", "ap-shanghai")
BUCKET = os.environ.get("COS_BUCKET", "dorm-update-1428182991")
ROOT_DOMAIN = os.environ.get("ROOT_DOMAIN", "wuxianshitu.icu")
SUB = os.environ.get("SUB_DOMAIN", "dl")
BUCKET_HOST = "%s.cos.%s.myqcloud.com" % (BUCKET, REGION)
FULL_DOMAIN = "%s.%s" % (SUB, ROOT_DOMAIN)
APPLY = "--apply" in sys.argv


def _h(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def tc3(service: str, host: str, action: str, version: str, payload: str = "{}",
        region: str = "") -> dict:
    ts = int(time.time())
    date = time.strftime("%Y-%m-%d", time.gmtime(ts))
    ct = "application/json; charset=utf-8"
    ch = "content-type:%s\nhost:%s\nx-tc-action:%s\n" % (ct, host, action.lower())
    sh = "content-type;host;x-tc-action"
    hp = hashlib.sha256(payload.encode()).hexdigest()
    cr = "POST\n/\n\n%s\n%s\n%s" % (ch, sh, hp)
    scope = "%s/%s/tc3_request" % (date, service)
    sts = "TC3-HMAC-SHA256\n%d\n%s\n%s" % (
        ts, scope, hashlib.sha256(cr.encode()).hexdigest())
    sig = hmac.new(_h(_h(_h(("TC3" + SK).encode(), date), service), "tc3_request"),
                   sts.encode(), hashlib.sha256).hexdigest()
    auth = "TC3-HMAC-SHA256 Credential=%s/%s, SignedHeaders=%s, Signature=%s" % (
        AK, scope, sh, sig)
    hd = {"Authorization": auth, "Content-Type": ct, "X-TC-Action": action,
          "X-TC-Version": version, "X-TC-Timestamp": str(ts)}
    if region:
        hd["X-TC-Region"] = region
    req = urllib.request.Request("https://%s/" % host, data=payload.encode(),
                                 method="POST", headers=hd)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode()).get("Response", {})


def cos_sign(method: str, path: str, host: str, url_params: str = "") -> str:
    now = int(time.time())
    kt = "%d;%d" % (now - 60, now + 3600)
    sk = hmac.new(SK.encode(), kt.encode(), hashlib.sha1).hexdigest()
    param_str = "&".join("%s=" % p for p in url_params.split("&") if p)
    http_str = "%s\n%s\n%s\nhost=%s\n" % (method.lower(), path, param_str, host)
    sts = "sha1\n%s\n%s\n" % (kt, hashlib.sha1(http_str.encode()).hexdigest())
    sig = hmac.new(sk.encode(), sts.encode(), hashlib.sha1).hexdigest()
    return ("q-sign-algorithm=sha1&q-ak=%s&q-sign-time=%s&q-key-time=%s"
            "&q-header-list=host&q-url-param-list=%s&q-signature=%s"
            % (AK, kt, kt, url_params, sig))


def cos_call(method: str, path: str, url_params: str = "", body: bytes | None = None,
             extra: dict | None = None) -> tuple[int, str]:
    headers = {"Authorization": cos_sign(method, path, BUCKET_HOST, url_params)}
    if extra:
        headers.update(extra)
    url = "https://%s%s" % (BUCKET_HOST, path)
    if url_params:
        url += "?" + url_params
    req = urllib.request.Request(url, data=body, method=method.upper(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def main() -> None:
    # 1) 找域名 ID
    r = tc3("dnspod", "dnspod.tencentcloudapi.com", "DescribeDomainList", "2021-03-23")
    domains = {d["Name"]: d for d in r.get("DomainList", [])}
    print("域名列表:", list(domains))
    if ROOT_DOMAIN not in domains:
        sys.exit("找不到 %s，停止" % ROOT_DOMAIN)
    info = domains[ROOT_DOMAIN]
    print("  %s  ID=%s  Status=%s  Grade=%s" % (
        ROOT_DOMAIN, info["DomainId"], info["Status"], info.get("Grade")))

    # 2) 看现有 dl 记录
    r = tc3("dnspod", "dnspod.tencentcloudapi.com", "DescribeRecordList", "2021-03-23",
            json.dumps({"Domain": ROOT_DOMAIN, "Subdomain": SUB}, ensure_ascii=False))
    recs = r.get("RecordList", []) or []
    print("现有 %s 记录: %s" % (SUB, [(x["RecordType"], x["Value"]) for x in recs]))

    if not recs:
        if not APPLY:
            print("\n[预演] 将创建 CNAME %s -> %s" % (FULL_DOMAIN, BUCKET_HOST))
        else:
            r = tc3("dnspod", "dnspod.tencentcloudapi.com", "CreateRecord", "2021-03-23",
                    json.dumps({"Domain": ROOT_DOMAIN, "SubDomain": SUB,
                                "RecordType": "CNAME", "RecordLine": "默认",
                                "Value": BUCKET_HOST, "TTL": 600},
                               ensure_ascii=False))
            print("创建 CNAME:", json.dumps(r, ensure_ascii=False)[:300])

    # 3) COS 侧绑定
    xml = ("<DomainConfiguration><DomainRule><Status>ENABLED</Status>"
           "<Name>%s</Name><Type>REST</Type></DomainRule></DomainConfiguration>"
           % FULL_DOMAIN).encode()
    if not APPLY:
        print("[预演] 将调用 COS PUT ?domain 绑定 %s" % FULL_DOMAIN)
        code, body = cos_call("get", "/", "domain")
        print("当前绑定状态 GET ?domain -> %s %s" % (code, body[:400]))
        return

    code, body = cos_call("put", "/", "domain", xml,
                          {"Content-Type": "application/xml",
                           "Content-Length": str(len(xml))})
    print("PUT ?domain -> %s\n%s" % (code, body[:600]))


if __name__ == "__main__":
    main()
