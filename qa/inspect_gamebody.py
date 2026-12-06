#!/usr/bin/env python3
"""Investigate the /test/game-body.apk hotlink source."""
import os
import paramiko

HOST = "175.24.230.58"
USER = "root"
PASS = os.environ.get("DEPLOY_PASS", "")

CMDS = [
    ("test dir", "ls -la /www/wwwroot/*/test/ 2>/dev/null | head -30; find /www -maxdepth 3 -name 'test' -type d 2>/dev/null"),
    ("game-body file", "find /www -name 'game-body.apk' -exec ls -la {} \\; 2>/dev/null"),
    ("who writes it", "find /www -name 'game-body.apk' -newermt '2026-12-01' 2>/dev/null | head"),
    ("test location rule", "grep -rn -A8 'location /test' /etc/nginx/conf.d/*.conf 2>/dev/null | head -40"),
    ("referer top", "grep 'game-body' /var/log/nginx/access.log | awk -F'\"' '{print $4}' | sort | uniq -c | sort -rn | head -10"),
    ("ua top on game-body", "grep 'game-body' /var/log/nginx/access.log | awk -F'\"' '{print $6}' | sort | uniq -c | sort -rn | head -8"),
    ("ip 6.33.157.25", "grep '^6.33.157.25' /var/log/nginx/access.log | tail -5; grep -c '^6.33.157.25' /var/log/nginx/access.log"),
    ("update apk requests detail", "grep '/update/.*apk' /var/log/nginx/access.log | awk -F'\"' '{print $6}' | sort | uniq -c | sort -rn | head -8"),
    ("update apk by ip", "grep '/update/.*apk' /var/log/nginx/access.log | awk '{b[$1]+=$10;n[$1]++} END {for(i in b) printf \"%s %d %.1fMB\\n\", i, n[i], b[i]/1048576}' | sort -k3 -rn | head -10"),
    ("disk usage www", "du -sh /www/wwwroot/* 2>/dev/null | sort -rh | head -12"),
    ("all big files in webroot", "find /www/wwwroot -type f -size +3M 2>/dev/null | head -30"),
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
