#!/usr/bin/env python3
"""Read-only inspection of nginx /update handling and egress capacity."""
import os
import paramiko

HOST = "175.24.230.58"
USER = "root"
PASS = os.environ.get("DEPLOY_PASS", "")

CMDS = [
    ("nginx conf files", "ls -1 /etc/nginx/conf.d/ 2>/dev/null; ls -1 /etc/nginx/sites-enabled/ 2>/dev/null"),
    ("update location rules", "grep -rn -A6 -B2 'update' /etc/nginx/conf.d/*.conf /etc/nginx/sites-enabled/* 2>/dev/null | head -80"),
    ("limit_req/limit_conn anywhere", "grep -rn 'limit_req\\|limit_conn' /etc/nginx/ 2>/dev/null | head -20"),
    ("limit_req zones defined", "grep -rn 'limit_req_zone' /etc/nginx/ 2>/dev/null"),
    ("update dir listing", "ls -la /var/www/update/ 2>/dev/null | head -20; du -sh /var/www/update 2>/dev/null"),
    ("access log apk hits today", "grep -c 'apk' /var/log/nginx/access.log 2>/dev/null; grep 'apk' /var/log/nginx/access.log 2>/dev/null | awk '{print $1}' | sort | uniq -c | sort -rn | head -10"),
    ("top UA on apk", "grep 'apk' /var/log/nginx/access.log 2>/dev/null | sed -n 's/.*\" \"/ /p' | head -5"),
    ("nic speed", "ethtool eth0 2>/dev/null | grep -i speed; cat /sys/class/net/eth0/speed 2>/dev/null"),
    ("traffic counters", "vnstat -m 2>/dev/null | head -12 || echo 'vnstat none'"),
    ("nginx version", "nginx -v 2>&1"),
]

def main():
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, username=USER, password=PASS, timeout=20)
    for title, cmd in CMDS:
        print(f"\n===== {title} =====")
        _, out, err = c.exec_command(cmd, timeout=40)
        o = out.read().decode("utf-8", "replace").strip()
        e = err.read().decode("utf-8", "replace").strip()
        print(o if o else "(empty)")
        if e:
            print("[stderr]", e[:300])
    c.close()

if __name__ == "__main__":
    main()
