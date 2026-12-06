"""只推后端：支付模块 + 累计签到统计，不动 Web / APK / version.json。

用法：
    DEPLOY_PASS=xxx python qa/deploy_backend_2021.py            # 预演（只读）
    DEPLOY_PASS=xxx python qa/deploy_backend_2021.py --apply     # 真推

安全设计（「旧的也要正常跑」）：
    1) 推之前把代码目录 + data/*.db 打成一个 tar，落在 /www/backup/
    2) 只覆盖代码文件，不碰 .env（避免把本地空值写上去把支付通道关掉）
    3) 重启后先验新接口，再逐个验旧接口；任一 5xx 立刻回滚并重启
    4) 不动 /update/version.json，线上已装用户不会被引导升级
"""
import base64
import os
import sys
import time
import warnings

import paramiko

warnings.filterwarnings("ignore")

HOST, USER = "175.24.230.58", "root"
PASS = os.environ.get("DEPLOY_PASS", "")
BACKEND = "/www/wwwroot/dorm-sign-auto"
SERVICE = "dorm-sign-auto"
PORT = 8805
STAMP = time.strftime("%Y%m%d%H%M%S")

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)
SRC = os.path.join(PROJ, "dorm-sign-auto")

BACKEND_FILES = [
    "app/main.py",
    "app/core/config.py",
    # 登出吊销：这两处不改的话，前端 2.0.23 的退出只会清本机，服务端令牌仍有效
    "app/core/security.py",
    "app/deps.py",
    "app/models/user.py",
    "app/api/v1/auth.py",
    # 传输层信封加密（2.0.24）
    "app/core/transfer_crypto.py",
    "app/api/v1/crypto.py",
    "app/models/pay_order.py",
    "app/crud/pay_order.py",
    "app/crud/sign_log.py",
    "app/schemas/pay.py",
    "app/services/ezfp.py",
    "app/services/plans.py",
    "app/services/subscription.py",
    "app/api/v1/pay.py",
    "app/api/v1/log.py",
]

# 私钥单独处理：先传密钥、再开开关，避免出现"开了加密却没有私钥"的窗口
KEY_FILES = [
    "keys/transfer_private.pem",
]

# 新接口：必须 200 才算部署成功
NEW_OK = [
    ("/api/pay/plans", (200,)),
    ("/api/crypto/pubkey", (200,)),
]

# 旧接口：只要不是 5xx 就算「旧的还活着」（401/403/404/422 都是正常业务响应）
OLD_ALIVE = [
    "/api/auth/me",
    "/api/schedules",
    "/api/logs",
    "/api/logs/stats",
    "/api/locations",
    "/api/feedback/mine",
    "/api/pay/membership",
]


