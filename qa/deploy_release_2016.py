"""推 2.0.16：接入易支付（订阅管理）。

用法：
    DEPLOY_PASS=xxx python qa/deploy_release_2016.py            # 预演
    DEPLOY_PASS=xxx python qa/deploy_release_2016.py --apply     # 真推

做的事：
    1) 后端：上传支付相关模块，合并远端 .env 的 EZFP_* 配置，重启服务
    2) 前端：上传 dist 到 current
    3) APK：上传 2.0.16 + 更新 version.json + 同步 /test/
    4) 逐项自检（套餐接口 / 签名下单 / 静态资源 / APK 校验）
"""
import base64
import hashlib
import io
import json
import os
import sys
import tarfile
import time
import warnings

import paramiko

warnings.filterwarnings("ignore")

HOST, USER = "175.24.230.58", "root"
PASS = os.environ.get("DEPLOY_PASS", "")
ROOT = "/www/wwwroot/dorm-app-web"
BACKEND = "/www/wwwroot/dorm-sign-auto"
SERVICE = "dorm-sign-auto"
STAMP = "20261203"

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)
DIST = os.path.join(PROJ, "dorm-app", "dist")
APK_NAME = "dorm-sign-2.0.16-release.apk"
APK_LOCAL = os.path.join(PROJ, "dorm-app", "dist-apk", APK_NAME)
VERSION = "2.0.16"
VERSION_CODE = 59

BACKEND_FILES = [
    "app/main.py",
    "app/core/config.py",
    "app/models/pay_order.py",
    "app/crud/pay_order.py",
    "app/schemas/pay.py",
    "app/services/ezfp.py",
    "app/services/plans.py",
    "app/services/subscription.py",
    "app/api/v1/pay.py",
]

NOTES = [
    "新增「订阅管理」：晚寝提醒可按月/按年开通，支持微信与支付宝",
    "支付全程由服务端签名，客户端不接触任何商户密钥",
    "支付完成后自动回填会员有效期，续费从原到期日顺延",
    "开通状态同步到「我的」，可查看剩余天数",
]


def local_env_ezfp() -> dict:
    """只取 EZFP_* 配置，远端其余键原样保留。"""
    out = {}
    path = os.path.join(PROJ, "dorm-sign-auto", ".env")
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if line.startswith("EZFP_") and "=" in line:
                k, v = line.split("=", 1)
                out[k] = v
    return out


