#!/usr/bin/env python3
# -*- coding: ascii -*-
"""
load_seed.py - pure-Python loader for the Dimension EXL lis_cache demo
seed v4 (same loader plan as the ErbaXL v11.1 bundle: schema-aware,
privilege-aware, C1-style pre-flight).

Use it when no mariadb.exe / mysql.exe is reachable on the Windows box.
Needs only pymysql (pure Python, no server install):

    pip install pymysql

Usage (from the folder that holds the seed SQL):

    python load_seed.py
    python load_seed.py --password mysecret
    python load_seed.py --host 127.0.0.1 --port 3306 --user mirth
    python load_seed.py --sql dimension-exl-lis-cache-seed-v2-postgres.sql  (PostgreSQL variant)

The statement splitter is comment- and string-aware, so the /* */ header,
the -- notes and semicolons inside comments/strings are handled safely.
The verify SELECTs built into the end of the seed are executed and printed.

SAFETY (same contract as the ErbaXL loader):
  * the seed deletes ONLY 6d1a0000-marker rows, device_model='DimensionEXL'
    rows and its explicit demo barcode list - real tubes are never touched;
  * the pre-flight counts NON-marker pending DimensionEXL worklists + unsynced
    non-marker results and requires a typed YES when it finds real data;
  * a DML-only 'mirth' account is fine when the 3 tables exist (all DDL is
    skipped); a DELETE-privilege probe runs before any data is touched.
"""
import argparse
import getpass
import re
import sys

DEFAULT_SQL = "dimension-exl-lis-cache-seed-v2-mariadb.sql"
DEVICE_MODEL = "DimensionEXL"
MARKER = "6d1a0000"


def split_statements(sql):
    """Split on ';' outside of '--', '/* */' comments and '...' strings."""
    out, buf = [], []
    i, n = 0, len(sql)
    in_line = in_block = in_str = False
    while i < n:
        ch = sql[i]
        two = sql[i:i + 2]
        if in_line:
            if ch == "\n":
                in_line = False
            i += 1
            continue
        if in_block:
            if two == "*/":
                in_block = False
                i += 2
                continue
            i += 1
            continue
        if in_str:
            buf.append(ch)
            if ch == "\\" and i + 1 < n:
                buf.append(sql[i + 1])
                i += 2
                continue
            if ch == "'":
                in_str = False
            i += 1
            continue
        if two == "--":
            in_line = True
            i += 2
            continue
        if two == "/*":
            in_block = True
            i += 2
            continue
        if ch == "'":
            in_str = True
            buf.append(ch)
            i += 1
            continue
        if ch == ";":
            stmt = "".join(buf).strip()
            if stmt:
                out.append(stmt)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        out.append(tail)
    return out


DDL_RE = re.compile(r"^\s*(CREATE\s+(DATABASE|TABLE)|ALTER\s+TABLE|"
                    r"DROP\s+(DATABASE|TABLE)|RENAME\s+TABLE)\b", re.I)

ROOT_FIX_CMD = (
    '"D:\\wamp\\bin\\mariadb\\mariadb11.8.6\\bin\\mariadb.exe" -u root -p --force -e '
    '"CREATE DATABASE IF NOT EXISTS lis_cache CHARACTER SET utf8mb4 '
    'COLLATE utf8mb4_unicode_ci; '
    "GRANT ALL PRIVILEGES ON lis_cache.* TO 'mirth'@'localhost'; "
    "GRANT ALL PRIVILEGES ON lis_cache.* TO 'mirth'@'127.0.0.1'; "
    "GRANT ALL PRIVILEGES ON lis_cache.* TO 'mirth'@'%'; "
    'FLUSH PRIVILEGES;"'
)


def is_ddl(stmt):
    return bool(DDL_RE.match(stmt))


def is_denial(exc):
    """MariaDB no-privilege errors: 1044 (db access), 1142 (table/command
    access), 1227 (needs SUPER)."""
    args = getattr(exc, "args", None)
    code = args[0] if args else None
    return isinstance(code, int) and code in (1044, 1142, 1227)


def print_root_fix():
    print("")
    print("[fix] ONE-TIME root fix - paste this single line into cmd.exe")
    print("      (adjust the client path if your MariaDB lives elsewhere):")
    print("")
    print("  " + ROOT_FIX_CMD)
    print("")
    print("      - press Enter at the password prompt if root has no password")
    print("        (WAMP default)")
    print("      - --force makes 'account does not exist' grant lines harmless;")
    print("        no existing passwords are changed")
    print("      - then re-run this loader")