def main() -> None:
    apply = "--apply" in sys.argv
    if not PASS:
        sys.exit("DEPLOY_PASS not set")

    for rel in BACKEND_FILES:
        p = os.path.join(SRC, rel)
        if not os.path.exists(p):
            sys.exit("missing local file: " + rel)
    for rel in KEY_FILES:
        p = os.path.join(SRC, rel)
        if not os.path.exists(p):
            sys.exit("missing local key: " + rel + "（先跑 qa/gen_transfer_key.py）")

    # 本地公钥指纹，用于确认服务器加载的是同一对密钥
    local_fp = ""
    pub_path = os.path.join(SRC, "keys", "transfer_public.b64")
    if os.path.exists(pub_path):
        import hashlib
        with open(pub_path, "r", encoding="utf-8") as f:
            local_fp = hashlib.sha256(base64.b64decode(f.read().strip())).hexdigest()

    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(HOST, 22, USER, PASS, timeout=20, banner_timeout=30,
                auth_timeout=20, look_for_keys=False, allow_agent=False)

    def run(cmd, timeout=240, quiet=False):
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

    def probe(paths):
        """逐个 curl 本地端口，返回 {path: code}"""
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
    print(run("systemctl is-active %s; echo ---; cd %s && md5sum %s 2>/dev/null | head -20; "
              "echo ---; ls -1 data/*.db 2>/dev/null; echo ---; grep -c '^EZFP_' .env 2>/dev/null || echo 0"
              % (SERVICE, BACKEND, " ".join(BACKEND_FILES)), quiet=True))

    before = probe([p for p, _ in NEW_OK] + OLD_ALIVE)
    print("部署前探针:", before)

    if not apply:
        print("\n[预演] 将上传 %d 个代码文件：" % len(BACKEND_FILES))
        for rel in BACKEND_FILES:
            n = os.path.getsize(os.path.join(SRC, rel))
            print("   %-34s %6d B" % (rel, n))
        print("[预演] 另传 %d 个密钥文件：" % len(KEY_FILES))
        for rel in KEY_FILES:
            n = os.path.getsize(os.path.join(SRC, rel))
            print("   %-34s %6d B" % (rel, n))
        print("[预演] .env 只 upsert TRANSFER_ENCRYPT_ENABLED=true，其余键不动")
        print("       本地公钥指纹：%s" % (local_fp[:32] or "(缺失)"))
        print("\n不传 APK / 不动 version.json。加 --apply 执行。")
        return

    backup = "/www/backup/backend-%s.tar.gz" % STAMP
    print("\n== 1) 备份代码 + 数据库 → %s ==" % backup)
    print(run(
        "mkdir -p /www/backup && tar czf %s -C /www/wwwroot %s 2>/dev/null; ls -lh %s | awk '{print $5, $9}'"
        % (backup, os.path.basename(BACKEND), backup)))

    print("== 2) 上传代码（不碰 .env）==")
    run("mkdir -p %s" % " ".join(
        os.path.join(BACKEND, os.path.dirname(rel)) for rel in BACKEND_FILES))
    for rel in BACKEND_FILES:
        with open(os.path.join(SRC, rel), "rb") as f:
            put_bytes("%s/%s" % (BACKEND, rel), f.read())
        print("   ↑", rel)

    print("== 2.1) 上传传输加密私钥（600 权限，先于开关）==")
    run("mkdir -p %s/keys" % BACKEND)
    for rel in KEY_FILES:
        with open(os.path.join(SRC, rel), "rb") as f:
            put_bytes("%s/%s" % (BACKEND, rel), f.read())
        run("chmod 600 %s/%s" % (BACKEND, rel))
        print("   ↑", rel)

    print("== 2.2) 开启传输加密开关（.env 仅 upsert 该键）==")
    print(run(
        "cd %s && cp -n .env .env.bak.%s 2>/dev/null || true; "
        "if grep -q '^TRANSFER_ENCRYPT_ENABLED=' .env; then "
        "  sed -i 's/^TRANSFER_ENCRYPT_ENABLED=.*/TRANSFER_ENCRYPT_ENABLED=true/' .env; "
        "else echo 'TRANSFER_ENCRYPT_ENABLED=true' >> .env; fi; "
        "grep '^TRANSFER_ENCRYPT_ENABLED=' .env"
        % (BACKEND, STAMP)))

    print("== 3) 重启并等待就绪 ==")
    print(run("systemctl restart %s; sleep 3; systemctl is-active %s || true" % (SERVICE, SERVICE)))

    ready = False
    for _ in range(30):
        codes = probe([p for p, _ in NEW_OK])
        if all(codes.get(p) in [str(c) for c in ok] for p, ok in NEW_OK):
            ready = True
            break
        time.sleep(1)

    if not ready:
        print("!! 新接口未就绪，开始回滚")
        print(run("systemctl is-active %s || true; journalctl -u %s -n 60 --no-pager || true"
                  % (SERVICE, SERVICE), quiet=True))
        print(run("tar xzf %s -C /www/wwwroot && systemctl restart %s && sleep 3 && systemctl is-active %s"
                  % (backup, SERVICE, SERVICE), quiet=True))
        after = probe([p for p, _ in NEW_OK] + OLD_ALIVE)
        print("回滚后探针:", after)
        sys.exit("部署失败，已回滚到 " + backup)

    print("== 4) 验新接口 ==")
    new = probe([p for p, _ in NEW_OK])
    for p, ok in NEW_OK:
        code = new.get(p)
        flag = "OK  " if code in [str(c) for c in ok] else "FAIL"
        print("  %s %-20s %s" % (flag, p, code))
        if flag == "FAIL":
            print("!! 回滚")
            print(run("tar xzf %s -C /www/wwwroot && systemctl restart %s && sleep 3" % (backup, SERVICE),
                      quiet=True))
            sys.exit("新接口校验失败，已回滚")

    print("== 4.1) 校验传输加密公钥 ==")
    pub_out = run("curl -s -m 8 http://127.0.0.1:%d/api/crypto/pubkey" % PORT, quiet=True)
    if not local_fp:
        print("  SKIP 本地无公钥文件，无法比对")
    elif local_fp in pub_out:
        print("  OK   指纹一致 %s" % local_fp[:32])
        if '"enabled":true' not in pub_out.replace(" ", ""):
            print("  WARN 接口返回 enabled=false，检查 .env 是否被覆盖")
    else:
        print("  WARN 指纹不一致！前端加密请求会 400 并降级明文（功能可用但未加密）")
        print("       本地：%s" % local_fp)
        print("       远端：%s" % pub_out[:300])

    print("== 5) 验旧接口（非 5xx 即视为存活）==")
    old = probe(OLD_ALIVE)
    dead = []
    for p in OLD_ALIVE:
        code = old.get(p, "ERR")
        bad = code in ("ERR", "000") or (code.isdigit() and int(code) >= 500)
        print("  %s %-24s %s" % ("FAIL" if bad else "OK  ", p, code))
        if bad:
            dead.append(p)
    if dead:
        print("!! 旧接口 %s 异常，回滚" % dead)
        print(run("tar xzf %s -C /www/wwwroot && systemctl restart %s && sleep 3 && systemctl is-active %s"
                  % (backup, SERVICE, SERVICE), quiet=True))
        sys.exit("旧接口受影响，已回滚")

    print("\n== 6) 收尾 ==")
    print(run("systemctl is-active %s; curl -s http://127.0.0.1:%d/api/pay/plans | head -c 400; echo"
              % (SERVICE, PORT), quiet=True))
    print("\n部署完成。回滚包：%s" % backup)
    print("回滚命令：tar xzf %s -C /www/wwwroot && systemctl restart %s" % (backup, SERVICE))


if __name__ == "__main__":
    main()
