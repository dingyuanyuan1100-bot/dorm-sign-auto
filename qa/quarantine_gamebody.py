#!/usr/bin/env python3
"""Move /test/game-body.apk out of the public webroot into a quarantine dir.

Steps: preflight (fs, open handles, checksum) -> mkdir -> mv -> verify.
Read-only preflight first; the move only happens when --apply is passed.
"""
import os
import sys
import paramiko

HOST = "175.24.230.58"
USER = "root"
PASS = os.environ.get("DEPLOY_PASS", "")

SRC = "/www/wwwroot/dorm-app-web/test/game-body.apk"
DST_DIR = "/root/quarantine"
DST = DST_DIR + "/game-body.apk"

PRE = [
    ("df of src and dst", f"df -h {os.path.dirname(SRC)} /root | cat"),
    ("same filesystem?", f"stat -c '%d %n' {os.path.dirname(SRC)} /root"),
    ("open handles", f"lsof {SRC} 2>/dev/null | head -5 || echo 'lsof none'"),
    ("file meta", f"stat -c '%s bytes | %y | %U:%G | %n' {SRC}"),
    ("free space", "df -h / | tail -1"),
]

def run(c, cmd, timeout=120):
    _, out, err = c.exec_command(cmd, timeout=timeout)
    return out.read().decode("utf-8", "replace").strip(), err.read().decode("utf-8", "replace").strip()

def main():
    apply = "--apply" in sys.argv
    if not PASS:
        sys.exit("DEPLOY_PASS missing")
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, username=USER, password=PASS, timeout=20)

    print("========== PREFLIGHT ==========")
    for t, cmd in PRE:
        o, e = run(c, cmd)
        print(f"\n--- {t} ---\n{o or '(empty)'}")
        if e:
            print("[stderr]", e[:200])

    if not apply:
        print("\n[dry-run] no change made. re-run with --apply to move.")
        c.close()
        return

    print("\n========== MOVE ==========")
    o, e = run(c, f"mkdir -p {DST_DIR} && chmod 700 {DST_DIR}")
    print("mkdir:", o or "ok", e[:200])

    o, e = run(c, f"sha256sum {SRC}")
    src_hash = o.split()[0] if o else ""
    print("src sha256:", src_hash)

    o, e = run(c, f"mv -v {SRC} {DST}")
    print("mv:", o or "(no output)", e[:300])

    o, e = run(c, f"ls -la {DST} && sha256sum {DST}")
    print("dst:", o)
    dst_hash = o.split()[0] if o else ""

    o, _ = run(c, f"ls -la {SRC} 2>&1 || true")
    print("src after move:", o)

    print("\n========== VERIFY ==========")
    print("hash match:", src_hash == dst_hash and bool(src_hash))
    o, _ = run(c, f"curl -s -o /dev/null -w '%{{http_code}}' -H 'Host: www.wuxianshitu.icu' http://127.0.0.1/test/game-body.apk")
    print("http status via local nginx:", o)
    o, _ = run(c, "df -h / | tail -1")
    print("disk:", o)
    c.close()

if __name__ == "__main__":
    main()
