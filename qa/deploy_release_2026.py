"""发布 2.0.25：后端（含签到付费墙 + 延迟强制更新）+ APK + version.json

用法：
    DEPLOY_PASS=xxx python qa/deploy_release_2026.py              # 预演（只读，只打印计划）
    DEPLOY_PASS=xxx python qa/deploy_release_2026.py --apply       # 真推

顺序（每一步都能单独失败并回滚）：
    0) 打印现状（服务状态 / .env 关键项 / 磁盘）
    1) 备份代码 + 数据库 → /www/backup/
    2) 上传后端代码（含新增 services/paywall.py、services/force_update.py）
    3) 上传传输加密私钥，upsert .env（付费墙时间、强制更新时间、加密开关）
    4) 重启并等就绪，验新接口 / 验旧接口，失败自动回滚
    5) 上传 APK 到 /update/
    6) 备份并替换 version.json（force 仍为 false，到点由服务端翻转）
    7) 复核线上清单与安装包可达

时间开关都在 .env 里，改时间不需要重新发版：
    PAYWALL_START_AT   到点后「签到」才开始校验订阅
    FORCE_UPDATE_AT    到点后 version.json 的 force 自动变 true
"""
import base64
import hashlib
import json
import os
import sys
import time
import warnings

import paramiko

warnings.filterwarnings("ignore")

HOST, USER = "175.24.230.58", "root"
PASS = os.environ.get("DEPLOY_PASS", "")
BACKEND = "/www/wwwroot/dorm-sign-auto"
WEBROOT = "/www/wwwroot/dorm-app-web"
UPDIR = WEBROOT + "/update"
SERVICE = "dorm-sign-auto"
PORT = 8805
DOMAIN = "www.wuxianshitu.icu"
STAMP = time.strftime("%Y%m%d%H%M%S")

# 到点时间：现在 +1 天。改这里或直接改服务器 .env 都行。
START_AT = os.environ.get("PAYWALL_START_AT", "2026-12-07T15:30:00")
FORCE_AT = os.environ.get("FORCE_UPDATE_AT", START_AT)

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)
SRC = os.path.join(PROJ, "dorm-sign-auto")
APK = os.path.join(PROJ, "dorm-app", "dist-apk", "dorm-sign-2.0.25-release.apk")
MANIFEST = os.path.join(PROJ, "deploy", "version.json")

BACKEND_FILES = [
    "app/main.py",
    "app/core/config.py",
    "app/core/security.py",
    "app/core/transfer_crypto.py",
    "app/deps.py",
    "app/models/user.py",
    "app/models/pay_order.py",
    "app/api/v1/auth.py",
    "app/api/v1/crypto.py",
    "app/api/v1/schedule.py",
    "app/api/v1/pay.py",
    "app/api/v1/log.py",
    "app/crud/pay_order.py",
    "app/crud/sign_log.py",
    "app/schemas/pay.py",
    "app/services/ezfp.py",
    "app/services/plans.py",
    "app/services/subscription.py",
    "app/services/scheduler.py",
    # 本轮新增
    "app/services/paywall.py",
    "app/services/force_update.py",
]

KEY_FILES = ["keys/transfer_private.pem"]

# 必须 200 才算部署成功
NEW_OK = [
    ("/api/pay/plans", (200,)),
    ("/api/pay/paywall", (200,)),
    ("/api/crypto/pubkey", (200,)),
]

# 非 5xx 即视为「旧的还活着」（401/403/404/422 都是正常业务响应）
OLD_ALIVE = [
    "/api/auth/me",
    "/api/schedules",
    "/api/logs",
    "/api/logs/stats",
    "/api/locations",
    "/api/pay/membership",
]


