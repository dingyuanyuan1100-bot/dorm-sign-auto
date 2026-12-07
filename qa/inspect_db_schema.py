#!/usr/bin/env python3
"""Read-only inspection of the production SQLite schema vs local models.

Usage:
  DEPLOY_PASS=xxx python qa/inspect_db_schema.py

Does not modify anything: only PRAGMA table_info / sqlite_master / counts.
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

REMOTE = r'''
import glob, json, os, sqlite3
cands = []
for pat in ("/www/wwwroot/*/data/*.db", "/root/*/data/*.db", "/opt/*/data/*.db",
            "/www/wwwroot/*/*.db", "/srv/*/data/*.db"):
    cands += glob.glob(pat)
seen = {}
for p in cands:
    try:
        st = os.stat(p)
    except OSError:
        continue
    seen[p] = st
out = {"files": [], "db": None}
for p, st in seen.items():
    out["files"].append({"path": p, "size": st.st_size, "mtime": st.st_mtime})
# pick the richest DB (most tables)
best, best_n = None, -1
for p in seen:
    try:
        c = sqlite3.connect("file:%s?mode=ro" % p, uri=True)
        n = c.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
        c.close()
    except Exception:
        continue
    if n > best_n:
        best, best_n = p, n
if best:
    c = sqlite3.connect("file:%s?mode=ro" % best, uri=True)
    tables = {}
    names = [r[0] for r in c.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    for t in names:
        cols = []
        for r in c.execute('PRAGMA table_info("%s")' % t):
            cols.append({"name": r[1], "type": r[2], "notnull": r[3], "pk": r[5]})
        try:
            cnt = c.execute('SELECT count(*) FROM "%s"' % t).fetchone()[0]
        except Exception:
            cnt = None
        tables[t] = {"columns": cols, "rows": cnt}
    ver = None
    if "alembic_version" in tables:
        try:
            ver = c.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        except Exception:
            ver = "?"
    out["db"] = {"path": best, "tables": tables, "alembic": ver,
                 "journal": c.execute("PRAGMA journal_mode").fetchone()[0]}
    c.close()
print(json.dumps(out, ensure_ascii=False))
'''

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, username=USER, password=PASS, timeout=25)
sf = c.open_sftp()
with sf.open("/tmp/_inspect_db.py", "w") as f:
    f.write(REMOTE)
sf.close()
_, o, e = c.exec_command("python3 /tmp/_inspect_db.py", timeout=120)
raw = o.read().decode("utf-8", "replace")
err = e.read().decode("utf-8", "replace")
c.exec_command("rm -f /tmp/_inspect_db.py")
c.close()

if not raw.strip():
    sys.exit("remote error: " + err[:500])
d = json.loads(raw)
print("=== db files ===")
for f in d["files"]:
    import datetime
    print(f'  {f["path"]}  {f["size"]/1048576:.2f} MB  {datetime.datetime.fromtimestamp(f["mtime"]):%Y-%m-%d %H:%M}')
db = d.get("db")
if not db:
    sys.exit("no sqlite db found")
print(f'\n=== selected: {db["path"]} (journal={db["journal"]}, alembic={db["alembic"]}) ===')
for t, info in db["tables"].items():
    cols = ", ".join(x["name"] for x in info["columns"])
    print(f'  {t:<18} rows={info["rows"]:<7} cols=({cols})')
