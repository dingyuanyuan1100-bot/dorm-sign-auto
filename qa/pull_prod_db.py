#!/usr/bin/env python3
"""把线上生产库一致性快照拉取到本地，用于本地开发/排障。

用法：
    DEPLOY_PASS=xxx python qa/pull_prod_db.py
    DEPLOY_PASS=xxx python qa/pull_prod_db.py --dest dorm-sign-auto/data/dorm_sign.db

要点：
    - 服务器侧先走 sqlite3 backup API 生成快照，不直接拷 .db + -wal，避免读到半提交状态
    - 快照与本地文件做 sha256、integrity_check、逐表行数三方比对
    - 本地 data/ 目录已被 .gitignore 忽略，不会误入库
"""
import hashlib
import os
import pathlib
import sys

import paramiko

HOST = "175.24.230.58"
USER = "root"
REMOTE_DB = "/www/wwwroot/dorm-sign-auto/data/dorm_sign.db"
DEFAULT_DEST = "dorm-sign-auto/data/dorm_sign.db"

args = sys.argv[1:]
DEST = DEFAULT_DEST
if "--dest" in args:
    DEST = args[args.index("--dest") + 1]

SNAPSHOT = r'''
import sqlite3, hashlib, json, os, sys

SRC = "@@SRC@@"
OUT = "@@OUT@@"

src = sqlite3.connect("file:" + SRC + "?mode=ro", uri=True)
src.execute("pragma busy_timeout=30000")
if os.path.exists(OUT):
    os.remove(OUT)
dst = sqlite3.connect(OUT)
src.backup(dst)
dst.close()

def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()

c = sqlite3.connect("file:" + OUT + "?mode=ro", uri=True)
counts = {}
for (n,) in c.execute("select name from sqlite_master where type='table' "
                      "and name not like 'sqlite_%' order by name"):
    counts[n] = c.execute('select count(*) from "%s"' % n).fetchone()[0]
ok = c.execute("pragma integrity_check").fetchone()[0]
user_version = c.execute("pragma user_version").fetchone()[0]
journal = c.execute("pragma journal_mode").fetchone()[0]
c.close()
src.close()

print(json.dumps({"out": OUT, "bytes": os.path.getsize(OUT), "sha256": sha(OUT),
                  "integrity": ok, "user_version": user_version,
                  "journal_mode": journal, "counts": counts}, ensure_ascii=False))
'''


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main():
    import json

    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, username=USER, password=os.environ["DEPLOY_PASS"], timeout=25)

    ts = __import__("datetime").datetime.now().strftime("%Y%m%d-%H%M%S")
    remote_out = "/tmp/dorm_sign_snap-%s.db" % ts
    script = SNAPSHOT.replace("@@SRC@@", REMOTE_DB).replace("@@OUT@@", remote_out)

    sf = c.open_sftp()
    with sf.open("/tmp/_pull_snap.py", "w") as f:
        f.write(script)
    sf.close()

    try:
        _, o, e = c.exec_command("python3 /tmp/_pull_snap.py", timeout=300)
        out = o.read().decode("utf-8", "replace").strip()
        err = e.read().decode("utf-8", "replace").strip()
        if err:
            print("STDERR:", err[:600])
        if not out:
            print("!! 服务器快照失败")
            return 1
        meta = json.loads(out)
        print("=== 服务器快照 ===")
        print("  路径: %s" % meta["out"])
        print("  大小: %d B (%.2f MB)" % (meta["bytes"], meta["bytes"] / 1048576.0))
        print("  sha256: %s" % meta["sha256"])
        print("  integrity: %s | user_version: %s | journal: %s"
              % (meta["integrity"], meta["user_version"], meta["journal_mode"]))
        print("  表数: %d" % len(meta["counts"]))
        if meta["integrity"] != "ok":
            print("!! 服务器快照完整性校验失败，中止")
            return 1

        dest = pathlib.Path(DEST)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            bak = dest.with_suffix(dest.suffix + ".prev")
            dest.replace(bak)
            print("  本地旧文件已备份为: %s" % bak.name)
        sf = c.open_sftp()
        sf.get(remote_out, str(dest))
        sf.close()
    finally:
        c.exec_command("rm -f %s /tmp/_pull_snap.py" % remote_out)
        c.close()

    print("")
    print("=== 本地落地 ===")
    print("  目标: %s" % dest.resolve())
    print("  大小: %d B" % dest.stat().st_size)
    local_sha = sha256(dest)
    print("  sha256: %s" % local_sha)
    print("  与源一致: %s" % (local_sha == meta["sha256"]))

    import sqlite3
    lc = sqlite3.connect("file:%s?mode=ro" % str(dest).replace("\\", "/"), uri=True)
    ok = lc.execute("pragma integrity_check").fetchone()[0]
    lcounts = {}
    for (n,) in lc.execute("select name from sqlite_master where type='table' "
                           "and name not like 'sqlite_%' order by name"):
        lcounts[n] = lc.execute('select count(*) from "%s"' % n).fetchone()[0]
    lc.close()

    print("  integrity: %s" % ok)
    print("")
    print("=== 逐表行数比对 ===")
    bad = 0
    for k in sorted(meta["counts"]):
        same = meta["counts"][k] == lcounts.get(k)
        if not same:
            bad += 1
        print("  %s%-22s 源=%-6s 本地=%s" % ("OK " if same else "!! ", k, meta["counts"][k], lcounts.get(k)))
    miss = sorted(set(meta["counts"]) - set(lcounts))
    extra = sorted(set(lcounts) - set(meta["counts"]))
    print("")
    print("  缺失表: %s | 多余表: %s" % (miss or "无", extra or "无"))
    print("  结论: %s" % ("PASS" if ok == "ok" and bad == 0 and not miss and not extra
                        and local_sha == meta["sha256"] else "CHECK"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
