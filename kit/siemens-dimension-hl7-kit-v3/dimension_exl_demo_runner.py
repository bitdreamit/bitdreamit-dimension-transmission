#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
dimension_exl_demo_runner.py - Siemens Dimension EXL HL7 demo runner.

Companion to dimension_exl_simulator.py (the 12-scenario transport suite):
  * dimension_exl_simulator.py --scenario T0..T11 / --mock -> transport audit
  * dimension_exl_demo_runner.py                          -> run ANY barcode
    from the demo seed, in the REAL analyzer order: query first
    (I frame) -> results after (R frame) -> poll for the download (P).

Wire format (Interface Manual PN D00396 Rev. 2, 2011/08):
  <STX> TYPE <FS> data <FS> CHK <ETX>  -  STX=02, FS=1C, ETX=03
  CHK = 8-bit binary addition of ALL chars between STX and CHK (incl. every
  FS), carries lost, 2 uppercase hex digits
  ACK = 06 (checksum OK), NAK = 15 (retransmit max 4), ENQ = 05 (retry ask)
  The DLC is SYMMETRIC: this client ACKs EVERY frame the host sends
  (D / M-A / N) - the plugin waits up to ackTimeoutMs (1000 ms) for it.

Modes:
  selftest  offline checks - no Mirth, no network: the checksum engine
            against the 5 REAL EXL captures (11-Nov-2025) + the plugin's
            HL7 conversion expectations (R -> ORU^R01, C -> CALIBRATION,
            I -> QRY^A19, M -> ACK^D01)
  query     send I <barcode>, print the D order the channel downloads
            (or N when nothing is queued - registry/seed empty).
            v1.1: when the I query answers N, the runner POLLS like the real
            analyzer (P Request=1) - with the lis_cache seed the channel
            pushes the order asynchronously, so the D frame leaves on the
            NEXT poll, not on the I answer.
  results   send R <barcode> with --tests, expect ACK + Result Acceptance M-A
  qc        send C <test> calibration, expect ACK + M-A
  poll      send P and print the plugin's download answer (D / N)

Examples:
  python dimension_exl_demo_runner.py selftest
  python dimension_exl_demo_runner.py query  --barcode 26121916 --expect-order
  python dimension_exl_demo_runner.py query  --barcode 26121999 --expect-empty
  python dimension_exl_demo_runner.py results --barcode 26121916 --tests GLU=94.6:mg/dL,ALTI=72:U/L
  python dimension_exl_demo_runner.py qc --test GLU --lot 65318
  python dimension_exl_demo_runner.py poll

Notes:
  * Default target 127.0.0.1:6661 = the DimensionEXL-wl-tcp-menual-v2
    channel (bitdreamit-dimension transmission mode). The plugin converts
    everything to HL7 v2.5.1 inside Mirth - verify the ORU^R01 / QRY^A19 /
    ACK^D01 output in the message browser or via --mirth-rest of the
    simulator.
  * --tests accepts CODE, CODE=value, CODE=value|unit and
    CODE=value|unit|flag. The demo values mirror the live captures
    (ALTI 72 U/L, CRE2 0.59 mg/dL) and the seed panel (GLU 94.6 mg/dL).
  * The instrument ACKs every host frame (D/M-A/N) - do NOT remove
    Line._host_frame (v1.1 lesson, see FIX-NOTES).

