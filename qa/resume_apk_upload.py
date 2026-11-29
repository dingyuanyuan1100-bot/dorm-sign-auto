# -*- coding: utf-8 -*-
"""分段续传单个 APK 到服务器 /test/，连接断开后从实际断点继续。

用法：DEPLOY_PASS=xxx python qa/resume_apk_upload.py <本地路径> [远端文件名]
"""
import hashlib
import os
import sys
import time
import warnings

import paramiko

warnings.filterwarnings("ignore")

HOST, USER = "175.24.230.58", "root"
PASS = os.environ.get("DEPLOY_PASS")
TEST_DIR = "/www/wwwroot/dorm-app-web/test"
CHUNK = int(os.environ.get("UPLOAD_CHUNK_MB", "96")) * 1024 * 1024
MAX_STALL = 12

if len(sys.argv) < 2:
    sys.exit("usage: DEPLOY_PASS=xxx python qa/resume_apk_upload.py <local> [remote_name]")
LOCAL = os.path.abspath(sys.argv[1])
NAME = sys.argv[2] if len(sys.argv) > 2 else "game-body.apk"
REMOTE = "%s/%s" % (TEST_DIR, NAME)
if not PASS:
    sys.exit("DEPLOY_PASS not set")
if not os.path.exists(LOCAL):
    sys.exit("missing: " + LOCAL)

TOTAL = os.path.getsize(LOCAL)


def md5_of(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            b = f.read(8 * 1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def connect():
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, 22, USER, PASS, timeout=20, banner_timeout=30,
              auth_timeout=20, look_for_keys=False, allow_agent=False)
    return c


def size_remote():
    c = connect()
    try:
        sftp = c.open_sftp()
        try:
            return sftp.stat(REMOTE).st_size
        finally:
            sftp.close()
    finally:
        c.close()


def append(data):
    c = connect()
    try:
        sftp = c.open_sftp()
        try:
            with sftp.open(REMOTE, "a") as f:
                f.write(data)
        finally:
            sftp.close()
    finally:
        c.close()


def run(cmd, timeout=300):
    c = connect()
    try:
        _, o, e = c.exec_command(cmd, timeout=timeout)
        return o.read().decode(errors="replace") + e.read().decode(errors="replace")
    finally:
        c.close()


def main():
    local_md5 = md5_of(LOCAL)
    print("== 本地大小 ==", TOTAL, "md5", local_md5, flush=True)
    remote_size = size_remote()
    print("== 起始断点 ==", remote_size, "剩余", TOTAL - remote_size, flush=True)
    if remote_size > TOTAL:
        sys.exit("远端文件大于本地，终止")
    if remote_size == TOTAL:
        print("远端大小已等于本地，跳过传输", flush=True)

    stall = 0
    start = time.time()
    while remote_size < TOTAL:
        n = min(CHUNK, TOTAL - remote_size)
        with open(LOCAL, "rb") as f:
            f.seek(remote_size)
            data = f.read(n)
        if not data:
            sys.exit("本地读取为空，终止")
        try:
            append(data)
        except Exception as ex:
            print("  连接中断，重取断点：%s" % type(ex).__name__, flush=True)
        new_size = size_remote()
        if new_size <= remote_size:
            stall += 1
            if stall >= MAX_STALL:
                sys.exit("连续 %d 次无进展，终止" % MAX_STALL)
        else:
            stall = 0
        remote_size = new_size
        pct = remote_size * 100 / TOTAL
        print("  进度 %.1f%%  %d / %d B  耗时 %.0fs" % (
            pct, remote_size, TOTAL, time.time() - start), flush=True)

    print("== 远端 md5 校验 ==", flush=True)
    print(run("md5sum %s; ls -l %s; chown nginx:nginx %s" % (REMOTE, REMOTE, REMOTE)).strip(), flush=True)
    print("== 回环 Range ==", flush=True)
    print(run("curl -s -o /dev/null -w '%%{http_code} %%{size_download} %%{content_type}' "
              "-r 0-1023 https://%s/test/%s --resolve %s:443:127.0.0.1 -k" % (HOST, NAME, HOST)).strip(), flush=True)
    print("\n下载地址：https://www.wuxianshitu.icu/test/%s" % NAME, flush=True)
    print("备用地址：https://%s/test/%s" % (HOST, NAME), flush=True)


if __name__ == "__main__":
    main()
