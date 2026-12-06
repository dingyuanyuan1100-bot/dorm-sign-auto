#!/usr/bin/env python3
"""Deep read-only analysis of APK request pattern in nginx access log."""
import os
import paramiko

HOST = "175.24.230.58"
USER = "root"
PASS = os.environ.get("DEPLOY_PASS", "")

CMDS = [
    ("log file info", "ls -la /var/log/nginx/*.log 2>/dev/null; logrotate -d /etc/logrotate.d/nginx 2>&1 | head -5"),
    ("log date span", "head -1 /var/log/nginx/access.log | cut -c1-80; tail -1 /var/log/nginx/access.log | cut -c1-80"),
    ("status code dist on apk", "grep 'apk' /var/log/nginx/access.log | awk '{print $9}' | sort | uniq -c | sort -rn | head -10"),
    ("total apk bytes", "grep 'apk' /var/log/nginx/access.log | awk '{s+=$10} END {printf \"%.2f GB\\n\", s/1073741824}'"),
    ("top ip with bytes", "grep 'apk' /var/log/nginx/access.log | awk '{b[$1]+=$10; n[$1]++} END {for(i in b) printf \"%s %d %.2fGB\\n\", i, n[i], b[i]/1073741824}' | sort -k3 -rn | head -10"),
    ("ua sampled", "grep 'apk' /var/log/nginx/access.log | tail -3"),
    ("range requests count", "grep 'apk' /var/log/nginx/access.log | grep -c ' 206 '"),
    ("distinct apk paths", "grep -o 'GET [^ ]*\\.apk' /var/log/nginx/access.log | sort | uniq -c | sort -rn | head -10"),
    ("hourly histogram", "grep 'apk' /var/log/nginx/access.log | awk -F'[][]' '{print $2}' | cut -d: -f1 | sort | uniq -c | tail -24"),
    ("log format", "grep -A6 'log_format main' /etc/nginx/nginx.conf | head -10"),
    ("update dir real", "ls -la /www/wwwroot/dorm-app-web/update/ 2>/dev/null | head -15"),
    ("bandwidth limit setting", "tc qdisc show dev eth0 2>/dev/null | head -5"),
]

def main():
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, username=USER, password=PASS, timeout=20)
    for title, cmd in CMDS:
        print(f"\n===== {title} =====")
        _, out, err = c.exec_command(cmd, timeout=90)
        o = out.read().decode("utf-8", "replace").strip()
        e = err.read().decode("utf-8", "replace").strip()
        print(o[:3000] if o else "(empty)")
        if e:
            print("[stderr]", e[:200])
    c.close()

if __name__ == "__main__":
    main()
