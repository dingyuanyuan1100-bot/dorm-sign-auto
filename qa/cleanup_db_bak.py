#!/usr/bin/env python3
"""线上 SQLite 备份表清理（只删 *_bak_* 表，业务流程表一律不动）。

用法：
    DEPLOY_PASS=xxx python qa/cleanup_db_bak.py            # 预演
    DEPLOY_PASS=xxx python qa/cleanup_db_bak.py --apply    # 执行

流程：
    1. 用 sqlite3 backup API 完整备份到 /www/backup/
    2. 在一个事务内 DROP 所有 *_bak_* 表
    3. WAL checkpoint + VACUUM 回收空间
    4. 校验 integrity_check、业务表行数、体积变化
"""
import os
import sys
import paramiko

HOST = "175.24.230.58"
USER = "root"
DB = "/www/wwwroot/dorm-sign-auto/data/dorm_sign.db"
BACKUP_DIR = "/www/backup"

APPLY = "--apply" in sys.argv

REMOTE = r'''
import sqlite3, os, hashlib, datetime, sys

DB = "@@DB@@"
BACKUP_DIR = "@@BDIR@@"
APPLY = @@APPLY@@


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def biz_counts(conn):
    out = {}
    rows = conn.execute(
        "select name from sqlite_master where type='table' "
        "and name not like 'sqlite_%' and name not like '%_bak_%' order by name")
    for (n,) in rows:
        out[n] = conn.execute('select count(*) from "%s"' % n).fetchone()[0]
    return out


conn = sqlite3.connect(DB, timeout=30)
conn.execute("pragma busy_timeout=30000")

bak = [r[0] for r in conn.execute(
    "select name from sqlite_master where type='table' and name like '%_bak_%' order by name")]
before = biz_counts(conn)

print("=== 清理前 ===")
print("  库体积: %d B (%.2f MB)" % (os.path.getsize(DB), os.path.getsize(DB) / 1048576.0))
print("  bak 表 : %d 张" % len(bak))
for n in bak:
    print("    %-32s rows=%s" % (n, conn.execute('select count(*) from "%s"' % n).fetchone()[0]))
print("  freelist: %s pages" % conn.execute("pragma freelist_count").fetchone()[0])
print("  业务表 : %d 张, 合计 %d 行" % (len(before), sum(before.values())))

sha_before = sha256(DB)
print("  sha256(前): %s" % sha_before)

if not APPLY:
    print("")
    print("[预演] 未做任何修改。加 --apply 执行。")
    conn.close()
    sys.exit(0)

if not bak:
    print("")
    print("没有需要清理的表，退出。")
    conn.close()
    sys.exit(0)

# ---------- 1. 完整备份 ----------
os.makedirs(BACKUP_DIR, exist_ok=True)
ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
dst = os.path.join(BACKUP_DIR, "dorm_sign.db.pre-cleanup-" + ts)
bck = sqlite3.connect(dst)
conn.backup(bck)
bck.close()
sha_bk = sha256(dst)

print("")
print("=== 备份 ===")
print("  文件: %s" % dst)
print("  大小: %d B" % os.path.getsize(dst))
print("  sha256: %s" % sha_bk)
print("  与源一致: %s" % (sha_bk == sha_before))

v = sqlite3.connect("file:" + dst + "?mode=ro", uri=True)
ok = v.execute("pragma integrity_check").fetchone()[0]
vc = v.execute("select count(*) from pay_orders").fetchone()[0]
v.close()
print("  备份 integrity: %s | pay_orders=%d 行" % (ok, vc))
if ok != "ok" or vc != before.get("pay_orders", -1):
    print("!! 备份校验不通过，中止")
    conn.close()
    sys.exit(1)

# ---------- 2. 删表 ----------
print("")
print("=== 删除 bak 表 ===")
try:
    conn.execute("begin immediate")
    for n in bak:
        conn.execute('drop table "%s"' % n)
        print("  dropped %s" % n)
    conn.commit()
except Exception as e:
    conn.rollback()
    print("!! 删除失败已回滚: %s" % e)
    conn.close()
    sys.exit(1)

# ---------- 3. 回收空间 ----------
print("")
print("=== 回收空间 ===")
try:
    print("  wal_checkpoint: %s" % (conn.execute("pragma wal_checkpoint(TRUNCATE)").fetchone(),))
except Exception as e:
    print("  wal_checkpoint 跳过: %s" % e)
conn.close()

v = sqlite3.connect(DB, timeout=60)
v.execute("pragma busy_timeout=60000")
try:
    v.execute("vacuum")
    print("  vacuum: ok")
except Exception as e:
    print("  !! vacuum 失败（不影响数据）: %s" % e)
v.close()

# ---------- 4. 校验 ----------
conn = sqlite3.connect("file:" + DB + "?mode=ro", uri=True)
print("")
print("=== 清理后 ===")
print("  integrity: %s" % conn.execute("pragma integrity_check").fetchone()[0])
print("  库体积: %d B (%.2f MB)" % (os.path.getsize(DB), os.path.getsize(DB) / 1048576.0))
print("  freelist: %s pages" % conn.execute("pragma freelist_count").fetchone()[0])
left = [r[0] for r in conn.execute("select name from sqlite_master where name like '%_bak_%'")]
print("  残留 bak 表: %s" % (left or "无"))

after = biz_counts(conn)
print("")
print("=== 业务表行数比对 ===")
diff = 0
for k in sorted(before):
    same = before[k] == after.get(k)
    if not same:
        diff += 1
    print("  %s%-22s %d -> %s" % ("OK " if same else "!! ", k, before[k], after.get(k)))

orphan = 0
for t, col in (("sign_logs", "user_id"), ("schedules", "user_id"),
               ("pay_orders", "user_id"), ("dorm_accounts", "user_id")):
    try:
        orphan += conn.execute(
            'select count(*) from "%s" where %s not in (select id from users)' % (t, col)).fetchone()[0]
    except Exception:
        pass

print("")
print("  孤儿行合计: %d" % orphan)
print("  备份 sha256 == 源 sha256: %s" % (sha_bk == sha_before))
print("")
print("结论: %s" % ("PASS" if diff == 0 and not left and orphan == 0 else "CHECK"))
conn.close()
'''

REMOTE = REMOTE.replace("@@DB@@", DB).replace("@@BDIR@@", BACKUP_DIR)
REMOTE = REMOTE.replace("@@APPLY@@", "True" if APPLY else "False")


def main():
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, username=USER, password=os.environ["DEPLOY_PASS"], timeout=25)
    sf = c.open_sftp()
    with sf.open("/tmp/_cleanup_bak.py", "w") as f:
        f.write(REMOTE)
    sf.close()
    try:
        _, o, e = c.exec_command("python3 /tmp/_cleanup_bak.py", timeout=600)
        print(o.read().decode("utf-8", "replace"))
        err = e.read().decode("utf-8", "replace").strip()
        if err:
            print("STDERR:", err[:800])
    finally:
        c.exec_command("rm -f /tmp/_cleanup_bak.py")
        c.close()


if __name__ == "__main__":
    main()
