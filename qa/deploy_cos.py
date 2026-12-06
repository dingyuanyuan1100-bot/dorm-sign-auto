# -*- coding: utf-8 -*-
"""把 APK 传到腾讯云 COS，拿到直链，并把 version.json 的 url 指过去。

为什么要有这个：CVM 出口只有约 3Mbps（实测 280 KB/s），强更当天并发下载会
把签到 API 一起拖死。APK 放 COS 走对象存储带宽，不占 CVM 出口。

用法（四个值从环境变量读，不落盘）：
    COS_SECRET_ID=xxx COS_SECRET_KEY=xxx COS_BUCKET=dorm-1250000000 \
    COS_REGION=ap-shanghai python qa/deploy_cos.py            # 只上传 + 验证
    ... python qa/deploy_cos.py --apply                       # 上传 + 改 version.json + 推到服务器

注意：
  - 桶名必须带 APPID 后缀，如 dorm-1250000000
  - 只用 COS XML API 的 HMAC-SHA1 签名，不装 SDK
  - 对象设 public-read（App 用系统浏览器下载，不需要 CORS）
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

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)
APK = os.path.join(PROJ, "dorm-app", "dist-apk", "dorm-sign-2.0.25-release.apk")
MANIFEST = os.path.join(PROJ, "deploy", "version.json")
OBJECT_KEY = "update/dorm-sign-2.0.25-release.apk"

AK = os.environ.get("COS_SECRET_ID", "").strip()
SK = os.environ.get("COS_SECRET_KEY", "").strip()
BUCKET = os.environ.get("COS_BUCKET", "").strip()
REGION = os.environ.get("COS_REGION", "ap-shanghai").strip()
HOST = "%s.cos.%s.myqcloud.com" % (BUCKET, REGION)


def _hmac(key: str, msg: str) -> str:
    return hmac.new(key.encode(), msg.encode(), hashlib.sha1).hexdigest()


def _sha1(s: str) -> str:
    return hashlib.sha1(s.encode()).hexdigest()


def sign(method: str, path: str, header_list: list[str]) -> str:
    """COS XML API 签名：signKey 用 keyTime 派生，再签 http_string。"""
    now = int(time.time())
    key_time = "%d;%d" % (now - 60, now + 3600)
    sign_key = _hmac(SK, key_time)

    # 参与签名的头必须小写且按字典序
    hdrs = sorted(header_list)
    header_str = "&".join("%s=%s" % (h.lower(), "") for h in hdrs)
    http_string = "%s\n%s\n\n%s\n" % (method.lower(), path, header_str)
    string_to_sign = "sha1\n%s\n%s\n" % (key_time, _sha1(http_string))
    sig = _hmac(sign_key, string_to_sign)

    return (
        "q-sign-algorithm=sha1&q-ak=%s&q-sign-time=%s&q-key-time=%s"
        "&q-header-list=%s&q-url-param-list=&q-signature=%s"
        % (AK, key_time, key_time, ",".join(h.lower() for h in hdrs), sig)
    )


def ensure_bucket() -> str:
    """建桶（已存在则跳过）。绕开控制台的角色授权链路，直接用 API。"""
    auth = sign("put", "/", ["host"])
    req = urllib.request.Request(
        "https://%s/" % HOST,
        data=b"",
        method="PUT",
        headers={
            "Host": HOST,
            "Authorization": auth,
            "x-cos-acl": "public-read",
            "Content-Length": "0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return "已创建 HTTP %s" % r.status
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:400]
        if e.code == 409 or "BucketAlreadyOwnedByYou" in body or "BucketAlreadyExists" in body:
            return "已存在，跳过"
        raise SystemExit("建桶失败 %s\n%s" % (e.code, body))


def put_object(data: bytes) -> str:
    path = "/" + OBJECT_KEY
    auth = sign("put", path, ["host"])
    req = urllib.request.Request(
        "https://%s%s" % (HOST, path),
        data=data,
        method="PUT",
        headers={
            "Host": HOST,
            "Authorization": auth,
            "x-cos-acl": "public-read",
            "Content-Type": "application/vnd.android.package-archive",
            "Content-Length": str(len(data)),
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return "HTTP %s" % r.status
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:400]
        raise SystemExit("上传失败 %s\n%s" % (e.code, body))


def head_object(url: str) -> tuple[int, int]:
    req = urllib.request.Request(url, method="HEAD")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, int(r.headers.get("Content-Length") or 0)
    except urllib.error.HTTPError as e:
        return e.code, 0


def main() -> None:
    apply = "--apply" in sys.argv
    missing = [k for k, v in
               [("COS_SECRET_ID", AK), ("COS_SECRET_KEY", SK), ("COS_BUCKET", BUCKET)] if not v]
    if missing:
        raise SystemExit("缺少环境变量：" + ", ".join(missing))
    if not os.path.exists(APK):
        raise SystemExit("找不到 APK：" + APK)

    raw = open(APK, "rb").read()
    md5 = hashlib.md5(raw).hexdigest()
    url = "https://%s/%s" % (HOST, OBJECT_KEY)
    print("本地 APK  %d B  md5 %s" % (len(raw), md5))
    print("目标桶    %s  (%s)" % (BUCKET, REGION))
    print("对象地址  %s" % url)

    if not apply:
        print("\n[预演] 加 --apply 才真正上传。")
        return

    print("\n1) 建桶（public-read，已存在则跳过）...")
    print("   ", ensure_bucket())

    print("2) 上传 ...")
    print("   ", put_object(raw))

    print("3) 校验对象...")
    code, size = head_object(url)
    ok = code == 200 and size == len(raw)
    print("   HEAD %s  size=%d  %s" % (code, size, "OK" if ok else "不一致！"))
    if not ok:
        raise SystemExit("对象校验失败，不改 version.json")

    print("4) 改 version.json 的 url ...")
    with open(MANIFEST, "r", encoding="utf-8") as f:
        man = json.load(f)
    old = man.get("url")
    man["url"] = url
    with open(MANIFEST, "w", encoding="utf-8") as f:
        json.dump(man, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("   %s\n-> %s" % (old, url))

    print("\n5) 推到服务器 /update/version.json ...")
    try:
        import paramiko
    except ImportError:
        raise SystemExit("缺 paramiko，手动上传 deploy/version.json 到 /www/wwwroot/dorm-app-web/update/")
    pw = os.environ.get("DEPLOY_PASS", "")
    if not pw:
        print("   未设置 DEPLOY_PASS，跳过自动推送；请手动上传 deploy/version.json")
        return
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect("175.24.230.58", 22, "root", pw, timeout=20,
              look_for_keys=False, allow_agent=False)
    sftp = c.open_sftp()
    sftp.put(MANIFEST, "/www/wwwroot/dorm-app-web/update/version.json")
    sftp.close()
    c.exec_command("chmod 664 /www/wwwroot/dorm-app-web/update/version.json")[1].channel.recv_exit_status()
    c.close()
    print("   OK")

    print("\n6) 外网复核 ...")
    req = urllib.request.Request("https://www.wuxianshitu.icu/update/version.json?t=%d" % int(time.time()))
    with urllib.request.urlopen(req, timeout=20) as r:
        live = json.load(r)
    print("   线上 url:", live["url"])
    print("   一致" if live["url"] == url else "   不一致，检查 nginx 缓存")


if __name__ == "__main__":
    main()