def main() -> None:
    apply = "--apply" in sys.argv
    if not PASS:
        sys.exit("DEPLOY_PASS not set")

    for rel in BACKEND_FILES:
        if not os.path.exists(os.path.join(SRC, rel)):
            sys.exit("missing local file: " + rel)
    for rel in KEY_FILES:
        if not os.path.exists(os.path.join(SRC, rel)):
            sys.exit("missing local key: " + rel)
    for p in (APK, MANIFEST):
        if not os.path.exists(p):
            sys.exit("missing artifact: " + p)

    with open(MANIFEST, "r", encoding="utf-8") as f:
        manifest = json.load(f)
    apk_size = os.path.getsize(APK)
    with open(APK, "rb") as f:
        apk_md5 = hashlib.md5(f.read()).hexdigest()

    local_fp = ""
    pub_path = os.path.join(SRC, "keys", "transfer_public.b64")
    if os.path.exists(pub_path):
        with open(pub_path, "r", encoding="utf-8") as f:
            local_fp = hashlib.sha256(base64.b64decode(f.read().strip())).hexdigest()

    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(HOST, 22, USER, PASS, timeout=20, banner_timeout=30,
                auth_timeout=20, look_for_keys=False, allow_agent=False)

    def run(cmd, timeout=300, quiet=False):
        _i, o, e = cli.exec_command(cmd, timeout=timeout)
        out = o.read().decode(errors="replace")
        err = e.read().decode(errors="replace")
        rc = o.channel.recv_exit_status()
        if rc != 0 and not quiet:
            raise RuntimeError("remote failed(%s): %s\n%s\n%s" % (rc, cmd, out, err))
        return out if rc == 0 else (out + err)

    def put_bytes(remote, data, timeout=900):
        tmp = remote + ".b64"
        b64 = base64.b64encode(data).decode()
        _i, o, _e = cli.exec_command("cat > " + tmp, timeout=timeout)
        w = o.channel.makefile("wb")
        for k in range(0, len(b64), 262144):
            w.write(b64[k:k + 262144].encode())
        w.flush()
        w.channel.shutdown_write()
        w.close()
        if o.channel.recv_exit_status() != 0:
            raise RuntimeError("upload failed: " + remote)
        run("base64 -d %s > %s && rm -f %s" % (tmp, remote, tmp), timeout=timeout)

    def put_file(local, remote, timeout=900):
        """大文件走 sftp，比 base64 稳。"""
        sftp = cli.open_sftp()
        try:
            sftp.put(local, remote, confirm=True)
        finally:
            sftp.close()

    def probe(paths):
        cmd = "; ".join(
            "printf '%%s ' %s; curl -s -o /dev/null -m 6 -w '%%{http_code}\\n' http://127.0.0.1:%d%s || echo ERR"
            % (p, PORT, p) for p in paths
        )
        out = run(cmd, quiet=True)
        res = {}
        for line in out.strip().splitlines():
            parts = line.split()
            if len(parts) == 2:
                res[parts[0]] = parts[1]
        return res

    print("== 0) 现状 ==")
    print(run(
        "systemctl is-active %s; echo '--- user ---'; systemctl show -p User --value %s; "
        "echo '--- env ---'; grep -E '^(SCHEDULER_ENABLED|EZFP_ENABLED|TRANSFER_ENCRYPT_ENABLED|PAYWALL_|FORCE_UPDATE_)' %s/.env 2>/dev/null; "
        "echo '--- disk ---'; df -h /www | tail -1"
        % (SERVICE, SERVICE, BACKEND), quiet=True))
    print("--- 服务启动日志（最近 3 行）---")
    print(run("journalctl -u %s -n 3 --no-pager | tail -3" % SERVICE, quiet=True))

    before = probe([p for p, _ in NEW_OK] + OLD_ALIVE)
    print("部署前探针:", before)

    if not apply:
        print("\n[预演] 后端文件 %d 个：" % len(BACKEND_FILES))
        for rel in BACKEND_FILES:
            print("   %-40s %6d B" % (rel, os.path.getsize(os.path.join(SRC, rel))))
        print("[预演] 私钥 %s" % KEY_FILES[0])
        print("[预演] .env 将 upsert：")
        print("   TRANSFER_ENCRYPT_ENABLED=true")
        print("   PAYWALL_ENABLED=true")
        print("   PAYWALL_START_AT=%s" % START_AT)
        print("   FORCE_UPDATE_AT=%s" % FORCE_AT)
        print("   UPDATE_MANIFEST_PATH=%s/version.json" % UPDIR)
        print("[预演] APK：%s  %d B  md5 %s" % (os.path.basename(APK), apk_size, apk_md5))
        print("[预演] version.json：v%s (code %s) force=%s forceAfter=%s"
              % (manifest["version"], manifest["versionCode"],
                 manifest["force"], manifest.get("forceAfter")))
        print("       更新地址：%s" % manifest["url"])
        print("\n加 --apply 执行。")
        return

    backup = "/www/backup/release-%s.tar.gz" % STAMP
    print("\n== 1) 备份代码 + 数据库 → %s ==" % backup)
    print(run(
        "mkdir -p /www/backup && tar czf %s -C /www/wwwroot %s 2>/dev/null; "
        "cp -n %s/version.json %s/version.json.bak.%s 2>/dev/null || true; "
        "ls -lh %s | awk '{print $5, $9}'"
        % (backup, os.path.basename(BACKEND), UPDIR, UPDIR, STAMP, backup)))

    print("== 2) 上传后端代码 ==")
    run("mkdir -p %s" % " ".join(
        os.path.join(BACKEND, os.path.dirname(rel)) for rel in BACKEND_FILES))
    for rel in BACKEND_FILES:
        with open(os.path.join(SRC, rel), "rb") as f:
            put_bytes("%s/%s" % (BACKEND, rel), f.read())
        print("   ↑", rel)

    print("== 3) 私钥 + .env 开关 ==")
    run("mkdir -p %s/keys" % BACKEND)
    for rel in KEY_FILES:
        with open(os.path.join(SRC, rel), "rb") as f:
            put_bytes("%s/%s" % (BACKEND, rel), f.read())
        run("chmod 600 %s/%s" % (BACKEND, rel))
        print("   ↑", rel)

    def upsert(key, value):
        return (
            "if grep -q '^%s=' .env; then sed -i 's|^%s=.*|%s=%s|' .env; "
            "else echo '%s=%s' >> .env; fi; " % (key, key, key, value, key, value)
        )

    env_cmd = "cd %s && cp -n .env .env.bak.%s 2>/dev/null || true; " % (BACKEND, STAMP)
    env_cmd += upsert("TRANSFER_ENCRYPT_ENABLED", "true")
    env_cmd += upsert("PAYWALL_ENABLED", "true")
    env_cmd += upsert("PAYWALL_START_AT", START_AT)
    env_cmd += upsert("FORCE_UPDATE_AT", FORCE_AT)
    env_cmd += upsert("UPDATE_MANIFEST_PATH", "%s/version.json" % UPDIR)
    env_cmd += "grep -E '^(TRANSFER_ENCRYPT_ENABLED|PAYWALL_|FORCE_UPDATE_)' .env"
    print(run(env_cmd))

    print("== 4) 重启并等就绪 ==")
    print(run("systemctl restart %s; sleep 3; systemctl is-active %s || true" % (SERVICE, SERVICE)))

    ready = False
    for _ in range(30):
        codes = probe([p for p, _ in NEW_OK])
        if all(codes.get(p) in [str(c) for c in ok] for p, ok in NEW_OK):
            ready = True
            break
        time.sleep(1)

    if not ready:
        print("!! 新接口未就绪，回滚")
        print(run("journalctl -u %s -n 60 --no-pager || true" % SERVICE, quiet=True))
        print(run("tar xzf %s -C /www/wwwroot && systemctl restart %s && sleep 3 && systemctl is-active %s"
                  % (backup, SERVICE, SERVICE), quiet=True))
        sys.exit("部署失败，已回滚")

    print("== 4.1) 校验付费墙时间窗 ==")
    wall = run("curl -s -m 8 http://127.0.0.1:%d/api/pay/paywall" % PORT, quiet=True)
    print("   ", wall[:300])
    try:
        w = json.loads(wall)["data"]
        ok_wall = (w["enabled"] is True and w["enforced"] is False
                   and str(w["start_at"]).replace("T", " ") == START_AT.replace("T", " "))
        print("   ", "OK   缓冲期内不校验" if ok_wall else "WARN 时间窗与预期不符")
    except Exception as e:
        print("   WARN 解析失败:", e)

    print("== 4.2) 校验传输加密公钥 ==")
    pub_out = run("curl -s -m 8 http://127.0.0.1:%d/api/crypto/pubkey" % PORT, quiet=True)
    if not local_fp:
        print("   SKIP 本地无公钥文件")
    elif local_fp in pub_out:
        print("   OK   指纹一致", local_fp[:32])
    else:
        print("   WARN 指纹不一致，前端加密会降级明文")

    print("== 4.3) 验旧接口 ==")
    old = probe(OLD_ALIVE)
    dead = []
    for p in OLD_ALIVE:
        code = old.get(p, "ERR")
        bad = code in ("ERR", "000") or (code.isdigit() and int(code) >= 500)
        print("  %s %-24s %s" % ("FAIL" if bad else "OK  ", p, code))
        if bad:
            dead.append(p)
    if dead:
        print("!! 旧接口异常 %s，回滚" % dead)
        print(run("tar xzf %s -C /www/wwwroot && systemctl restart %s && sleep 3" % (backup, SERVICE),
                  quiet=True))
        sys.exit("旧接口受影响，已回滚")

    print("== 5) 上传 APK ==")
    run("mkdir -p %s" % UPDIR)
    remote_apk = "%s/%s" % (UPDIR, os.path.basename(APK))
    put_file(APK, remote_apk)
    run("chmod 644 %s" % remote_apk)
    got = run("stat -c %%s %s" % remote_apk, quiet=True).strip()
    print("   远端 %s B（本地 %s B）%s" % (got, apk_size, "OK" if got == str(apk_size) else "SIZE_MISMATCH"))

    print("== 6) 替换 version.json ==")
    put_bytes("%s/version.json" % UPDIR, open(MANIFEST, "rb").read())
    # 服务端到点要能改写这个文件（force_update），所以给服务运行用户可写
    run("chmod 664 %s/version.json" % UPDIR)
    svc_user = run("systemctl show -p User --value %s" % SERVICE, quiet=True).strip()
    if svc_user and svc_user not in ("root", ""):
        run("chown %s %s/version.json %s || true" % (svc_user, UPDIR, UPDIR), quiet=True)
        print("   已把 version.json 归属改为服务用户：", svc_user)
    else:
        print("   服务以 root 运行，无需改归属")

    print("== 7) 复核线上可达 ==")
    print(run(
        "echo '--- 清单 ---'; curl -s -m 8 -H 'Host: %s' http://127.0.0.1/update/version.json | head -c 400; echo; "
        "echo '--- APK 头 ---'; curl -s -o /dev/null -m 10 -w 'code=%%{http_code} size=%%{size_download}\\n' "
        "-H 'Host: %s' http://127.0.0.1/update/%s"
        % (DOMAIN, DOMAIN, os.path.basename(APK)), quiet=True))

    print("\n部署完成。")
    print("  回滚代码：tar xzf %s -C /www/wwwroot && systemctl restart %s" % (backup, SERVICE))
    print("  回滚清单：cp %s/version.json.bak.%s %s/version.json" % (UPDIR, STAMP, UPDIR))
    print("  改时间：  vi %s/.env 改 PAYWALL_START_AT / FORCE_UPDATE_AT 后 systemctl restart %s"
          % (BACKEND, SERVICE))


if __name__ == "__main__":
    main()
