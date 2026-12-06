# -*- coding: utf-8 -*-
"""把 Let's Encrypt 证书绑定到 COS 自定义域名（PUT /?domaincertificate）。

用法（在服务器上）：
    python3 cos_bind_cert.py                 # 用 /etc/letsencrypt/live/dl.wuxianshitu.icu
    python3 cos_bind_cert.py --apply         # 真正写入（默认只打印将要提交的内容）
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import sys
import time
import urllib.error
import urllib.request

AK = os.environ["COS_SECRET_ID"]
SK = os.environ["COS_SECRET_KEY"]
REGION = os.environ.get("COS_REGION", "ap-shanghai")
BUCKET = os.environ.get("COS_BUCKET", "dorm-update-1428182991")
DOMAIN = os.environ.get("COS_DOMAIN", "dl.wuxianshitu.icu")
LIVE = os.environ.get("CERT_DIR", "/etc/letsencrypt/live/dl.wuxianshitu.icu")
HOST = "%s.cos.%s.myqcloud.com" % (BUCKET, REGION)
APPLY = "--apply" in sys.argv


def sign(method: str, path: str, host: str, url_params: str = "") -> str:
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


def cos_put(params: str, body: bytes) -> tuple[int, str]:
    headers = {
        "Authorization": sign("put", "/", HOST, params),
        "Content-Type": "application/xml",
        "Content-Length": str(len(body)),
    }
    url = "https://%s/?%s" % (HOST, params)
    req = urllib.request.Request(url, data=body, method="PUT", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def main() -> None:
    cert_pem = open(os.path.join(LIVE, "fullchain.pem")).read()
    key_pem = open(os.path.join(LIVE, "privkey.pem")).read()
    print("证书链 %d B，私钥 %d B" % (len(cert_pem), len(key_pem)))

    # 注意：官方文档写的是 base64，但实测 COS 只认裸 PEM（base64 会报
    # InvalidDomainCertificate: The certificate you provided could not be loaded）
    xml = (
        "<DomainCertificate>"
        "<CertificateInfo>"
        "<CertType>CustomCert</CertType>"
        "<CustomCert><Cert>%s</Cert><PrivateKey>%s</PrivateKey></CustomCert>"
        "</CertificateInfo>"
        "<DomainList><DomainName>%s</DomainName></DomainList>"
        "</DomainCertificate>" % (cert_pem, key_pem, DOMAIN)
    ).encode()

    print("目标桶 %s  域名 %s  请求体 %d B" % (BUCKET, DOMAIN, len(xml)))
    if not APPLY:
        print("[预演] 加 --apply 才会真正提交")
        return

    code, body = cos_put("domaincertificate", xml)
    print("PUT ?domaincertificate -> %s" % code)
    if body.strip():
        print(body[:900])
    else:
        print("(空响应体，即成功)")


if __name__ == "__main__":
    main()
