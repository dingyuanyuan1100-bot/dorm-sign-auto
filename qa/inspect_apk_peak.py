#!/usr/bin/env python3
"""Hourly peak analysis + bandwidth headroom."""
import os
import paramiko

HOST = "175.24.230.58"
USER = "root"
PASS = os.environ.get("DEPLOY_PASS", "")

CMDS = [
    ("hourly apk bytes", "grep 'apk' /var/log/nginx/access.log | awk -F'[][]' '{split($2,t,\":\"); k=t[2]; b[k]+=$10; n[k]++} END {for(i in b) printf \"%s %6d req %8.2f MB\\n\", i, n[i], b[i]/1048576}' | sort"),
    ("hourly game-body only", "grep 'game-body' /var/log/nginx/access.log | awk -F'[][]' '{split($2,t,\":\"); k=t[2]; b[k]+=$10} END {for(i in b) printf \"%s %8.2f MB\\n\", i, b[i]/1048576}' | sort"),
    ("peak 5min window", "grep 'game-body' /var/log/nginx/access.log | awk -F'[][]' '{split($2,t,\":\"); split(t[3],s,\":\"); k=t[2]\":\"int(s[1]/5); b[k]+=$10} END {for(i in b) printf \"%s %8.2f MB\\n\", i, b[i]/1048576}' | sort -k2 -rn | head -8"),
    ("update apk hourly", "grep '/update/.*apk' /var/log/nginx/access.log | awk -F'[][]' '{split($2,t,\":\"); k=t[2]; b[k]+=$10; n[k]++} END {for(i in b) printf \"%s %4d req %7.2f MB\\n\", i, n[i], b[i]/1048576}' | sort"),
    ("nic counters", "cat /proc/net/dev | grep -E 'eth0|ens'"),
    ("uptime load", "uptime"),
    ("conntrack/conns", "ss -s 2>/dev/null | head -6"),
    ("bandwidth package", "cat /etc/qcloud/* 2>/dev/null | head -5; curl -s -m 3 http://metadata.tencentyun.com/latest/meta-data/instance/instance-type 2>/dev/null"),
    ("test dir age", "stat -c '%y %U:%G %s %n' /www/wwwroot/dorm-app-web/test/game-body.apk"),
    ("is game-body in any html", "grep -rl 'game-body' /www/wwwroot/ 2>/dev/null | head -5"),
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
        print(o[:2500] if o else "(empty)")
        if e:
            print("[stderr]", e[:200])
    c.close()

if __name__ == "__main__":
    main()