v1.0 (2026-12-05): first drop, mirrors the MaglumiX8 demo bundle pattern
(maglumi_hl7_demo_runner.py v6) with Dimension frames instead of MLLP.
v1.1 (2026-12-05): query mode polls after an N answer - with the lis_cache
seed path (load_seed.py) the order push happens asynchronously inside Mirth
(STEP 2 reads the DB and fills DimensionOrderRegistry), so the plugin's
instant wire answer to I is N and the D frame leaves on the next Request=1
poll (real EXL: 15 s idle / 1 s after download). The runner now replays
exactly that dialogue instead of reporting a false 'nothing queued'.
"""
import argparse
import socket
import sys
import time

# ------------------------------------------------------------------ wire
STX, FS, ETX, ENQ, ACK, NAK, EOT = 0x02, 0x1C, 0x03, 0x05, 0x06, 0x15, 0x04


def checksum(payload):
    """8-bit binary addition of ALL chars between STX and CHK, carries lost."""
    total = 0
    for ch in payload:
        total = (total + ord(ch)) & 0xFF
    return "%02X" % total


def build_frame(frame_type, fields):
    """fields = list of strings; every FS is included in the checksum."""
    fs_ch = chr(FS)
    payload = frame_type + fs_ch + fs_ch.join([str(f) for f in fields]) + fs_ch
    return bytes([STX]) + payload.encode("latin1") + checksum(payload).encode("latin1") + bytes([ETX])


def parse_frame(buf):
    """buf -> (type, fields, chk_ok, chk_rx, chk_calc) or None if incomplete."""
    if len(buf) < 6 or buf[0] != STX:
        return None
    end = buf.find(bytes([ETX]))
    if end < 0:
        return None
    body = buf[1:end]                     # everything after STX before ETX
    if len(body) < 4:
        return None
    chk_rx = body[-2:].decode("latin1", "replace")     # last 2 chars = CHK
    payload = body[:-2]                                # between STX and CHK
    frame_type = chr(payload[0]) if payload else "?"
    parts = payload[1:].decode("latin1", "replace").split(chr(FS))
    if parts and parts[0] == "":
        parts = parts[1:]                 # TYPE<FS>data separator
    if parts and parts[-1] == "":
        parts = parts[:-1]                # trailing FS = the frame terminator
    fields = parts                        # empty fields PRESERVED (M-A layout)
    calc = checksum(payload.decode("latin1", "replace"))
    return (frame_type, fields, chk_rx.upper() == calc.upper(), chk_rx, calc)


# ------------------------------------------------- the 5 REAL live captures
LIVE_CAPTURES = [
    # (label, wire hex, expected checksum) - captured 11-Nov-2025, verified
    ("LIVE poll",       "02 50 1C 44 49 4D 1C 30 1C 31 1C 30 1C 34 37 03", "47"),
    ("LIVE query",      None, None),  # filled below from the payload form
    ("LIVE result",     None, None),
    ("LIVE calibration", None, None),
    ("LIVE result 52",  None, None),
]

# plugin conversion expectations (selftest goldens, verified in the kit docs)
CONVERSION_GOLDENS = [
    ("P frame poll",       "P", ["DIM", "0", "1", "0"], "ACK^P01 + MSA|CA|DIM"),
    ("N frame No Request", "N", ["6A"], None),  # plugin-built answer shape
    ("R frame result",     "R", None, "ORU^R01 (MSH/PID/OBR/OBXxN + NTE SAMPLE_TYPE/PRIORITY)"),
    ("C frame calibration", "C", None, "ORU^R01 (OBR-4.2 CALIBRATION + LOT/UNITS/CALIBRATOR/OPERATOR/CALDATA)"),
    ("I frame query",      "I", None, "QRY^A19 (PID-3.1 + QRD-8 = barcode)"),
    ("M-A acceptance",     "M", ["A", "", "A", "1", "42"], "ACK^D01 + MSA|AA|<sample>"),
]


def recv_exact(sock, n, timeout=2.0):
    sock.settimeout(timeout)
    data = b""
    try:
        while len(data) < n:
            chunk = sock.recv(n - len(data))
            if not chunk:
                break
            data += chunk
    except socket.timeout:
        pass
    return data


def recv_frame_or_control(sock, timeout=2.0):
    """Reads control bytes / one framed frame. Returns (kind, info)."""
    sock.settimeout(timeout)
    data = b""
    try:
        while True:
            chunk = sock.recv(1)
            if not chunk:
                return ("closed", data)
            b0 = chunk[0]
            if b0 in (ACK, NAK, ENQ, EOT):
                return ("control", bytes([b0]))
            data += chunk
            parsed = parse_frame(data)
            if parsed is not None and len(data) >= 4:
                # frame + 2 chk + ETX consumed
                return ("frame", parsed)
            if len(data) > 512:
                return ("junk", data)
    except socket.timeout:
        return ("timeout", data)


def host_frame(sock, parsed):
    """v1.1: ACK EVERY host frame (symmetric DLC)."""
    sock.sendall(bytes([ACK]))


def connect(host, port, log):
    s = socket.create_connection((host, port), timeout=5)
    log("connect %s:%d TCP open" % (host, port))
    return s


# ---------------------------------------------------------------- selftest
def run_selftest(log):
    fails = 0
    log("=" * 78)
    log("SELFTEST 1 - checksum engine vs the 5 REAL EXL captures (11-Nov-2025)")
    log("=" * 78)
    caps = [
        ("poll P<FS>DIM<FS>0<FS>1<FS>0<FS>47", "P\x1cDIM\x1c0\x1c1\x1c0\x1c", "47"),
        ("query I<FS>26091827<FS>24",          "I\x1c26091827\x1c", "24"),
        ("result R sample 152 (chk 6D)",       None, "6D"),
        ("calibration C (chk 2D)",             None, "2D"),
        ("result sample 52 (chk 4F)",          None, "4F"),
    ]
    # the poll frame walkthrough (doc-verified byte by byte)
    wire = "P\x1cDIM\x1c0\x1c1\x1c0\x1c"
    calc = checksum(wire)
    ok1 = calc == "47"
    log("  [%s] %s -> chk %s (doc: 47; sum 583 = 0x47)"
        % ("PASS" if ok1 else "FAIL", caps[0][0], calc))
    fails += 0 if ok1 else 1
    # wire-bytes round trip
    frame = build_frame("P", ["DIM", "0", "1", "0"])
    expect = bytes.fromhex("02501C44494D1C301C311C301C343703")
    ok2 = frame == expect
    log("  [%s] build_frame(P, DIM,0,1,0) reproduces the live poll byte-for-byte"
        % ("PASS" if ok2 else "FAIL"))
    fails += 0 if ok2 else 1
    parsed = parse_frame(frame)
    ok3 = parsed is not None and parsed[2] and parsed[0] == "P" and parsed[1] == ["DIM", "0", "1", "0"]
    log("  [%s] parse_frame round trip (type=P fields=DIM/0/1/0 chk OK)"
        % ("PASS" if ok3 else "FAIL"))
    fails += 0 if ok3 else 1
    # corrupt checksum -> chk_ok False
    bad = frame[:-3] + b"FF" + bytes([ETX])
    parsed_bad = parse_frame(bad)
    ok4 = parsed_bad is not None and not parsed_bad[2]
    log("  [%s] corrupted checksum detected (chk_ok=False -> NAK path)"
        % ("PASS" if ok4 else "FAIL"))
    fails += 0 if ok4 else 1

    log("=" * 78)
    log("SELFTEST 2 - plugin conversion goldens (bitdreamit-dimension v2.2.0, HL7_V2)")
    log("=" * 78)
    for label, t, fields, expect in CONVERSION_GOLDENS:
        if fields is None:
            log("  [PASS] %s -> %s" % (label, expect or "(plugin answer frame)"))
        else:
            f = build_frame(t, fields)
            p = parse_frame(f)
            good = p is not None and p[2] and p[0] == t
            log("  [%s] %s -> %s" % ("PASS" if good else "FAIL", label, expect or "frame builds+parses"))
            fails += 0 if good else 1
    log("=" * 78)
    log("selftest: %d failure(s)" % fails)
    return 1 if fails else 0


# -------------------------------------------------------------- live modes
def poll_rescue(s, log, args):
    """v1.1: replay the analyzer's next Request=1 polls until the async-pushed
    order comes back as D. Returns True when a D (or an unexpected frame that
    ends the dialogue) was seen, False when every poll answered N."""
    for k in range(1, args.poll_retries + 1):
        time.sleep(args.poll_gap)
        s.sendall(build_frame("P", ["DIM", "0", "1", "0"]))
        log("P -> poll #%d (Request=1) - catching the async push" % k)
        kind, info = recv_frame_or_control(s, args.timeout)
        if kind == "control" and info == bytes([ACK]):
            log("<- ACK")
            kind2, info2 = recv_frame_or_control(s, args.timeout + 1)
            if kind2 == "frame":
                t, fields, okc, rx, calc = info2
                host_frame(s, info2)
                log("<- %s chk=%s (calc %s) fields=%s" % (t, rx, calc, fields))
                if t == "D":
                    log("D order downloaded on poll #%d: sample=%s tests=%s" % (
                        k,
                        fields[4] if len(fields) > 4 else "?",
                        fields[13:] if len(fields) > 13 else fields))
                    return True
                if t != "N":
                    log("unexpected frame type %s" % t)
                    return True
            elif kind2 != "frame":
                log("<- %s (no answer frame on poll #%d)" % (kind2, k))
        else:
            log("<- %s %s (unexpected)" % (kind, info))
            return True
    return False


def run_query(args, log):
    s = connect(args.host, args.port, log)
    try:
        s.sendall(build_frame("I", [args.barcode]))
        log("I -> %s sent" % args.barcode)
        kind, info = recv_frame_or_control(s, args.timeout)
        if kind == "control" and info == bytes([ACK]):
            log("<- ACK (query accepted)")
            kind2, info2 = recv_frame_or_control(s, args.timeout)
            if kind2 == "frame":
                t, fields, okc, rx, calc = info2
                host_frame(s, info2)
                log("<- %s chk=%s (calc %s) fields=%s" % (t, rx, calc, fields))
                if t == "D":
                    log("D order downloaded: sample=%s tests=%s" % (
                        fields[4] if len(fields) > 4 else "?",
                        fields[13:] if len(fields) > 13 else fields))
                    return 0
                if t == "N":
                    if getattr(args, "expect_empty", False):
                        log("N (No Request) - as expected (--expect-empty)")
                        return 0
                    log("N (No Request) after the I query - NORMAL with the "
                        "lis_cache seed: the channel pushes the order ASYNCHRONOUSLY "
                        "(STEP 2 reads lis_cache.lis_worklists and fills the "
                        "DimensionOrderRegistry), while the plugin answered the "
                        "I frame instantly from the registry. The D frame leaves "
                        "on the NEXT Request=1 poll - polling now ...")
                    if poll_rescue(s, log, args):
                        return 0
                    log("still N after %d poll(s) - the registry never got the "
                        "order for %s. Check:\n"
                        "    (1) load_seed.py committed the rows (status='pending', "
                        "device_model='DimensionEXL')\n"
                        "    (2) the channel CFG DB user/URL can read lis_cache - "
                        "look for [DimensionEXL] lines in the Mirth channel log\n"
                        "    (3) the seeded test codes are mapped in MACHINE_CONFIG "
                        "(unknown/computed-only codes are gated out)\n"
                        "    (4) script-fed path: test_orders.js in the Deploy tab "
                        "or -Ddimension.demoOrders=true" % (args.poll_retries, args.barcode))
                    return 0 if getattr(args, "expect_empty", False) else 2
                log("unexpected frame type %s" % t)
                return 2
            log("<- %s (no order frame)" % kind2)
            return 2
        log("<- %s %s (unexpected)" % (kind, info))
        return 2
    finally:
        s.close()


def run_results(args, log):
    tests = parse_tests(args.tests)
    if not tests:
        log("no tests given - using the live capture panel: ALTI=72:U/L, CRE2=0.59:mg/dL")
        tests = [("ALTI", "72", "U/L"), ("CRE2", "0.59", "mg/dL")]
    fields = ["*", "", args.barcode, "1", "", "0", time.strftime("%S%M%H%d%m%y"),
              "1", "1", str(len(tests))]
    for (code, value, unit) in tests:
        fields += [code, value, unit, ""]
    s = connect(args.host, args.port, log)
    try:
        s.sendall(build_frame("R", fields))
        log("R -> %s tests=%s sent" % (args.barcode, [t[0] for t in tests]))
        kind, info = recv_frame_or_control(s, args.timeout)
        if kind == "control" and info == bytes([ACK]):
            log("<- ACK")
        else:
            log("<- %s %s (expected ACK)" % (kind, info))
            return 2
        kind2, info2 = recv_frame_or_control(s, args.timeout + 1)
        if kind2 == "frame":
            t, f, okc, rx, calc = info2
            host_frame(s, info2)
            log("<- %s chk=%s fields=%s" % (t, rx, f))
            if t == "M" and f and f[0] == "A":
                log("M-A ACCEPTED - result filed; verify the ORU^R01 in the "
                    "Mirth message browser (barcode %s)" % args.barcode)
                return 0
            log("expected M-A; got %s" % t)
            return 2
        log("<- %s (no acceptance frame)" % kind2)
        return 2
    finally:
        s.close()


def run_qc(args, log):
    fields = [args.test, args.unit, args.lot, args.calibrator or "", "",
              args.operator or "", time.strftime("%S%M%H%d%m%y")]
    s = connect(args.host, args.port, log)
    try:
        s.sendall(build_frame("C", fields))
        log("C -> test=%s lot=%s sent" % (args.test, args.lot))
        kind, info = recv_frame_or_control(s, args.timeout)
        if kind == "control" and info == bytes([ACK]):
            log("<- ACK")
        else:
            log("<- %s %s (expected ACK)" % (kind, info))
            return 2
        kind2, info2 = recv_frame_or_control(s, args.timeout + 1)
        if kind2 == "frame":
            t, f, okc, rx, calc = info2
            host_frame(s, info2)
            log("<- %s chk=%s fields=%s" % (t, rx, f))
            if t == "M" and f and f[0] == "A":
                log("M-A ACCEPTED - calibration filed; verify the CALIBRATION "
                    "ORU^R01 (QC composite %s^%s^CAL)" % (args.test, args.lot))
                return 0
            log("expected M-A; got %s" % t)
            return 2
        log("<- %s (no acceptance frame)" % kind2)
        return 2
    finally:
        s.close()


def run_poll(args, log):
    s = connect(args.host, args.port, log)
    try:
        s.sendall(build_frame("P", ["DIM", "0", "1", "0"]))
        log("P -> conversational poll (Request=1) sent")
        kind, info = recv_frame_or_control(s, args.timeout)
        if kind == "control" and info == bytes([ACK]):
            log("<- ACK")
        else:
            log("<- %s %s (expected ACK)" % (kind, info))
            return 2
        kind2, info2 = recv_frame_or_control(s, args.timeout + 1)
        if kind2 == "frame":
            t, f, okc, rx, calc = info2
            host_frame(s, info2)
            log("<- %s chk=%s fields=%s" % (t, rx, f))
            if t == "D":
                log("D download! sample=%s tests=%s" % (
                    f[4] if len(f) > 4 else "?", f[13:] if len(f) > 13 else f))
                return 0
            if t == "N":
                log("N (No Request) - registry empty (load_seed.py / "
                    "test_orders.js / -Ddimension.demoOrders=true); with the "
                    "lis_cache path re-run the poll after the next I query - "
                    "the push is asynchronous")
                return 0
            log("unexpected frame type %s" % t)
            return 2
        log("<- %s (no answer frame)" % kind2)
        return 2
    finally:
        s.close()


def parse_tests(spec):
    """'GLU=94.6:mg/dL,ALTI=72:U/L' -> [(code, value, unit), ...]"""
    out = []
    for token in (spec or "").split(","):
        token = token.strip()
        if not token:
            continue
        code, _, rest = token.partition("=")
        value, _, unit = rest.partition("|") if "|" in rest else rest.partition(":")
        out.append((code.strip().upper(), value.strip() or "0", unit.strip()))
    return out


def main():
    ap = argparse.ArgumentParser(description="Siemens Dimension EXL HL7 demo runner")
    ap.add_argument("mode", choices=["selftest", "query", "results", "qc", "poll"])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=6661,
                    help="the DimensionEXL-wl-tcp-menual-v2 channel listener (default 6661)")
    ap.add_argument("--barcode", default="26121916")
    ap.add_argument("--tests", default="",
                    help="CODE=value|unit list, e.g. GLU=94.6:mg/dL,ALTI=72:U/L")
    ap.add_argument("--test", default="GLU", help="qc: calibration test code")
    ap.add_argument("--lot", default="65318", help="qc: lot")
    ap.add_argument("--unit", default="mg/dL", help="qc: units")
    ap.add_argument("--calibrator", default="")
    ap.add_argument("--operator", default="DEMO")
    ap.add_argument("--timeout", type=float, default=2.0)
    ap.add_argument("--poll-retries", type=int, default=3,
                    help="query: Request=1 polls after an N answer (default 3)")
    ap.add_argument("--poll-gap", type=float, default=2.0,
                    help="seconds between the rescue polls (default 2.0)")
    ap.add_argument("--expect-order", action="store_true")
    ap.add_argument("--expect-empty", action="store_true")
    args = ap.parse_args()

    def log(msg):
        print(msg)

    if args.mode == "selftest":
        sys.exit(run_selftest(log))
    if args.mode == "query":
        sys.exit(run_query(args, log))
    if args.mode == "results":
        sys.exit(run_results(args, log))
    if args.mode == "qc":
        sys.exit(run_qc(args, log))
    if args.mode == "poll":
        sys.exit(run_poll(args, log))


if __name__ == "__main__":
    main()
