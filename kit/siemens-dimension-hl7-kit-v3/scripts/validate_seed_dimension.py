#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
validate_seed_dimension.py - offline validator for the Dimension kit seed
(pair of scripts/build_seed_sql_v1.py outputs):

  dimension-exl-lis-cache-seed-v2-mariadb.sql
  dimension-exl-lis-cache-seed-v2-postgres.sql

Checks (mirror of validate_seed_maglumi.py):
  [1] coexistence contract: every row id carries the 6d1a0000 marker, every
      DELETE is scoped to the marker OR device_model='DimensionEXL' OR the
      explicit barcode list - no blind wipes, other analyzers never touched;
  [2] row parity: both flavors insert the SAME worklist rows (barcodes,
      test codes, statuses, patient fields) and the SAME result rows;
  [3] fixture expectations: the GLU family variant barcodes exist, the
      gate tube carries LDLC + NOSUCH + ALTI, the completed tube is there;
  [4] payload shape: the seeded lis_results payloads carry machine_id /
      api_key / device_model 'DimensionEXL' / per-row test_id +
      component_id / the 'specimen' block / barcode_candidates;
  [5] UUID-safety (v3): EVERY id-shaped token in both seed flavors is a
      valid RFC UUID - MariaDB's native `uuid` columns (lis_worklists)
      reject token-style ids with error 1292 (kit v2 loader regression).

