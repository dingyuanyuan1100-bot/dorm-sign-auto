# -*- coding: utf-8 -*-
"""sqlite_to_mysql.py — 把晚寝通生产 SQLite 快照转成 MySQL 导入脚本。

设计要点
--------
1. 表结构与线上 MySQL 现有 schema **逐列一致**（created_at 等仍是 varchar(19)，
   因为 app/models 里声明的是 String(19)，不是 DateTime）。
2. 显式写出主键 id，保证 schedules.dorm_account_id / sign_logs.schedule_id 等
   引用关系不错位；InnoDB 会自动把 AUTO_INCREMENT 抬到 max(id)+1。
3. 只生成 SQL 文件，由 mysql.exe 执行，不依赖任何 Python MySQL 驱动。

用法
----
    python qa/sqlite_to_mysql.py --src <sqlite.db> --out <out.sql>
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys

# 建表语句：与线上 MySQL schema 完全一致（去掉 ENGINE/AUTO_INCREMENT 等实例相关部分）
DDL = {
    "users": """
CREATE TABLE `users` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `username` varchar(32) NOT NULL,
  `password_hash` varchar(255) NOT NULL,
  `created_at` varchar(19) NOT NULL,
  PRIMARY KEY (`id`),
  KEY `ix_users_username` (`username`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci""",
    "dorm_accounts": """
CREATE TABLE `dorm_accounts` (
  `user_id` bigint NOT NULL,
  `student_id` varchar(32) NOT NULL,
  `enc_password` varchar(512) NOT NULL,
  `nickname` varchar(32) NOT NULL,
  `id` bigint NOT NULL AUTO_INCREMENT,
  `created_at` varchar(19) NOT NULL,
  `updated_at` varchar(19) DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_dorm_accounts_user_id` (`user_id`),
  KEY `ix_dorm_accounts_student_id` (`student_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci""",
    "schedules": """
CREATE TABLE `schedules` (
  `user_id` bigint NOT NULL,
  `dorm_account_id` bigint NOT NULL,
  `mode` varchar(8) NOT NULL,
  `sign_time` varchar(5) NOT NULL,
  `sign_date` varchar(10) DEFAULT NULL,
  `enabled` tinyint NOT NULL DEFAULT '1',
  `remark` varchar(64) NOT NULL DEFAULT '',
  `last_run_at` varchar(19) DEFAULT NULL,
  `last_status` varchar(16) DEFAULT NULL,
  `last_msg` varchar(255) DEFAULT NULL,
  `next_run_at` varchar(19) DEFAULT NULL,
  `location_id` bigint DEFAULT NULL,
  `id` bigint NOT NULL AUTO_INCREMENT,
  `created_at` varchar(19) NOT NULL,
  `updated_at` varchar(19) DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `ix_schedules_user_id` (`user_id`),
  KEY `ix_schedules_next_run_at` (`next_run_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci""",
    "sign_logs": """
CREATE TABLE `sign_logs` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `user_id` bigint NOT NULL,
  `schedule_id` bigint DEFAULT NULL,
  `run_at` varchar(19) NOT NULL,
  `success` tinyint NOT NULL,
  `msg` varchar(255) DEFAULT NULL,
  `detail` varchar(255) DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `ix_sign_logs_user_id` (`user_id`),
  KEY `ix_sign_logs_run_at` (`run_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci""",
    "pay_orders": """
CREATE TABLE `pay_orders` (
  `out_trade_no` varchar(64) NOT NULL,
  `trade_no` varchar(64) DEFAULT NULL,
  `user_id` bigint NOT NULL,
  `plan_code` varchar(16) NOT NULL,
  `plan_months` int NOT NULL DEFAULT '1',
  `name` varchar(128) NOT NULL DEFAULT '',
  `amount_cents` int NOT NULL DEFAULT '0',
  `pay_type` varchar(16) NOT NULL DEFAULT '',
  `status` tinyint NOT NULL DEFAULT '0',
  `clientip` varchar(64) DEFAULT NULL,
  `pay_url` text,
  `notify_raw` text,
  `paid_at` varchar(19) DEFAULT NULL,
  `end_at` varchar(19) DEFAULT NULL,
  `id` bigint NOT NULL AUTO_INCREMENT,
  `created_at` varchar(19) NOT NULL,
  `updated_at` varchar(19) DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_pay_orders_out_trade_no` (`out_trade_no`),
  KEY `ix_pay_orders_user_id` (`user_id`),
  KEY `ix_pay_orders_status` (`status`),
  KEY `ix_pay_orders_paid_at` (`paid_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci""",
    "locations": """
CREATE TABLE `locations` (
  `user_id` bigint NOT NULL,
  `name` varchar(32) NOT NULL,
  `lat` varchar(32) NOT NULL,
  `lng` varchar(32) NOT NULL,
  `address` varchar(64) NOT NULL,
  `is_default` tinyint NOT NULL DEFAULT '0',
  `id` bigint NOT NULL AUTO_INCREMENT,
  `created_at` varchar(19) NOT NULL,
  `updated_at` varchar(19) DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `ix_locations_user_id` (`user_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci""",
    "feedbacks": """
CREATE TABLE `feedbacks` (
  `user_id` bigint NOT NULL,
  `code` varchar(32) NOT NULL,
  `type` varchar(16) NOT NULL,
  `content` text NOT NULL,
  `images` mediumtext,
  `status` varchar(16) NOT NULL DEFAULT 'pending',
  `reply` text,
  `replied_at` varchar(19) DEFAULT NULL,
  `id` bigint NOT NULL AUTO_INCREMENT,
  `created_at` varchar(19) NOT NULL,
  `updated_at` varchar(19) DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `ix_feedbacks_user_id` (`user_id`),
  KEY `ix_feedbacks_code` (`code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci""",
    "token_revocations": """
CREATE TABLE `token_revocations` (
  `jti` varchar(64) NOT NULL,
  `expires_at` varchar(19) NOT NULL,
  PRIMARY KEY (`jti`),
  KEY `ix_token_revocations_expires_at` (`expires_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci""",
}

# 导入顺序：没有真实外键约束，但按引用关系排，便于中途排错
ORDER = [
    "users", "dorm_accounts", "locations", "schedules",
    "pay_orders", "sign_logs", "feedbacks", "token_revocations",
]

# 行数很大的表用小批次，避免单条 INSERT 过长
BATCH = {"sign_logs": 500, "feedbacks": 20}
DEFAULT_BATCH = 200


def lit(v) -> str:
    """把 Python 值转成 MySQL 字面量，转义反斜杠/引号/换行等。"""
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return str(v)
    s = str(v)
    if s == "":
        return "''"
    out = []
    for ch in s:
        if ch == "\\":
            out.append("\\\\")
        elif ch == "'":
            out.append("\\'")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\0":
            out.append("\\0")
        elif ch == "\x1a":
            out.append("\\Z")
        else:
            out.append(ch)
    return "'" + "".join(out) + "'"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="SQLite 源库")
    ap.add_argument("--out", required=True, help="输出的 .sql 文件")
    args = ap.parse_args()

    if not os.path.exists(args.src):
        print("源库不存在:", args.src)
        return 2

    con = sqlite3.connect("file:%s?mode=ro" % args.src.replace("\\", "/"), uri=True)
    cur = con.cursor()

    existing = {r[0] for r in cur.execute(
        "select name from sqlite_master where type='table' and name not like 'sqlite_%'")}
    missing = [t for t in ORDER if t not in existing]
    if missing:
        print("源库缺少表:", missing)
        return 3

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    total = 0
    stats = []

    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        f.write("-- 由 qa/sqlite_to_mysql.py 生成\n")
        f.write("SET NAMES utf8mb4;\n")
        f.write("SET FOREIGN_KEY_CHECKS=0;\n")
        f.write("SET UNIQUE_CHECKS=0;\n")
        f.write("SET autocommit=0;\n\n")

        for table in ORDER:
            f.write("-- ================= %s =================\n" % table)
            f.write("DROP TABLE IF EXISTS `%s`;\n" % table)
            f.write(DDL[table].strip() + ";\n\n")

            cols = [r[1] for r in cur.execute('PRAGMA table_info("%s")' % table)]
            collist = ", ".join("`%s`" % c for c in cols)
            rows = cur.execute('SELECT %s FROM "%s"' % (collist.replace("`", ""), table)).fetchall()
            stats.append((table, len(rows)))
            total += len(rows)

            batch = BATCH.get(table, DEFAULT_BATCH)
            f.write("START TRANSACTION;\n")
            for i in range(0, len(rows), batch):
                chunk = rows[i:i + batch]
                f.write("INSERT INTO `%s` (%s) VALUES\n" % (table, collist))
                vals = []
                for r in chunk:
                    vals.append("(" + ", ".join(lit(v) for v in r) + ")")
                f.write(",\n".join(vals) + ";\n")
            f.write("COMMIT;\n\n")

        f.write("SET UNIQUE_CHECKS=1;\n")
        f.write("SET FOREIGN_KEY_CHECKS=1;\n")
        f.write("SET autocommit=1;\n")

    con.close()

    size = os.path.getsize(args.out)
    print("已生成:", args.out, "%.2f MB" % (size / 1048576))
    print("总行数:", total)
    for t, n in stats:
        print("  %-20s %s" % (t, n))
    return 0


if __name__ == "__main__":
    sys.exit(main())
