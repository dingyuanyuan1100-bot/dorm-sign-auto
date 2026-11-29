# -*- coding: utf-8 -*-
"""把单个 APK 上传到服务器 /test/ 通道，仅给直链，不打标签、不发 Release。

用法：DEPLOY_PASS=xxx python qa/upload_single_apk.py <本地路径> [远端文件名]
默认远端文件名 game-body.apk。
"""
import hashlib
import os
import sys
import time
import warnings

import paramiko

warnings.filterwarnings("ignore")

HOST = "175.24.230.58"
USER = "root"
PASS = os.environ.get("DEPLOY_PASS")
TEST_DIR = "/www/wwwroot/dorm-app-web/test"

if len(sys.argv) < 2:
    sys.exit("usage: DEPLOY_PASS=xxx python qa/upload_single_apk.py <local_file> [remote_name]")
LOCAL = os.path.abspath(sys.argv[1])
NAME = sys.argv[2] if len(sys.argv) > 2 else "game-body.apk"
if not PASS:
    sys.exit("DEPLOY_PASS not set")
if not os.path.exists(LOCAL):
    sys.exit("missing: " + LOCAL)

size = os.path.getsize(LOCAL)
print("== 本地文件 ==", LOCAL)
print("== 大小 ==", "%.2f MB" % (size / 1e6))


def md5_of(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            b = f.read(4 * 1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


md5 = md5_of(LOCAL)
print("== 本地 md5 ==", md5)

cli = paramiko.SSHClient()
cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
cli.connect(HOST, 22, USER, PASS, timeout=20, banner_timeout=30,
            auth_timeout=20, look_for_keys=False, allow_agent=False)


def run(cmd, timeout=120):
    _, o, e = cli.exec_command(cmd, timeout=timeout)
    return o.read().decode(errors="replace") + e.read().decode(errors="replace")


print("== 服务器磁盘 ==")
print(run("df -h /www/wwwroot | tail -1").strip())

sftp = cli.open_sftp()
remote = "%s/%s" % (TEST_DIR, NAME)
start = time.time()
last = [0]


def progress(sent, total):
    pct = int(sent * 100 / total)
    if pct >= last[0] + 10 or pct == 100:
        last[0] = pct
        print("  上传 %3d%%  %.1f MB / %.1f MB  %.1fs" % (
            pct, sent / 1e6, total / 1e6, time.time() - start))


sftp.put(LOCAL, remote, callback=progress)
sftp.close()
print("== 上传耗时 ==", "%.1fs" % (time.time() - start))

print("== 远端校验 ==")
print(run("md5sum %s; ls -l %s; chown nginx:nginx %s" % (remote, remote, remote), timeout=300).strip())

print("== 回环 Range 请求 ==")
print(run("curl -s -o /dev/null -w '%%{http_code} %%{size_download} %%{content_type}' "
          "-r 0-1023 https://%s/test/%s --resolve %s:443:127.0.0.1 -k" % (HOST, NAME, HOST)).strip())

cli.close()
print("\n下载地址：")
print("  https://www.wuxianshitu.icu/test/%s" % NAME)
print("  https://%s/test/%s" % (HOST, NAME))