def main():
    ap = argparse.ArgumentParser(description="Dimension EXL demo seed loader v5.1 (pymysql)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=3306)
    ap.add_argument("--user", default="mirth")
    ap.add_argument("--password", default=None,
                    help="omit to be prompted (no echo)")
    ap.add_argument("--sql", default=DEFAULT_SQL)
    args = ap.parse_args()

    try:
        import pymysql
    except ImportError:
        print("[!] pymysql is not installed. Run:")
        print("      pip install pymysql")
        print("    then re-run: python load_seed.py")
        return 2

    import os
    if not os.path.exists(args.sql):
        print("[!] SQL file not found: %s" % args.sql)
        return 2

    password = args.password
    if password is None:
        password = getpass.getpass("Password for MariaDB user '%s' "
                                   "(Enter = try empty): " % args.user)

    print("[bundle v5.1 build 2026-12-05 - siemens-dimension-hl7-kit-v3 / load_seed.py]")

    print("[conn] connecting to %s:%d as %s ..." % (args.host, args.port, args.user))
    try:
        conn = pymysql.connect(host=args.host, port=args.port, user=args.user,
                               password=password, charset="utf8mb4",
                               autocommit=False)
    except pymysql.err.OperationalError as exc:
        print("[!] Connect failed: %s" % exc)
        print("    - is the MariaDB service running on %s:%d?" % (args.host, args.port))
        print("    - user '%s' / password correct?" % args.user)
        return 2
    except pymysql.err.ProgrammingError as exc:
        print("[!] Connect failed (access denied?): %s" % exc)
        return 2

    sql = open(args.sql, "r", encoding="utf-8").read()
    stmts = split_statements(sql)
    # stale-seed guard: the ERBA seed is a DIFFERENT file - refuse to run it
    # through this loader (statements only; the header comments mention the
    # ErbaXL marker on purpose)
    if any("5eed0000" in st for st in stmts):
        print("[!] ABORT: the SQL file contains ErbaXL 5eed0000 marker rows in")
        print("    statements - that is the ERBA seed, not the DIMENSION seed.")
        print("    Load %s instead (or use the ErbaXL bundle's loader)." % DEFAULT_SQL)
        conn.close()
        return 2
    if any(re.search(r"barcode\s+LIKE\s+'2611%", st) or re.search(r"barcode\s+LIKE\s+'2512%", st)
           for st in stmts):
        print("[!] ABORT: the SQL file still contains the blind LIKE '2611%' /")
        print("    '2512%' demo wipes (audit C1) - they DELETE REAL PRODUCTION")
        print("    TUBES. Load the v4 DIMENSION seed instead.")
        conn.close()
        return 2
    # v5.1 UUID pre-flight (kit v2 regression fix): MariaDB's NATIVE `uuid`
    # columns (lis_cache.lis_worklists.machine_id / tenant_id / test_id ...)
    # accept ONLY RFC-4122 hex - anything else dies with error 1292 AFTER the
    # first 7 statements ran, and the loader rolls everything back. Refuse to
    # run a seed that still carries token-style ids - fail BEFORE touching
    # the server.
    _uuid_full = re.compile(r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-"
                            r"[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$")
    _uuid_idish = re.compile(r"\b[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-"
                             r"[0-9A-Fa-f]{4}-[0-9A-Za-z]{8,13}\b")
    _bad_ids = sorted({m.group(0) for m in _uuid_idish.finditer(sql)
                       if not _uuid_full.match(m.group(0))})
    if _bad_ids:
        print("[!] ABORT: %d id-shaped value(s) are NOT valid RFC UUIDs -" % len(_bad_ids))
        for _b in _bad_ids[:5]:
            print("      %s" % _b)
        print("    MariaDB 'uuid' columns (lis_worklists) reject them with")
        print("    error 1292 'Incorrect uuid value'. This seed file is broken")
        print("    or outdated - use the fixed seed from kit v3.")
        print("    Nothing was sent to the server.")
        conn.close()
        return 2
    print("[uuid] pre-flight: every id-shaped value in the seed is a valid RFC UUID")
    print("[load] %d statement(s) from %s" % (len(stmts), args.sql))

    cur = conn.cursor()

    # ------------------------------- schema + privilege plan (v11.1 pattern)
    cur.execute("SELECT schema_name FROM information_schema.schemata"
                " WHERE schema_name = 'lis_cache'")
    db_exists = cur.fetchone() is not None
    tables_wanted = ("lis_worklists", "lis_results", "lis_sync_state")
    have_tables = set()
    if db_exists:
        cur.execute("SELECT lower(table_name) FROM information_schema.tables"
                    " WHERE table_schema = 'lis_cache'")
        have_tables = set(row[0] for row in cur.fetchall())
    missing = [t for t in tables_wanted if t not in have_tables]
    if not db_exists:
        print("[schema] database 'lis_cache' does not exist and user '%s'"
              " cannot CREATE it." % args.user)
        print_root_fix()
        conn.close()
        return 2
    if missing:
        print("[schema] missing table(s): %s - the seed will run its CREATE"
              " TABLE statements first." % ", ".join(missing))
    else:
        print("[schema] 'lis_cache' has all 3 tables - DDL is skipped, no"
              " CREATE privilege is needed.")

    # ------------------------------------------------ C1-style pre-flight --
    # The seed deletes only marker/device/barcode-scoped rows, but when REAL
    # DimensionEXL data is already in this schema make the operator type YES -
    # the seeded demo lis_results row 1 carries synced_at NULL and would be
    # POSTed to Laravel by lis_sync_push on a server where it runs.
    like = "CAST(id AS CHAR) LIKE '%s%%'" % MARKER
    try:
        cur.execute("SELECT COUNT(*) FROM lis_cache.lis_worklists"
                    " WHERE device_model = %s"
                    " AND CAST(id AS CHAR) NOT LIKE %s"
                    " AND status IN ('pending','processing')",
                    (DEVICE_MODEL, MARKER + "%"))
        real_pending = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM lis_cache.lis_results"
                    " WHERE device_model = %s"
                    " AND CAST(id AS CHAR) NOT LIKE %s"
                    " AND synced_at IS NULL",
                    (DEVICE_MODEL, MARKER + "%"))
        real_unsynced = cur.fetchone()[0]
    except Exception as exc:
        print("[pre-flight] skipped (%s) - tables may not exist yet (fresh DB)" % exc)
        real_pending = real_unsynced = 0
    if real_pending or real_unsynced:
        print("")
        print("!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!")
        print("!! PRE-FLIGHT WARNING - THIS DOES NOT LOOK LIKE A FRESH DEMO DB:")
        print("!!   %d REAL (non-marker) pending/processing DimensionEXL worklist row(s)" % real_pending)
        print("!!   %d REAL unsynced DimensionEXL lis_results row(s) (never pushed to Laravel)" % real_unsynced)
        print("!! The seed's DELETE section only removes %s-marker rows," % MARKER)
        print("!! device_model='DimensionEXL' rows and the explicit demo barcodes -")
        print("!! real tubes are NOT deleted by it. BUT demo lis_results row 1")
        print("!! carries synced_at NULL: if the lis_sync_push channel RUNS on")
        print("!! this server, that demo result WILL be POSTed to your Laravel.")
        print("!! Prefer a separate lis_cache_demo schema for demos.")
        print("!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!")
        ans = input("Type YES (uppercase) to continue loading anyway, anything else aborts: ")
        if ans.strip() != "YES":
            print("[!] aborted - nothing was changed.")
            conn.close()
            return 2

    # --------------------------------- DELETE-privilege probe --------------
    if not missing:
        try:
            cur.execute("DELETE FROM lis_cache.lis_sync_state"
                        " WHERE device_model = '__no_such_device__'")
        except Exception as exc:
            print("[priv] DELETE denied on lis_cache: %s" % exc)
            print_root_fix()
            conn.close()
            return 2

    ddl_needed = bool(missing)
    failed = 0
    for idx, stmt in enumerate(stmts, start=1):
        head = " ".join(stmt.split())[:100]
        if is_ddl(stmt):
            if not ddl_needed:
                print("  [ddl] skipped, schema exists:  %s" % head)
                continue
            if db_exists and re.match(r"^\s*CREATE\s+DATABASE\b", stmt, re.I):
                print("  [ddl] skipped, database exists:  %s" % head)
                continue
        try:
            cur.execute(stmt)
            if cur.description:                      # SELECT / SHOW
                rows = cur.fetchall()
                width = max([len(c[0]) for c in cur.description] + [8])
                print("\n--- statement %d: %s" % (idx, head))
                print("    " + "  ".join("%-*s" % (width, c[0]) for c in cur.description))
                for row in rows:
                    print("    " + "  ".join("%-*s" % (width, "" if v is None else str(v))
                                             for v in row))
                print("    (%d row(s))" % len(rows))
            else:
                print("  ok (%6d row(s) affected)  %s" % (max(cur.rowcount, 0), head))
        except Exception as exc:
            failed += 1
            print("\n[!] statement %d FAILED: %s" % (idx, exc))
            print("    statement: %s" % head)
            if is_denial(exc):
                print("[!] the '%s' user lacks CREATE/DELETE/INSERT rights"
                      " on lis_cache." % args.user)
                print_root_fix()
                print("[!] stopped at statement %d. Earlier steps on MyISAM"
                      " cannot be rolled back - after the root fix simply"
                      " re-run this loader (the seed is idempotent)." % idx)
                break
            if failed >= 3:
                print("[!] too many failures - aborting; the remaining "
                      "statements were skipped, nothing was committed "
                      "(re-run after fixing)")
                break

    if failed == 0:
        conn.commit()
        print("\n[done] seed committed. Next steps:")
        print("   python dimension_exl_demo_runner.py selftest")
        print("   python dimension_exl_demo_runner.py query --barcode 26121910 --expect-order")
        print("   python dimension_exl_demo_runner.py results --barcode 26121910 --tests GluP=101:mg/dL")
        print("   python dimension_exl_simulator.py --scenario all")
    else:
        conn.rollback()
        print("\n[!] NOT committed (%d failed statement(s)) - rolled back." % failed)
    conn.close()
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
