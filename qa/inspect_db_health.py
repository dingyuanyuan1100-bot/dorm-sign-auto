#!/usr/bin/env python3
"""Read-only deep check: indexes, FKs, orphan rows, per-table bytes.

Usage: DEPLOY_PASS=xxx python qa/inspect_db_health.py
"""
import json
import os
import sys

import paramiko

HOST = os.environ.get("DEPLOY_HOST", "175.24.230.58")
USER = os.environ.get("DEPLOY_USER", "root")
PASS = os.environ.get("DEPLOY_PASS", "")
if not PASS:
    sys.exit("DEPLOY_PASS missing")

DB = "/www/wwwroot/dorm-sign-auto/data/dorm_sign.db"

REMOTE = r'''
import json, sqlite3
DB = "__DB_PATH__"
c = sqlite3.connect("file:" + DB + "?mode=ro", uri=True)
out = {}

# indexes
idx = {}
for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
    lst = []
    for r in c.execute('PRAGMA index_list("%s")' % t):
        name, uniq, origin = r[1], r[2], r[3]
        cols = [x[2] for x in c.execute('PRAGMA index_info("%s")' % name)]
        lst.append({"name": name, "unique": bool(uniq), "origin": origin, "cols": cols})
    idx[t] = lst
out["indexes"] = idx

# foreign keys
fk = {}
for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
    lst = list(c.execute('PRAGMA foreign_key_list("%s")' % t))
    if lst:
        fk[t] = lst
out["foreign_keys"] = fk

# orphans / integrity samples
def one(sql):
    try:
        return c.execute(sql).fetchone()[0]
    except Exception as e:
        return "err:" + str(e)[:60]

out["checks"] = {
    "dorm_accounts.user_id not in users": one("SELECT count(*) FROM dorm_accounts WHERE user_id NOT IN (SELECT id FROM users)"),
    "schedules.user_id not in users": one("SELECT count(*) FROM schedules WHERE user_id NOT IN (SELECT id FROM users)"),
    "sign_logs.user_id not in users": one("SELECT count(*) FROM sign_logs WHERE user_id NOT IN (SELECT id FROM users)"),
    "pay_orders.user_id not in users": one("SELECT count(*) FROM pay_orders WHERE user_id NOT IN (SELECT id FROM users)"),
    "duplicate out_trade_no": one("SELECT count(*) FROM (SELECT out_trade_no FROM pay_orders GROUP BY out_trade_no HAVING count(*)>1)"),
    "paid orders": one("SELECT count(*) FROM pay_orders WHERE status=1"),
    "orders with end_at in future": one("SELECT count(*) FROM pay_orders WHERE end_at > datetime('now','localtime')"),
    "distinct paid users": one("SELECT count(DISTINCT user_id) FROM pay_orders WHERE status=1"),
    "integrity_check": one("PRAGMA integrity_check"),
}

# table bytes via dbstat if available
try:
    rows = list(c.execute("SELECT name, sum(pgsize) FROM dbstat GROUP BY name ORDER BY 2 DESC"))
    out["bytes"] = [{"name": n, "bytes": b} for n, b in rows[:20]]
except Exception as e:
    out["bytes"] = "dbstat unavailable: " + str(e)[:80]

# schema versions
out["user_version"] = c.execute("PRAGMA user_version").fetchone()[0]
out["page_count"] = c.execute("PRAGMA page_count").fetchone()[0]
out["freelist"] = c.execute("PRAGMA freelist_count").fetchone()[0]
out["page_size"] = c.execute("PRAGMA page_size").fetchone()[0]
c.close()
print(json.dumps(out, ensure_ascii=False))
'''.replace('__DB_PATH__', DB)

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, username=USER, password=PASS, timeout=25)
sf = c.open_sftp()
with sf.open("/tmp/_db_health.py", "w") as f:
    f.write(REMOTE)
sf.close()
_, o, e = c.exec_command("python3 /tmp/_db_health.py", timeout=180)
raw = o.read().decode("utf-8", "replace")
err = e.read().decode("utf-8", "replace")
c.exec_command("rm -f /tmp/_db_health.py")
c.close()

if not raw.strip():
    sys.exit("remote error: " + err[:600])
d = json.loads(raw)

print("=== integrity / orphans ===")
for k, v in d["checks"].items():
    print(f"  {k:<34} {v}")

print("\n=== indexes (business tables) ===")
for t, lst in d["indexes"].items():
    if t.endswith(tuple("abcdefg")) and "_bak_" in t:
        continue
    if "_bak_" in t:
        continue
    if not lst:
        print(f"  {t:<16} (no index)")
        continue
    for i in lst:
        tag = "UNIQUE" if i["unique"] else "index "
        print(f'  {t:<16} {tag} {i["name"]:<34} ({", ".join(i["cols"])})')

print("\n=== foreign keys ===")
print("  none" if not d["foreign_keys"] else json.dumps(d["foreign_keys"], ensure_ascii=False))

print("\n=== bytes by table (top) ===")
if isinstance(d["bytes"], str):
    print("  " + d["bytes"])
else:
    for x in d["bytes"]:
        print(f'  {x["name"]:<28} {x["bytes"]/1048576:.2f} MB')

ps, pc, fl = d["page_size"], d["page_count"], d["freelist"]
print(f'\n=== file layout ===\n  page_size={ps} page_count={pc} freelist={fl} '
      f'-> total={pc*ps/1048576:.2f} MB, free={fl*ps/1048576:.2f} MB, user_version={d["user_version"]}')
