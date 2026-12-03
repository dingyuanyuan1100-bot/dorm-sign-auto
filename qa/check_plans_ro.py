# -*- coding: utf-8 -*-
"""只读检查：远端 .env 的套餐配置 + 线上 /api/pay/plans 返回值。
不触碰易支付网关，只读本地服务配置与自家只读接口。"""
import os
import warnings

import paramiko

warnings.filterwarnings("ignore")

HOST, USER = "175.24.230.58", "root"
PASS = os.environ.get("DEPLOY_PASS", "")

cli = paramiko.SSHClient()
cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
cli.connect(HOST, username=USER, password=PASS, timeout=20)


def run(cmd, timeout=30):
    _in, out, err = cli.exec_command(cmd, timeout=timeout)
    return out.read().decode("utf-8", "replace").strip(), err.read().decode("utf-8", "replace").strip()


print("== .env 中的 EZFP_PLANS ==")
o, _ = run("grep -n '^EZFP_PLANS' /www/wwwroot/dorm-sign-auto/.env || echo '(无 EZFP_PLANS，走默认套餐)'")
print(o)

print("\n== .env 里 EZFP_PLANS 出现次数 ==")
o, _ = run("grep -c '^EZFP_PLANS' /www/wwwroot/dorm-sign-auto/.env || true")
print(o)

print("\n== 线上 /api/pay/plans ==")
o, _ = run("curl -s -m 10 http://127.0.0.1:8805/api/pay/plans")
print(o)

print("\n== 服务状态 ==")
o, _ = run("systemctl is-active dorm-sign-auto || true")
print(o)

cli.close()