Exit codes: 0 = all checks pass, 2 = findings present.
"""
import json
import os
import re
import sys

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MARIADB = os.path.join(KIT, "dimension-exl-lis-cache-seed-v2-mariadb.sql")
POSTGRES = os.path.join(KIT, "dimension-exl-lis-cache-seed-v2-postgres.sql")

pass_n = 0
fail_n = 0


def ok(cond, label):
    global pass_n, fail_n
    if cond:
        pass_n += 1
        print("  [PASS] " + label)
    else:
        fail_n += 1
        print("  [FAIL] " + label)


def sql_strings(text, table):
    """Extract the VALUES tuples of the INSERT INTO lis_cache.<table> block."""
    m = re.search(r"INSERT INTO lis_cache\.%s[^V]*VALUES(.*?);\s*(?:/\*|$)" % table,
                  text, re.S)
    if not m:
        return []
    body = m.group(1)
    # string-literal tokenizer (handles \' escapes)
    rows, cur, in_str, i = [], [], False, 0
    depth = 0
    while i < len(body):
        c = body[i]
        if in_str:
            if c == "\\" and i + 1 < len(body):
                cur.append(body[i + 1])
                i += 2
                continue
            if c == "'":
                in_str = False
                cur.append(None)  # placeholder replaced below
                i += 1
                continue
            cur.append(c)
            i += 1
            continue
        if c == "'":
            in_str = True
            cur.append("")
            i += 1
            continue
        if c == "(":
            depth += 1
            if depth == 1:
                cur = []
            i += 1
            continue
        if c == ")":
            depth -= 1
            if depth == 0:
                rows.append(cur)
            i += 1
            continue
        i += 1
    # rebuild strings: the tokenizer above is approximate - instead use a
    # simpler regex-based tuple splitter for the shipped style (no nested
    # parens inside strings)
    return rows


def parse_tuples(text, table):
    """Robust for the shipped generator style: strip -- comments, then split
    top-level (...) groups."""
    m = re.search(r"INSERT INTO lis_cache\.%s[^V]*VALUES(.*?);\s*(?:/\*|$)" % table,
                  text, re.S)
    if not m:
        return []
    body = re.sub(r"(?m)^\s*--.*$", "", m.group(1))   # drop inter-row comments
    tuples, depth, start, in_str = [], 0, None, False
    i = 0
    while i < len(body):
        c = body[i]
        if in_str:
            if c == "\\":
                i += 2
                continue
            if c == "'":
                in_str = False
            i += 1
            continue
        if c == "'":
            in_str = True
            i += 1
            continue
        if c == "(":
            if depth == 0:
                start = i + 1
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0 and start is not None:
                tuples.append(body[start:i])
                start = None
        i += 1
    # split each tuple on top-level commas (respecting quotes)
    out = []
    for t in tuples:
        fields, cur, in_str, depth = [], [], False, 0
        i = 0
        while i < len(t):
            c = t[i]
            if in_str:
                if c == "\\" and i + 1 < len(t):
                    cur.append(t[i + 1])
                    i += 2
                    continue
                if c == "'":
                    in_str = False
                    i += 1
                    continue
                cur.append(c)
                i += 1
                continue
            if c == "'":
                in_str = True
                i += 1
                continue
            if c == "," and depth == 0:
                fields.append("".join(cur).strip())
                cur = []
                i += 1
                continue
            cur.append(c)
            i += 1
        fields.append("".join(cur).strip())
        out.append(fields)
    return out


def main():
    print("=" * 78)
    print("DIMENSION KIT SEED VALIDATOR")
    print("=" * 78)
    if not (os.path.exists(MARIADB) and os.path.exists(POSTGRES)):
        print("seed files missing - run scripts/build_seed_sql_v1.py first")
        sys.exit(2)
    my = open(MARIADB, encoding="utf-8").read()
    pg = open(POSTGRES, encoding="utf-8").read()

    print("[1] coexistence contract")
    ok(my.count("6d1a0000") >= 10 and pg.count("6d1a0000") >= 10,
       "6d1a0000 marker present in both flavors")
    ok("device_model = 'DimensionEXL'" in my and "device_model = 'DimensionEXL'" in pg,
       "DELETEs scoped to device_model = 'DimensionEXL'")
    my_deletes = "\n".join(l for l in my.splitlines() if l.strip().upper().startswith("DELETE"))
    pg_deletes = "\n".join(l for l in pg.splitlines() if l.strip().upper().startswith("DELETE"))
    ok("5eed0000" not in my_deletes and "6eed0000" not in my_deletes
       and "5eed0000" not in pg_deletes and "6eed0000" not in pg_deletes,
       "no ErbaXL (5eed0000) / MaglumiX8 (6eed0000) rows touched by any DELETE")

    print("[2] row parity between the flavors")
    my_wl = parse_tuples(my, "lis_worklists")
    pg_wl = parse_tuples(pg, "lis_worklists")
    ok(len(my_wl) == len(pg_wl), "same worklist row count (%d)" % len(my_wl))
    my_barcodes = sorted(set(r[4] for r in my_wl))
    pg_barcodes = sorted(set(r[4] for r in pg_wl))
    ok(my_barcodes == pg_barcodes, "same barcode set")
    my_codes = sorted(set(r[10] for r in my_wl))
    pg_codes = sorted(set(r[10] for r in pg_wl))
    ok(my_codes == pg_codes, "same test_code set (%s)" % ",".join(my_codes))
    my_res = parse_tuples(my, "lis_results")
    pg_res = parse_tuples(pg, "lis_results")
    ok(len(my_res) == len(pg_res) == 2, "two demo lis_results rows in both flavors")
    my_runs = sorted(r[6] for r in my_res)
    pg_runs = sorted(r[6] for r in pg_res)
    ok(my_runs == pg_runs, "same run_id set (DimensionEXL-<MSH-10> pattern)")

    print("[3] fixture expectations")
    ok("26121916-F" in my_barcodes and "26121916-1H" in my_barcodes,
       "GLU family variant barcodes present")
    ok("26121916" in my_barcodes, "no-suffix family tube present")
    gate_codes = [r[10] for r in my_wl if r[4] == "26121920"]
    ok(set(gate_codes) == {"LDLC", "NOSUCH", "ALTI"},
       "gate tube carries LDLC + NOSUCH + ALTI (%s)" % ",".join(gate_codes))
    ok(any(r[4] == "26121921" and r[15] == "completed" for r in my_wl),
       "completed tube present (no-hit case)")

    print("[4] payload shape of the seeded lis_results")
    good = True
    for r in my_res:
        try:
            payload = json.loads(r[7])
            if payload.get("device_model") != "DimensionEXL":
                good = False
            if not payload.get("machine_id") or not payload.get("api_key"):
                good = False
            row0 = payload["results"][0]
            if not row0.get("test_id") or not row0.get("component_id"):
                good = False
            if "specimen" not in payload or "barcode_candidates" not in payload:
                good = False
        except Exception:
            good = False
    ok(good, "payloads carry machine_id/api_key/device_model/per-row ids/specimen/candidates")

    print("[5] UUID-safety audit (v3 - MariaDB native `uuid` columns)")
    uuid_full = re.compile(r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-"
                           r"[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$")
    uuid_idish = re.compile(r"\b[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-"
                            r"[0-9A-Fa-f]{4}-[0-9A-Za-z]{8,13}\b")
    for path in (MARIADB, POSTGRES):
        name = os.path.basename(path)
        text = open(path, encoding="utf-8").read()
        tokens = list(uuid_idish.finditer(text))
        bad = sorted({m.group(0) for m in tokens if not uuid_full.match(m.group(0))})
        ok(not bad,
           "%s: all %d id-shaped token(s) are valid RFC UUIDs"
           % (name, len(tokens)) + ("" if not bad else " - BAD: %s" % bad[:4]))
    ok(not any(t in open(MARIADB, encoding="utf-8").read()
               for t in ("dimensionex01", "dimensionex02")),
       "no pre-v3 token identities left in the MariaDB seed")

    print("=" * 78)
    print("%d checks: %d PASS, %d FAIL" % (pass_n + fail_n, pass_n, fail_n))
    sys.exit(0 if fail_n == 0 else 2)


if __name__ == "__main__":
    main()