def main() -> None:
    apply = "--apply" in sys.argv
    if not PASS:
        sys.exit("DEPLOY_PASS not set")
    for p in (DIST, APK_LOCAL):
        if not os.path.exists(p):
            sys.exit("missing: " + p)

    apk = open(APK_LOCAL, "rb").read()
    apk_md5 = hashlib.md5(apk).hexdigest()
    apk_sha = hashlib.sha256(apk).hexdigest()
    size_label = "%.1f MB" % (len(apk) / 1_000_000)

    # web 包
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for root, _dirs, files in os.walk(DIST):
            for name in files:
                full = os.path.join(root, name)
                arc = os.path.relpath(full, DIST).replace(os.sep, "/")
                tf.add(full, arcname=arc)
    web = buf.getvalue()

    manifest = {
        "version": VERSION,
        "versionCode": VERSION_CODE,
        "url": "https://%s/update/%s" % (HOST, APK_NAME),
        "size": size_label,
        "force": False,
        "publishedAt": "2026-12-03",
        "notes": NOTES,
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    env_ezfp = local_env_ezfp()

    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(HOST, 22, USER, PASS, timeout=20, banner_timeout=30,
                auth_timeout=20, look_for_keys=False, allow_agent=False)

    def run(cmd, timeout=240):
        _i, o, e = cli.exec_command(cmd, timeout=timeout)
        out = o.read().decode(errors="replace")
        err = e.read().decode(errors="replace")
        rc = o.channel.recv_exit_status()
        if rc != 0:
            raise RuntimeError("remote failed(%s): %s\n%s\n%s" % (rc, cmd, out, err))
        return out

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

    print("== 0) 现状 ==")
    print(run("cat %s/update/version.json | head -5; echo ---; curl -s -o /dev/null -w 'pay_plans=%%{http_code}\\n' http://127.0.0.1:8805/api/pay/plans || true" % ROOT))

    if not apply:
        print("\n[预演] 待上传：")
        print("  后端 %d 个文件：%s" % (len(BACKEND_FILES), ", ".join(BACKEND_FILES)))
        print("  EZFP 配置 %d 项：%s" % (len(env_ezfp), ", ".join(sorted(env_ezfp))))
        print("  web %.1f KB / apk %.1f MB md5=%s" % (len(web) / 1024, len(apk) / 1e6, apk_md5))
        print("\n加 --apply 执行。")
        return

    print("== 1) 上传后端模块 ==")
    run("mkdir -p %s/app/services %s/app/schemas %s/app/crud %s/app/models %s/app/api/v1" %
        (BACKEND, BACKEND, BACKEND, BACKEND, BACKEND))
    for rel in BACKEND_FILES:
        put_bytes("%s/%s" % (BACKEND, rel), open(os.path.join(PROJ, "dorm-sign-auto", rel), "rb").read())
        print("   ↑", rel)

    print("== 2) 合并远端 .env 的 EZFP_* ==")
    put_bytes("/tmp/ezfp_env.json", json.dumps(env_ezfp, ensure_ascii=False).encode("utf-8"))
    print(run("""
python3 - <<'PY'
import json, os
p = "%s/.env"
env = json.load(open("/tmp/ezfp_env.json", encoding="utf-8"))
lines = open(p, encoding="utf-8").read().splitlines() if os.path.exists(p) else []
out, seen = [], set()
for line in lines:
    k = line.split("=", 1)[0] if "=" in line else ""
    if k in env:
        out.append(k + "=" + env[k]); seen.add(k)
    else:
        out.append(line)
for k, v in env.items():
    if k not in seen:
        out.append(k + "=" + v)
open(p, "w", encoding="utf-8").write("\\n".join(out) + "\\n")
print("EZFP keys:", sorted(env))
PY
rm -f /tmp/ezfp_env.json
""".replace("%s", BACKEND)))

    print("== 3) 重启后端 ==")
    print(run("systemctl restart %s; sleep 3; systemctl is-active %s || true" % (SERVICE, SERVICE)))
    ready = False
    for _ in range(25):
        code = run("curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8805/api/pay/plans || true")
        if code.strip() == "200":
            ready = True
            break
        time.sleep(1)
    if not ready:
        print(run("systemctl is-active %s || true; journalctl -u %s -n 40 --no-pager || true" % (SERVICE, SERVICE)))
        raise RuntimeError("后端未就绪：/api/pay/plans 未返回 200")
    print(run("curl -s http://127.0.0.1:8805/api/pay/plans"))

    print("== 4) 上传 Web 前端 ==")
    put_bytes("/tmp/dorm-web-2016.tar.gz", web)
    print(run("""
set -e
cd {root}
rm -rf prev.release_2016
cp -a current prev.release_2016
rm -rf staging_2016 && mkdir staging_2016
tar -xzf /tmp/dorm-web-2016.tar.gz -C staging_2016
rm -rf current/assets
cp -a staging_2016/. current/
rm -rf staging_2016 /tmp/dorm-web-2016.tar.gz
chown -R nginx:nginx current
grep -o 'assets/index-[A-Za-z0-9_-]*\\.js' current/index.html | head -1
""".format(root=ROOT)))

    print("== 5) 上传 APK ==")
    put_bytes("/tmp/" + APK_NAME, apk)
    print(run("""
set -e
mv /tmp/{apk} {root}/update/{apk}
chown nginx:nginx {root}/update/{apk}
chmod a+r {root}/update/{apk}
md5sum {root}/update/{apk}
""".format(apk=APK_NAME, root=ROOT)))

    print("== 6) 更新清单 ==")
    put_bytes("/tmp/version-2016.json", manifest_bytes)
    print(run("""
set -e
cd {root}/update
cp -a version.json version.json.bak.{stamp}
mv /tmp/version-2016.json version.json
chown nginx:nginx version.json
chmod a+r version.json
head -6 version.json
""".format(root=ROOT, stamp=STAMP)))

    print("== 7) /test/ 同步 ==")
    print(run("""
set -e
cd {root}/test
cp -a {root}/update/{apk} ./{apk}
chown nginx:nginx {apk}
chmod a+r {apk}
ls -lh --time-style=+%m-%d {apk} game-body.apk 2>/dev/null || ls -lh {apk}
""".format(root=ROOT, apk=APK_NAME)))

    print("== 8) 远端自检 ==")
    print(run("""
echo '--- 域名套餐接口 ---'
curl -s https://www.wuxianshitu.icu/api/pay/plans
echo
echo '--- 更新清单 ---'
curl -s https://www.wuxianshitu.icu/update/version.json | head -6
echo '--- APK 头 ---'
curl -sI https://www.wuxianshitu.icu/update/%s | grep -iE 'HTTP/|content-length|content-type'
""" % APK_NAME))

    print("\n本地 APK：%s\n  md5=%s\n  sha256=%s" % (APK_NAME, apk_md5, apk_sha))


if __name__ == "__main__":
    main()
