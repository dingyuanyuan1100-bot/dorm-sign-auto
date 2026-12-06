# -*- coding: utf-8 -*-
"""在服务器上运行：把本地 APK 传到 COS 并设公有读。

服务器在 ap-shanghai-4，与 COS 同地域，走内网，避开本机 DNS 解析不到 myqcloud.com 的问题。

用法（在服务器上）：
    COS_SECRET_ID=xxx COS_SECRET_KEY=xxx python3 cos_upload_server.py /path/to.apk
可选：
    COS_BUCKET_NAME=dorm-update   # 桶名前缀，默认 dorm-update
    COS_REGION=ap-shanghai
    COS_KEY=update/xxx.apk        # 对象键，默认 update/<文件名>
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import sys
import time
import urllib.error
import urllib.request

AK = os.environ.get("COS_SECRET_ID", "").strip()
SK = os.environ.get("COS_SECRET_KEY", "").strip()
REGION = os.environ.get("COS_REGION", "ap-shanghai").strip()
PREFIX = os.environ.get("COS_BUCKET_NAME", "dorm-update").strip()

if not AK or not SK:
    sys.exit("缺少 COS_SECRET_ID / COS_SECRET_KEY")
if len(sys.argv) < 2:
    sys.exit("用法: cos_upload_server.py <apk 路径>")
APK = sys.argv[1]
if not os.path.exists(APK):
    sys.exit("找不到文件: " + APK)

KEY = os.environ.get("COS_KEY") or ("update/" + os.path.basename(APK))


def sign(method: str, path: str, host: str) -> str:
    now = int(time.time())
    kt = "%d;%d" % (now - 60, now + 3600)
    sk = hmac.new(SK.encode(), kt.encode(), hashlib.sha1).hexdigest()
    # 参与签名的头必须带真实值：host=<域名>
    http_str = "%s\n%s\n\nhost=%s\n" % (method.lower(), path, host)
    sts = "sha1\n%s\n%s\n" % (kt, hashlib.sha1(http_str.encode()).hexdigest())
    sig = hmac.new(sk.encode(), sts.encode(), hashlib.sha1).hexdigest()
    return (
        "q-sign-algorithm=sha1&q-ak=%s&q-sign-time=%s&q-key-time=%s"
        "&q-header-list=host&q-url-param-list=&q-signature=%s"
        % (AK, kt, kt, sig)
    )


def call(method: str, host: str, path: str, data: bytes | None = None,
         extra: dict | None = None, timeout: int = 300) -> tuple[int, str]:
    # 不要手动设 Host：urllib 会自动补一个，重复的 Host 会被 COS 前端 nginx 判 400
    headers = {"Authorization": sign(method, path, host)}
    if extra:
        headers.update(extra)
    # 签名用小写 method，但 HTTP 方法名必须大写，否则 nginx 直接 400
    req = urllib.request.Request(
        "https://%s%s" % (host, path), data=data, method=method.upper(), headers=headers
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def fetch_appid() -> str:
    """调 CAM GetUserAppId 拿 APPID（TC3-HMAC-SHA256 签名）。"""
    import json as _json
    service, host, action, version = "cam", "cam.tencentcloudapi.com", "GetUserAppId", "2019-01-16"
    payload = "{}"
    ts = int(time.time())
    date = time.strftime("%Y-%m-%d", time.gmtime(ts))
    ct = "application/json; charset=utf-8"
    canonical_headers = "content-type:%s\nhost:%s\nx-tc-action:%s\n" % (ct, host, action.lower())
    signed_headers = "content-type;host;x-tc-action"
    hashed_payload = hashlib.sha256(payload.encode()).hexdigest()
    canonical_request = "POST\n/\n\n%s\n%s\n%s" % (canonical_headers, signed_headers, hashed_payload)
    scope = "%s/%s/tc3_request" % (date, service)
    sts = "TC3-HMAC-SHA256\n%d\n%s\n%s" % (
        ts, scope, hashlib.sha256(canonical_request.encode()).hexdigest())

    def h(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode(), hashlib.sha256).digest()

    sd = h(("TC3" + SK).encode(), date)
    ss = h(sd, service)
    sk = h(ss, "tc3_request")
    sig = hmac.new(sk, sts.encode(), hashlib.sha256).hexdigest()
    auth = "TC3-HMAC-SHA256 Credential=%s/%s, SignedHeaders=%s, Signature=%s" % (
        AK, scope, signed_headers, sig)

    req = urllib.request.Request(
        "https://%s/" % host, data=payload.encode(), method="POST",
        headers={
            "Authorization": auth,
            "Content-Type": ct,
            "X-TC-Action": action,
            "X-TC-Version": version,
            "X-TC-Timestamp": str(ts),
            "X-TC-Region": REGION,
        },
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        d = _json.loads(r.read().decode())
    resp = d.get("Response", {})
    if "AppId" in resp:
        return str(resp["AppId"])
    raise SystemExit("GetUserAppId 失败: %s" % _json.dumps(resp, ensure_ascii=False)[:300])


def main() -> None:
    # 1) 列桶，顺便拿到 APPID
    host = os.environ.get("COS_SERVICE_HOST", "service.cos.myqcloud.com")
    code, body = call("get", host, "/", timeout=60)
    if code != 200:
        sys.exit("ListBuckets 失败 %s\n%s" % (code, body[:400]))
    names = re.findall(r"<Name>([^<]+)</Name>", body)
    print("现有桶 %d 个: %s" % (len(names), names or "(空)"))
    appids = {m.group(1) for n in names if (m := re.search(r"-(\d{6,})$", n))}
    appid = os.environ.get("COS_APPID", "").strip()
    if not appid:
        if appids:
            appid = sorted(appids)[0]
        else:
            print("账号下没有桶，改从 CAM 取 APPID ...")
            appid = fetch_appid()
    print("APPID:", appid)

    bucket = "%s-%s" % (PREFIX, appid)
    bhost = "%s.cos.%s.myqcloud.com" % (bucket, REGION)
    print("目标桶:", bhost)

    # 2) 建桶（公有读）
    code, body = call("put", bhost, "/", data=b"",
                      extra={"x-cos-acl": "public-read", "Content-Length": "0"}, timeout=60)
    if code in (200, 409):
        print("建桶: OK (%s)" % code)
    elif "BucketAlreadyOwnedByYou" in body or "BucketAlreadyExists" in body:
        print("建桶: 已存在")
    else:
        sys.exit("建桶失败 %s\n%s" % (code, body[:400]))

    # 3) 上传
    raw = open(APK, "rb").read()
    md5 = hashlib.md5(raw).hexdigest()
    print("上传 %s  %d B  md5 %s" % (KEY, len(raw), md5))
    t0 = time.time()
    code, body = call("put", bhost, "/" + KEY, data=raw,
                      extra={"x-cos-acl": "public-read",
                             "Content-Type": "application/vnd.android.package-archive",
                             "Content-Length": str(len(raw))})
    if code != 200:
        sys.exit("上传失败 %s\n%s" % (code, body[:400]))
    print("上传: OK  %.1fs  (%.1f KB/s)" % (time.time() - t0, len(raw) / 1024 / max(time.time() - t0, .01)))

    # 4) 校验
    url = "https://%s/%s" % (bhost, KEY)
    req = urllib.request.Request(url, method="HEAD")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            size = int(r.headers.get("Content-Length") or 0)
            ct = r.headers.get("Content-Type")
        print("校验: HTTP 200  size=%d  type=%s  %s" % (size, ct, "OK" if size == len(raw) else "不一致!"))
    except urllib.error.HTTPError as e:
        sys.exit("校验失败 HTTP %s（公有读没生效？）" % e.code)

    print("\n直链:")
    print(url)


if __name__ == "__main__":
    main()
