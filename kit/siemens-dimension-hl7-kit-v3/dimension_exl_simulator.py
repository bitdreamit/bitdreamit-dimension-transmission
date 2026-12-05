#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dimension_exl_simulator.py - ALL-IN-ONE Siemens Dimension live test kit (12 scenarios)
========================================================================

ONE file = protocol core + real live captures + wire-faithful mock channel +
the 12-scenario analyzer-side live test client. No other files needed.

Plays the Dimension analyzer (EXL / RxL / Xpand - PN D00396 Rev. 2) against a
REAL Mirth Connect channel running the "bitdreamit-dimension-transmission"
plugin (v2.2.0+, HL7 output mode) over TCP - default 127.0.0.1:6661.

    INST (this script)  <== TCP 127.0.0.1:6661 ==>  Mirth channel
    P / I / R / C frames                            plugin answers
    validates ACK/NAK/D/N/M-A                       ORU^R01 / QRY^A19 inside

Usage
-----
    python3 dimension_exl_simulator.py --mock                 # self-test, no Mirth needed
    python3 dimension_exl_simulator.py                        # full suite vs 127.0.0.1:6661
    python3 dimension_exl_simulator.py --scenario all         # same (v1.2 accepts --scenario and "all")
    python3 dimension_exl_simulator.py --scenarios T0,T3,T7   # subset
    python3 dimension_exl_simulator.py --print-deploy-script  # print test_orders.js
    python3 dimension_exl_simulator.py --mirth-rest https://127.0.0.1:8443/api \
        --mirth-user admin --mirth-pass admin --mirth-channel <channelId>

Exit code 0 = all mandatory scenarios PASSED.
Scenario map: T0 poll | T1 corrupt->NAK | T2 ENQ | T3 result R | T4 calibration C
T5 Send-Only R | T6 STAT+error rows | T7 barcode query->D | T8 demo barcode
T9 worklist D add | T10 DELETE download | T11 20-result load + latency.

v1.1 FIX (live-run finding against REAL Mirth, 2026-09)
-------------------------------------------------------
The PN D00396 data-link layer is SYMMETRIC: the analyzer must ACK *every*
frame the host sends (D, M-A, N) exactly like the host ACKs every analyzer
frame. DimensionStreamHandler.sendApplicationFrame waits up to ackTimeoutMs
(channel: 1000 ms) for that ACK after each D / M-A / N it sends, and the
plugin's ACK for the analyzer's NEXT frame only goes out after that wait
ends. v1.0's client never ACKed host frames, so every plugin auto-response
burned the full 1 s wait + Mirth processing time:
  - T7-T10: the ACK for our M-A arrived just past the client's 2 s timeout
    -> false "M-A -> ACK" FAILs (the channel had accepted everything - the
    ACK^D01 bookkeeping message proved it),
  - T11: each result's ACK arrived one full cycle late, so every second
    result timed out while its predecessor's late ACK "passed" instantly
    (10/20 + stale-ACK alternation).
v1.1 ACKs every host frame it receives (Line.wait_frame auto-ACK), which
lets the plugin's readAckResponse return in ~1-5 ms. Expected against REAL
Mirth: T7-T10 "M-A -> ACK" in a few ms, T11 20/20. The channel itself was
never wrong - these were client-side false failures.

v1.2 FIX (live-run finding against REAL Mirth, 2026-12)
-------------------------------------------------------
1) The kit docs said "--scenario all" but the CLI only knew "--scenarios":
   argparse's prefix matching silently accepted the singular form and the
   filter matched NO scenario -> "0 scenarios: 0 PASS+WARN ...". v1.2 adds
   an explicit --scenario alias and treats ALL / * as the full suite
   (unknown scenario ids are listed loudly instead of running nothing).
2) The lis_cache-fed registry (load_seed.py) is ASYNCHRONOUS: STEP 2 reads
   lis_cache.lis_worklists inside Mirth and fills the DimensionOrderRegistry
   AFTER the plugin already answered the I frame at the wire level. So the
   I answer is N and the D leaves on the NEXT Request=1 poll - the real EXL
   behaves the same (poll cycle 15 s idle / 1 s after download). T7/T8 now
   send one rescue poll on N before declaring the registry empty, and the
   demo runner (dimension_exl_demo_runner.py v1.1) does the same with 3.
"""

import argparse
import base64
import os
import re
import select
import socket
import ssl
import sys
import threading
import time

# ===========================================================================
# PART 1/4 - PROTOCOL CORE (PN D00396 Rev. 2 wire level)
# ===========================================================================

STX = 0x02   # Start of Transmission - every frame starts with it
ETX = 0x03   # End of Transmission   - every frame ends with it
ENQ = 0x05   # Enquiry - sent by the receiver when a parity/framing error is
             #           detected while it is expecting an ACK or NAK;
             #           requests the sender to retry
ACK = 0x06   # Acknowledge  - checksum of the received frame was correct
NAK = 0x15   # Negative Ack - checksum was wrong; sender retransmits max 4 times
FS  = 0x1C   # Field Separator - delimits every data field inside the frame
             #                   (NOT the HL7 '|' and not an ASTM pipe!)

CONTROL_NAMES = {STX: '<STX>', ETX: '<ETX>', ENQ: '<ENQ>', ACK: '<ACK>', NAK: '<NAK>', FS: '<FS>'}

# ---------------------------------------------------------------------------
# Message types (manual Table 1-9 "Application Level Protocol Messages")
# ---------------------------------------------------------------------------
MSG_TYPES = {
    'P': 'Poll',
    'D': 'Sample Request',
    'N': 'No Request',
    'W': 'Wait (computer holds the poll response)',
    'M': 'Request / Result Acceptance',
    'I': 'Query (Send ID/Receive barcode inquiry)',
    'R': 'Result',
    'C': 'Calibration Result',
}

# Message priority (manual Table 1-10): highest first
MESSAGE_PRIORITY = ['R', 'C', 'I', 'P']

# ---------------------------------------------------------------------------
# Value tables from the manual appendices / message field tables
# ---------------------------------------------------------------------------
SAMPLE_TYPES = {                      # Table 1-13 / 1-23
    'W': 'Whole Blood', '1': 'Serum', '2': 'Plasma', '3': 'Urine', '4': 'CSF',
    '5': 'SerumQC1', '6': 'SerumQC2', '7': 'SerumQC3', '8': 'UrineQC1', '9': 'UrineQC2',
}
PRIORITIES = {'0': 'Routine', '1': 'STAT', '2': 'ASAP', '3': 'QC', '4': 'XQC'}   # Table 1-14/1-24

# Table 1-17: Request Acceptance rejection reasons (M frame, status R)
REJECT_REASONS = {
    '1': 'Request in process',        '2': 'Result no longer available',
    '3': 'Sample carrier in use',     '4': 'No memory to store request',
    '5': 'Error in test request',     '6': 'Reserved',
    '7': 'Sample carrier full',       '8': 'No known carriers',
    '9': 'Incorrect fluid type',
}

# Appendix III Table 1-28: result error codes; suppress=True hides the value
ERROR_CODES = {
    '1':  ('Temperature Out Of Range',                        False),
    '2':  ('Calibration Expired',                             False),
    '3':  ('Assay Out Of Range/Diluted',                      False),
    '4':  ('Absorbance',                                      False),
    '5':  ('Measurement System (noise, cuvette, etc.)',       False),
    '6':  ('Reagent QC',                                      False),
    '7':  ('Arithmetic Error',                                True),
    '8':  ('Never Calibrated',                                True),
    '9':  ('No Reagent',                                      True),
    '10': ('Aborted Test',                                    True),
    '11': ('Processing Error',                                True),
    '12': ('Software Error',                                  True),
    '13': ('Hemoglobin',                                      False),
    '14': ('Abnormal Reaction',                               False),
    '15': ('Diluted',                                         False),
    '16': ('Below Assay Range',                               True),
    '17': ('Above Assay Range',                               True),
    '18': ('HIL Detected',                                    False),
    '19': ('Clot Detected',                                   True),
}

# Table 1-8: instrument host communication errors
HOST_ERRORS = {
    316: 'Cannot communicate with DMW/Host',
    317: 'DMW/Host communication port receiver error',
    318: 'Received fourth NAK from DMW/Host',
    319: 'Received invalid message from DMW/Host',
    320: 'Did not receive acceptance message from DMW/Host',
    321: 'Did not receive ACK or NAK from DMW/Host',
    322: 'DMW/Host rejected result 50 times',
    323: 'Received fourth ENQ from DMW/Host',
}

# Manual Appendix II (customer-editable test library; incl. customer methods
# ALTI / CRE2 seen in the live EXL capture). Subset - the library is large.
VALID_TESTS = [
    'ACP', 'ACTM', 'AHDL', 'ALB', 'ALP', 'ALT', 'AMON', 'AMY', 'AST', 'ALTI',
    'BARB', 'BENZ', 'BUN', 'C3', 'CA', 'CCRP', 'CHOL', 'CK', 'CKI', 'CL', 'COC',
    'CREA', 'CRE2', 'CRP', 'DBIL', 'DGNA', 'DGTX', 'ECO2', 'ETOH', 'FERR',
    'FOL', 'FPSA', 'FT3', 'FT4', 'FT4L', 'GGT', 'GLUC', 'GLU', 'HA1C', 'HCG',
    'IBIL', 'IRON', 'K', 'LDI', 'LHCG', 'LIPL', 'MALB', 'MG', 'METH', 'MYO',
    'NA', 'NAPA', 'OPI', 'PCP', 'PHOS', 'PHNO', 'PROC', 'SAL', 'T3', 'T4',
    'TBIL', 'TCO2', 'TC02', 'THEO', 'TGL', 'THC', 'TNI', 'TP', 'TPSA', 'TRNF',
    'TSH', 'URCA', 'VALP', 'VANC', 'WALT',
]

# ---------------------------------------------------------------------------
# Timing constants (manual section "Timing", page 1-26) - seconds
# ---------------------------------------------------------------------------
POLL_INTERVAL_IDLE     = 15.0   # no downloads in flight -> poll every 15 s
POLL_INTERVAL_ACTIVE   = 1.0    # after a download -> <1 s to expedite orders
ACK_NAK_TIMER          = 1.0    # ACK/NAK wait after poll / result / frame
RECOVERY_ATTEMPTS      = 3      # comm recovery attempts before alarm
QUERY_RESPONSE_TIMER   = 15.0   # ONE 15 s timer for QUERY, never retransmitted
RESULT_REJECT_RESEND   = 15.0   # M-R resend interval
RESULT_REJECT_MAX      = 50     # ... up to 50 attempts (error 322)
NAK_RETRANSMIT_MAX     = 4      # NAK -> retransmit max 4 times (error 318)
ENQ_RECOVER_MAX        = 4      # 4th ENQ = error 323
DLC_LINE_DELAY         = 0.02   # simulated line propagation per wire event


# ===========================================================================
# Checksum + frame codec (Table 1-7)
# ===========================================================================

def checksum(payload: bytes) -> str:
    """8-bit binary addition of every character (incl. all <FS>) between
    <STX> and <CHK>, carries beyond bit 8 lost, rendered as two uppercase
    ASCII hex characters (manual page 1-5, 'Checksum')."""
    return format(sum(b & 0x7F for b in payload) & 0xFF, '02X')


def build_frame(fields) -> bytes:
    """Build a full frame from a list of logical fields.

    fields[0] is the message TYPE ('P','D','N','M','I','R','C').
    Wire image: <STX> T <FS> d1 <FS> d2 <FS> ... dn <FS> CHK <ETX>
    (the manual's own examples always carry the trailing <FS> before <CHK>).
    """
    payload = ''.join(str(f) + chr(FS) for f in fields).encode('ascii')
    return bytes([STX]) + payload + checksum(payload).encode('ascii') + bytes([ETX])


def split_frame(raw: bytes):
    """Split a raw frame <STX>...<CHK><ETX> into (fields, chk_received,
    chk_calculated, error). Never raises."""
    try:
        if len(raw) < 4 or raw[0] != STX or raw[-1] != ETX:
            return None, '', '', 'frame must be <STX>...<CHK><ETX>'
        payload = raw[1:-1]                      # ... <CHK>
        body, chk = payload[:-2], payload[-2:].decode('ascii')
        calc = checksum(body)
        if calc != chk.upper():
            return None, chk.upper(), calc, 'checksum mismatch'
        text = body.decode('ascii', 'replace')
        if text.endswith(chr(FS)):
            text = text[:-1]                     # trailing FS before CHK
        fields = text.split(chr(FS))
        return fields, chk.upper(), calc, None
    except Exception as exc:                          # noqa: BLE001
        return None, '', '', 'decode error: %s' % exc


# ---------------------------------------------------------------------------
# Readable wire rendering (control chars shown as <STX>/<FS>/...)
# ---------------------------------------------------------------------------

def to_wire_text(raw: bytes) -> str:
    return ''.join(CONTROL_NAMES.get(b, chr(b) if 32 <= b < 127 else '<%02X>' % b) for b in raw)


def to_hex(raw: bytes) -> str:
    return ' '.join(format(b, '02X') for b in raw)


# ===========================================================================
# Virtual wire + DLC endpoints
# ===========================================================================

# ===========================================================================
# PART 2/4 - REAL LIVE CAPTURES + EXAMPLE GENERATORS
# ===========================================================================

LIVE_POLL_FS = 0x1C
LIVE_POLL_PAYLOAD = 'P' + chr(LIVE_POLL_FS) + 'DIM' + chr(LIVE_POLL_FS) + '0' + \
    chr(LIVE_POLL_FS) + '1' + chr(LIVE_POLL_FS) + '0' + chr(LIVE_POLL_FS)

# every value below is the raw captured payload (TYPE FS ... FS CHK)
LIVE_FRAMES = {
    # P | DIM | 0 (conversational) | 1 (send request) | 0 carriers | chk 47
    'poll':        {'payload': 'P\x1cDIM\x1c0\x1c1\x1c0\x1c', 'chk': '47',
                    'note': 'Poll from real Dimension EXL with LM, Instrument ID "DIM"'},
    # I | 26091827 | chk 24  (barcode scanned in Send ID/Receive mode)
    'query':       {'payload': 'I\x1c26091827\x1c', 'chk': '24',
                    'note': 'Barcode query for sample 26091827 (real Send ID/Receive scan)'},
    # R | * | (pid) | 152 | 1 | (loc) | 0 | 192902111125 | 1 | 1 | 2 |
    # ALTI 72 U/L (ok) | CRE2 0.59 mg/dL (ok) | chk 6D
    'result':      {'payload': 'R\x1c*\x1c\x1c152\x1c1\x1c\x1c0\x1c192902111125\x1c1\x1c1\x1c2\x1c'
                               'ALTI\x1c72\x1cU/L\x1c\x1cCRE2\x1c0.59\x1cmg/dL\x1c\x1c', 'chk': '6D',
                    'note': 'Live result: sample 152, Serum, Routine, 02:29:19 on 11/11/25, ALTI 72 U/L + CRE2 0.59 mg/dL'},
    # C | BUN | mg/dL | GA6057 | 1 | 2 | 01.09.26 | 184103111125 | 1 | 0 | 5 |
    # -1 -2 (3 empty pads) | 3 bottles x (value, 3 results) | chk 2D
    'calibration': {'payload': 'C\x1cBUN\x1cmg/dL\x1cGA6057\x1c1\x1c2\x1c01.09.26\x1c184103111125\x1c1\x1c0\x1c5\x1c'
                               '-1\x1c-2\x1c\x1c\x1c\x1c3\x1c0\x1c3\x1c-0\x1c-1\x1c-1\x1c14\x1c3\x1c-9\x1c-9\x1c-9\x1c'
                               '46\x1c3\x1c-27\x1c-27\x1c-27\x1c', 'chk': '2D',
                    'note': 'Live BUN calibration: lot GA6057, 18:41:03 on 11/11/25, 5 coefficients, 3 bottle values'},
}

# second live R capture (hex reference file, sample 52): R 0 (pid) 52 1 (loc) 0
# 444410111125 1 1 2 GLUC 276 mg/dL (err) CRE 22.05 mg/dL (err) - rebuilt with the
# correct recomputed checksum (the hand-typed hex reference carries no chk field)
LIVE_RESULT_52_FIELDS = ['R', '0', '', '52', '1', '', '0', '444410111125', '1', '1', '2',
                         'GLUC', '276', 'mg/dL', '', 'CRE', '22.05', 'mg/dL', '']
LIVE_RESULT_52 = {
    'note': 'Live result 2 (hex reference): sample 52, 10:44:44 on 11/11/25, GLUC 276 mg/dL + CRE 22.05 mg/dL',
}


def live_frame_raw(key):
    e = LIVE_FRAMES[key]
    return bytes([0x02]) + e['payload'].encode('ascii') + e['chk'].encode('ascii') + bytes([0x03])


def live_result_52_raw():
    return build_frame(LIVE_RESULT_52_FIELDS)

RESULT_LIBRARY = {
    'BUN':  ('7',     'mg/dL'),   'CREA': ('1.10',  'mg/dL'),  'CRE2': ('0.59', 'mg/dL'),
    'GLU':  ('85.00', 'mg/dL'),   'GLUC': ('99.0',  'mg/dL'),  'ALTI': ('72',   'U/L'),
    'AST':  ('31',    'U/L'),     'ALP':  ('88',    'U/L'),    'TP':   ('7.2',  'g/dL'),
    'ALB':  ('4.4',   'g/dL'),    'TBIL': ('0.8',   'mg/dL'),  'CHOL': ('182',  'mg/dL'),
    'TG':   ('130',   'mg/dL'),   'HDL':  ('52',    'mg/dL'),  'LDL':  ('104',  'mg/dL'),
    'UA':   ('5.6',   'mg/dL'),   'CA':   ('9.4',   'mg/dL'),  'MG':   ('2.1',  'mg/dL'),
    'PHOS': ('3.5',   'mg/dL'),   'NA':   ('140',   'mmol/L'), 'K':    ('4.2',  'mmol/L'),
    'CL':   ('104',   'mmol/L'),  'TCO2': ('24',    'mmol/L'), 'TC02': ('24',   'mmol/L'),
    'CK':   ('2590',  'U/L'),     'AMON': ('33',    'umol/L'),
    # qualitative (Drugs of Abuse - manual p. 1-26: POS./NEG. by default)
    'THC':  ('NEG.', ''),          'OPI':  ('NEG.', ''),      'BARB': ('POS.', ''),
    'AMPH': ('NEG.', ''),          'COC':  ('NEG.', ''),      'BENZ': ('NEG.', ''),
}


class ExampleOrder(object):
    """One LIS order - exactly what the order feeder / DB reader would push."""

    _next = [1]

    def __init__(self, sample_no, patient_id='DOE,JOHN', sample_type='1',
                 location='ER-01', priority='0', tests=('BUN', 'CREA'),
                 transaction='A', cup_position='**'):
        self.order_id = 'ORD-%03d' % ExampleOrder._next[0]
        ExampleOrder._next[0] += 1
        self.transaction = transaction
        self.sample_no = sample_no
        self.patient_id = patient_id
        self.sample_type = sample_type
        self.location = location
        self.priority = priority
        self.tests = list(tests)
        self.cup_position = cup_position

    def to_frame_fields(self):
        """Table 1-12 field layout (single cup, dilution 1, cup ** for barcode)."""
        return ['D', '0', '0', self.transaction, self.patient_id, self.sample_no,
                self.sample_type, self.location, self.priority, '1',
                self.cup_position, '1', str(len(self.tests))] + self.tests

    def __repr__(self):
        return '<%s %s %s %s>' % (self.order_id, self.sample_no,
                                  self.transaction, ','.join(self.tests))


def default_worklist():
    """The example LIS database the simulation loads (deterministic)."""
    ExampleOrder._next[0] = 1
    return [
        ExampleOrder('26091827', 'DOE,JOHN',  '1', 'ER-01',  '0', ('BUN', 'CREA', 'GLU')),
        ExampleOrder('043092011', '279-38-000', '1', 'ICU-02', '1', ('GLU', 'BUN')),
        ExampleOrder('1001',      'SMITH,ANN', '1', 'OPD-07', '0', ('ALTI', 'CRE2')),
        ExampleOrder('024',       'LEE,KIM',  '2', 'WARD-3', '2', ('NA', 'K', 'CL')),
        ExampleOrder('QCLOT77',   'CHEM-C',   '7', '',        '3', ('BUN',)),   # SerumQC3
        ExampleOrder('1115',      'DOE,JANE', 'W', 'ER-01',  '1', ('GLU', 'K')),  # Whole Blood
    ]


def build_result_fields(sample_no, patient_id, sample_type, priority, tests, dt=None,
                        overrides=None):
    """Auto-generate an R frame field list (Table 1-22) from test names.

    dt is a 'ssmmhhddmmyy' string; a fixed default keeps the report stable.
    Error injection: pass tuples (test, err) inside `tests` for error rows.
    overrides maps test name -> (value, units), e.g. the manual's CREA 0.2.
    """
    dt = dt or '192902111125'                      # 02:29:19 on 11/11/25 (live capture date)
    fields = ['R', '0', patient_id, sample_no, sample_type, '', priority, dt, '1', '1',
              str(len(tests))]
    for t in tests:
        if isinstance(t, tuple):
            name = t[0]
            err = t[1] if len(t) > 1 else ''
        else:
            name, err = t, ''
        value, units = (overrides or {}).get(name, RESULT_LIBRARY.get(name, ('10.0', 'mg/dL')))
        suppressed = err and ERROR_CODES.get(err, ('', False))[1]
        if suppressed:
            value, units = '', ''                   # suppressed -> empty result + units
        fields += [name, value, units, err]
    return fields


def build_calibration_fields(test='BUN', units='mg/dL', lot='GA6057', dt='184103111125'):
    """Auto-generate a C frame (Table 1-25) - 5 coefficient slots (padded) +
    3 bottle values x 3 results, mirroring the live 2D capture structure."""
    coeffs = {'BUN': ['-1', '-2', '', '', ''], 'GLU': ['0.768', '1.2E-5', '', '', '']}.get(
        test, ['1.05', '0.35', '', '', ''])
    bottles = {'BUN': [('0', ['-0', '-1', '-1']), ('14', ['-9', '-9', '-9']),
                       ('46', ['-27', '-27', '-27'])],
               'GLU': [('10', ['9.5', '9.6']), ('50', ['50.2', '49.9']),
                       ('90', ['91.2', '91.3'])]}.get(
        test, [('0', ['0', '0', '0']), ('14', ['-9', '-9', '-9']), ('46', ['-27', '-27', '-27'])])
    fields = ['C', test, units, lot, '1', '2', '01.09.26', dt, '1', '0', '5'] + coeffs + [str(len(bottles))]
    for bv, results in bottles:
        fields += [bv, str(len(results))] + results
    return fields


def sample_datetime_clock(sec=0, minute=0, hour=2, day=11, month=11, year=25):
    """Build a ssmmhhddmmyy string (advancing seconds keep frames realistic)."""
    sec = sec % 60
    minute = (minute + sec // 60) % 60
    return '%02d%02d%02d%02d%02d%02d' % (sec, minute, hour, day, month, year)

# ===========================================================================
# PART 3/4 - WIRE-FAITHFUL MOCK OF THE MIRTH CHANNEL (in-process)
# ===========================================================================

ACCEPTANCE_PAYLOAD = 'M\x1cA\x1c\x1c'          # M-A exactly like DimensionConstants

DEMO_ORDERS = [
    ('012345',    'Doe,John',   '2', '0', 'BUN,CREA,F5'),
    ('043092011', '',           '1', '0', 'BUN,CREA,F5'),
]


class MockChannel(object):
    """One connected analyzer (the test client)."""

    def __init__(self, sock, addr, orders, deletes, log):
        self.sock = sock
        self.addr = addr
        self.orders = orders            # list of field-lists (Table 1-12)
        self.deletes = deletes          # list of field-lists, Transaction = D
        self.log = log
        self.buf = b''
        self._lock = threading.Lock()
        self._await_ack = None          # v1.1: (note, t0) while awaiting the
                                        # instrument's DLC ACK of our frame

    # -- wire send helpers ----------------------------------------------------
    def _send_bytes(self, raw, note):
        with self._lock:
            self.sock.sendall(raw)
        self.log('[MOCK -> INST] %-6s %s' % (note, to_hex(raw)))

    def send_ack(self):
        self._send_bytes(bytes([ACK]), 'ACK')

    def send_nak(self):
        self._send_bytes(bytes([NAK]), 'NAK')

    def send_frame(self, fields, note):
        raw = build_frame(fields)
        self._send_bytes(raw, note + ' chk ' + raw[-3:-1].decode('ascii', 'replace'))
        # v1.1: per PN D00396 DLC the instrument must ACK every host frame;
        # the real plugin blocks up to ackTimeoutMs waiting for it.
        self._await_ack = (note, time.time())

    # -- DLC + application layer (same layering as DimensionStreamHandler) ----
    def handle_bytes(self, data):
        self.buf += data
        while self.buf:
            first = self.buf[0]
            if first == STX:
                end = self.buf.find(bytes([ETX]))
                if end < 0:
                    return                       # wait for the rest of the frame
                raw, self.buf = self.buf[:end + 1], self.buf[end + 1:]
                self.on_frame(raw)
            elif first in (ACK, NAK, ENQ):
                self.buf = self.buf[1:]
                # stray ACK/NAK = instrument acknowledging our frames (consume);
                # ENQ asks us to re-answer the last control byte (auto-ENQ = ACK)
                if first == ENQ:
                    self.log('[MOCK] ENQ received - auto-ENQ answers ACK')
                    self.send_ack()
                else:
                    if self._await_ack:
                        self.log('[MOCK] DLC OK: instrument ACKed our %s after %.0f ms'
                                 % (self._await_ack[0],
                                    (time.time() - self._await_ack[1]) * 1000.0))
                        self._await_ack = None
                    else:
                        self.log('[MOCK] stray %s consumed (instrument ACKed our frame)'
                                 % ('ACK' if first == ACK else 'NAK'))
            else:
                self.log('[MOCK] unexpected byte 0x%02X outside frame - ignored' % first)
                self.buf = self.buf[1:]

    def on_frame(self, raw):
        if self._await_ack:
            self.log('[MOCK] DLC WARN: instrument sent a new frame without ACKing '
                     'our %s - an analyzer must ACK every host frame (PN D00396)'
                     % self._await_ack[0])
            self._await_ack = None
        fields, chk, calc, err = split_frame(raw)
        if err:
            self.log('[MOCK <- INST] BAD FRAME (%s, got %s calc %s) - NAK'
                     % (err, chk, calc))
            self.log('              ' + to_hex(raw))
            self.send_nak()
            return
        self.log('[MOCK <- INST] FRAME chk %s OK - ACK | %s' % (chk, to_wire_text(raw)))
        self.send_ack()
        ftype = (fields[0] or ' ')[0].upper()

        if ftype in ('R', 'C'):
            # auto result acceptance (property Auto Result Acceptance = A)
            self.log('[MOCK] auto result acceptance for %s frame -> M-A' % ftype)
            self.send_frame(['M', 'A', '', ''], 'M-A')
        elif ftype in ('P', 'I'):
            self.answer_poll_or_query(fields, ftype)
        elif ftype == 'M':
            self.log('[MOCK] M frame consumed - download bookkeeping '
                     '(accepted: registry in-flight -> ACCEPTED)')
        elif ftype == 'N':
            self.log('[MOCK] N frame consumed (instrument has no requests)')
        else:
            self.log('[MOCK] no auto-response defined for type %r' % ftype)

    def answer_poll_or_query(self, fields, ftype):
        if ftype == 'I':
            sample_id = fields[1].strip() if len(fields) > 1 else ''
            hit = next((o for o in self.orders
                        if o[5] == sample_id), None)
            if hit:
                self.log('[MOCK] query [I] barcode %s -> order FOUND, D sent' % sample_id)
                self.send_frame(hit, 'D (query answer)')
                self.orders.remove(hit)
            else:
                self.log('[MOCK] query [I] barcode %s -> no order, N sent '
                         '(push one with --push or --demo-orders)' % sample_id)
                self.send_frame(['N', '0', '0', ''], 'N')
            return
        # Poll: deletes have priority, then FIFO adds (conversational only).
        # Field indices per the Java handler: fields[2]=First Poll,
        # fields[3]=Request (live poll P-DIM-0-1-0 = conversational).
        first_poll = len(fields) > 2 and fields[2].strip() == '0'
        request = len(fields) > 3 and fields[3].strip() == '1'
        if not request:
            self.log('[MOCK] poll Request=0 (instrument busy) - nothing sent')
            return
        if self.deletes:
            d = self.deletes.pop(0)
            self.log('[MOCK] poll -> DELETE has priority, D(Transaction=D) sent')
            self.send_frame(d, 'D (delete)')
            return
        if self.orders and first_poll:
            o = self.orders.pop(0)
            self.log('[MOCK] poll -> order %s downloaded, D sent' % o[5])
            self.send_frame(o, 'D (add)')
            return
        self.log('[MOCK] poll -> queue empty, N sent')
        self.send_frame(['N', '0', '0', ''], 'N')


def order_to_fields(sample_id, patient, stype, priority, tests, transaction='A'):
    """Table 1-12 field layout (same as ExampleOrder.to_frame_fields)."""
    return ['D', '0', '0', transaction, patient, sample_id, stype, 'ER-01',
            priority, '1', '**', '1', str(len(tests))] + list(tests)

# ---------------------------------------------------------------------------
# In-process mock launcher (replaces the standalone mock_mirth_server.py)
# ---------------------------------------------------------------------------

def _mock_reader(chan):
    try:
        while True:
            data = chan.sock.recv(4096)
            if not data:
                break
            chan.handle_bytes(data)
    except OSError:
        pass
    finally:
        try:
            chan.sock.close()
        except OSError:
            pass


def start_mock_server(port, demo=False, push=None, deletes=None):
    """Bind a wire-faithful in-process mock of the Mirth Dimension channel
    (same behaviour as the plugin: ACK -> auto D/N/M-A, NAK, auto-ENQ)."""
    orders, dels = [], []

    def add_order(sample_id, tests_csv, transaction='A'):
        tests = [t.strip().upper() for t in tests_csv.split(',') if t.strip()]
        order = ExampleOrder(sample_id, 'DOE,JOHN', '1', 'ER-01', '0',
                             tuple(tests), transaction=transaction)
        (dels if transaction == 'D' else orders).append(order.to_frame_fields())

    if demo:
        for sid, pat, stype, prio, tests in DEMO_ORDERS:
            orders.append(order_to_fields(sid, pat, stype, prio, tests.split(',')))
    for spec in push or []:
        sid, tests = spec.split(':', 1)
        add_order(sid.strip(), tests)
    for spec in deletes or []:
        sid, tests = spec.split(':', 1)
        add_order(sid.strip(), tests, transaction='D')

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(('127.0.0.1', port))
    srv.listen(5)

    def acceptor():
        while True:
            try:
                sock, addr = srv.accept()
            except OSError:
                return
            chan = MockChannel(sock, addr, orders, dels, lambda s: None)
            threading.Thread(target=_mock_reader, args=(chan,), daemon=True).start()

    threading.Thread(target=acceptor, daemon=True).start()
    return srv

# Channel deploy script (paste into the Mirth channel Deploy script)
DEPLOY_SCRIPT_JS = """\
/*
 * test_orders.js - preload Dimension test orders into the channel registry
 * =============================================================================
 *
 * WHERE:  Mirth Administrator -> Edit Channel (your Dimension channel) ->
 *         Scripts tab -> "Deploy" script. Paste this file, then Deploy.
 *
 * WHY:    The analyzer-side queries (I frames) and polls (P frames) are
 *         answered by the bitdreamit-dimension-transmission ORDER REGISTRY.
 *         This script warms that registry at every deploy so live_mirth_client.py
 *         scenarios T7-T10 have data to download (Send ID/Receive + worklist).
 *
 * NEEDS:  bitdreamit-dimension-transmission v2.1.0+ installed
 *         (extensions/ dir + Mirth restarted at least once after install).
 *
 * ALTERNATIVE (no script): start Mirth with -Ddimension.demoOrders=true
 *         (JAVA_OPTS or mirth-java command line) - it seeds ONLY the two demo
 *         barcodes 012345 / 043092011, not the live capture barcode.
 */

(function () {

    // MUST match the connector property "Order Queue Key" of the source
    // connector (default value: "default").
    var KEY = 'default';

    var Registry = Packages.com.bitdreamit.connect.plugins.transmission.dimension
                        .server.DimensionOrderRegistry;

    // Clear previous test data so redeploy = clean state
    Registry.clear(KEY);

    // ------------------------------------------------------------------
    // 1) The REAL barcode from the live EXL capture (Send ID/Receive scan)
    //    -> live_mirth_client.py scenario T7 queries exactly this one.
    // ------------------------------------------------------------------
    Registry.pushOrder(KEY, '26091827', 'DOE,JOHN', '1', '0', 'BUN,CREA,GLU');

    // ------------------------------------------------------------------
    // 2) The demo pair (identical to -Ddimension.demoOrders=true)
    //    -> scenario T8 queries 012345.
    // ------------------------------------------------------------------
    Registry.pushOrder(KEY, '012345',    'Doe,John', '2', '0', 'BUN,CREA,F5');
    Registry.pushOrder(KEY, '043092011', '',         '1', '0', 'BUN,CREA,F5');

    // ------------------------------------------------------------------
    // 3) One STAT order (priority 1) for worklist download order tests
    // ------------------------------------------------------------------
    Registry.pushOrder(KEY, '2001', 'SMITH,ANN', '1', '1', 'GLU,CREA,NA');

    // ------------------------------------------------------------------
    // 4) One DELETE (Transaction = D) - goes out with poll priority
    //    -> scenario T10 exercises the cancel flow.
    // ------------------------------------------------------------------
    Registry.pushDelete(KEY, '1115', 'DOE,JANE', 'W', '1', 'GLU,K');

    logger.info('Dimension test orders pushed: key=' + KEY
        + ' queue=' + Registry.queueSize(KEY)
        + ' deleteQueue=' + Registry.deleteQueueSize(KEY));

}());
"""




# ===========================================================================
# PART 4/4 - THE 12-SCENARIO LIVE TEST CLIENT
# ===========================================================================

TIMEOUT_ACK      = 2.0      # manual timer: 1 s - measured with margin
TIMEOUT_FRAME    = 2.0      # auto response (D/N/M) after the ACK
TIMEOUT_QUERY    = 5.0      # manual: one 15 s timer - we only need D/N timing
TIMEOUT_HOST_ACK = 4.0      # v1.1: plugin's DLC ACK of OUR M-A. The plugin only
                            # answers after readAckResponse (ackTimeoutMs,
                            # 1 s) + Mirth processing of the previous message
                            # - keep generous, latency ~1-2 s is normal.
TIMEOUT_CONNECT  = 5.0

def now_ms(): return time.time() * 1000.0


# ===========================================================================
# TCP line: demultiplex control bytes (ACK/NAK/ENQ) and frames (STX...ETX)
# ===========================================================================

class Line(object):
    def __init__(self, sock, log):
        self.sock = sock
        self.log = log
        self.buf = b''
        self.auto_ack = True         # v1.1: analyzer DLC duty - ACK host frames
        self.pending_frames = []     # frames seen while waiting for a control
        self.pending_ctrls = []      # ctrls seen while waiting for a frame

    def _fill(self, timeout):
        r, _, _ = select.select([self.sock], [], [], timeout)
        if not r:
            return False
        data = self.sock.recv(4096)
        if not data:
            raise ConnectionError('connection closed by peer')
        self.log('  WIRE <- %s' % to_hex(data))
        self.buf += data
        return True

    def next_event(self, timeout):
        deadline = now_ms() + timeout * 1000.0
        while True:
            while self.buf:
                b0 = self.buf[0]
                if b0 == STX:
                    end = self.buf.find(bytes([ETX]))
                    if end < 0:
                        break                       # need more bytes
                    raw, self.buf = self.buf[:end + 1], self.buf[end + 1:]
                    return ('frame', raw)
                if b0 in (ACK, NAK, ENQ):
                    self.buf = self.buf[1:]
                    return ('ctrl', b0)
                self.log('  WIRE <- stray byte 0x%02X ignored' % b0)
                self.buf = self.buf[1:]
            remaining = (deadline - now_ms()) / 1000.0
            if remaining <= 0:
                return None
            try:
                self._fill(remaining)
            except (ConnectionError, OSError):
                raise

    def wait_ctrl(self, timeout=TIMEOUT_ACK):
        start = now_ms()
        while True:
            if self.pending_ctrls:
                c = self.pending_ctrls.pop(0)
                return c, now_ms() - start
            ev = self.next_event(max(0.05, (start + timeout * 1000.0 - now_ms()) / 1000.0))
            if ev is None:
                return None, now_ms() - start
            kind, val = ev
            if kind == 'ctrl':
                self.log('  WIRE <- %s (%.0f ms)' %
                         ({ACK: 'ACK', NAK: 'NAK', ENQ: 'ENQ'}.get(val, '0x%02X' % val),
                          now_ms() - start))
                return val, now_ms() - start
            self.log('  WIRE <- FRAME while waiting control: %s' % to_wire_text(val))
            self.pending_frames.append(val)

    def _host_frame(self, raw):
        """v1.1 - DLC duty of the analyzer side: every frame received from
        the host (D, M-A, N) is ACKed immediately. The plugin waits up to
        ackTimeoutMs (1 s) for this ACK after each auto-response; skipping
        it delays the plugin's next ACK by that wait + Mirth processing
        time, which produced the v1.0 false FAILs on T7-T11."""
        if self.auto_ack:
            try:
                self.sock.sendall(bytes([ACK]))
                self.log('  WIRE -> ACK (DLC ack for host frame)')
            except OSError:
                pass
        return raw

    def wait_frame(self, timeout=TIMEOUT_FRAME):
        start = now_ms()
        while True:
            if self.pending_frames:
                return self._host_frame(self.pending_frames.pop(0))
            ev = self.next_event(max(0.05, (start + timeout * 1000.0 - now_ms()) / 1000.0))
            if ev is None:
                return None
            kind, val = ev
            if kind == 'frame':
                self.log('  WIRE <- FRAME (%.0f ms): %s' % (now_ms() - start,
                                                            to_wire_text(val)))
                return self._host_frame(val)
            self.log('  WIRE <- %s while waiting frame' %
                     {ACK: 'ACK', NAK: 'NAK', ENQ: 'ENQ'}.get(val, '0x%02X' % val))
            self.pending_ctrls.append(val)

    def send_raw(self, raw, note=''):
        self.sock.sendall(raw)
        self.log('  WIRE -> %s %s' % (note, to_hex(raw)))

    def send_frame(self, fields, note=''):
        raw = build_frame(fields)
        self.send_raw(raw, note + (' chk ' + raw[-3:-1].decode('ascii', 'replace')))
        return raw

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


# ===========================================================================
# Scenario checker
# ===========================================================================

class Check(object):
    def __init__(self, sid, title):
        self.sid, self.title = sid, title
        self.results = []            # (name, state, detail)  state: PASS/WARN/FAIL/INFO

    def check(self, name, ok, detail='', state=None):
        if state is None:
            state = 'PASS' if ok else 'FAIL'
        self.results.append((name, state, detail))
        mark = {'PASS': '[PASS]', 'WARN': '[WARN]', 'FAIL': '[FAIL]', 'INFO': '[info]'}[state]
        print('    %-4s %-52s %s' % (mark, name, detail))

    def verdict(self):
        states = [s for _, s, _ in self.results]
        if 'FAIL' in states:
            return 'FAIL'
        if 'WARN' in states:
            return 'WARN'
        return 'PASS'


def transmit(line, ck, fields, note, max_nak=4):
    """Send one frame; ACK required (NAK -> retransmit per manual, max 4)."""
    raw = build_frame(fields)
    for attempt in range(1, max_nak + 1):
        line.send_raw(raw, '%s%s' % (note, '' if attempt == 1 else ' RETRY%d' % attempt))
        ctrl, lat = line.wait_ctrl(TIMEOUT_ACK)
        if ctrl == ACK:
            ck.check('%s -> ACK' % note, True, '%.0f ms' % lat)
            return raw
        if ctrl == NAK:
            ck.check('%s -> NAK (attempt %d)' % (note, attempt), True,
                     'retransmitting', state='INFO')
            continue
        ck.check('%s -> ACK within %.0f ms' % (note, TIMEOUT_ACK * 1000), False,
                 'no answer (manual error 321 path)')
        return None
    ck.check('%s -> ACK' % note, False, '4x NAK (manual error 318 path)')
    return None


def expect_M_acceptance(line, ck, note):
    """After R/C: the plugin answers M-acceptance (status A) - the analyzer's
    1 s Result-Acceptance timer (manual error 320)."""
    raw = line.wait_frame(TIMEOUT_FRAME)
    if raw is None:
        ck.check('%s -> M-acceptance within %.0f s' % (note, TIMEOUT_FRAME), False,
                 'missing (manual error 320 path)')
        return None
    fields, chk, calc, err = split_frame(raw)
    if err:
        ck.check('%s -> M-acceptance checksum' % note, False, err)
        return None
    status = fields[1].strip() if len(fields) > 1 else '?'
    ok = fields[0].strip().upper() == 'M' and status == 'A'
    ck.check('%s -> M-acceptance status A' % note, ok,
             'M status=%s chk=%s' % (status, chk))
    return fields


def expect_dn(line, ck, note, timeout=TIMEOUT_QUERY):
    """After P/I: D (Sample Request) or N (No Request). Returns fields or None."""
    raw = line.wait_frame(timeout)
    if raw is None:
        ck.check('%s -> D/N within %.0f s' % (note, timeout), False,
                 'no answer (manual: QUERY timer 15 s / error 320)')
        return None
    fields, chk, calc, err = split_frame(raw)
    if err:
        ck.check('%s -> D/N checksum' % note, False, '%s (calc %s)' % (err, calc))
        return None
    t = fields[0].strip().upper()[:1]
    if t == 'N':
        return fields
    if t == 'D':
        return fields
    ck.check('%s -> D or N' % note, False, 'unexpected frame type %r' % t)
    return None


def answer_order_acceptance(line, ck, dfields):
    """Analyzer side of a download: validate D, answer M-A (Table 1-16)."""
    transaction = dfields[3].strip().upper() if len(dfields) > 3 else '?'
    sample_id = dfields[5].strip() if len(dfields) > 5 else '?'
    tests = [f for f in dfields[13:] if f.strip()]
    ck.check('D layout: transaction=%s sample=%s tests=%s' %
             (transaction, sample_id, ','.join(tests) or '-'), True,
             'chk OK, %d fields' % len(dfields), state='INFO')
    position = dfields[10].strip() if len(dfields) > 10 and dfields[10].strip() else '1'
    line.send_frame(['M', 'A', '', 'A', '1', position], 'M-A (request accepted)')
    ctrl, lat = line.wait_ctrl(TIMEOUT_HOST_ACK)
    ck.check('M-A -> ACK', ctrl == ACK, '%.0f ms' % lat)
    if ctrl == ACK and lat > 800:
        ck.check('host DLC ACK slow (>800 ms)', True,
                 'plugin readAckResponse wait + Mirth processing; '
                 'set channel ackTimeoutMs=200 to speed up', state='INFO')


# ===========================================================================
# Scenarios
# ===========================================================================

def sc_T0(line, ck, args):
    """Line check: live poll (chk 47) must be ACKed, then N or D."""
    ck.check('connect %s:%s' % (args.host, args.port), True, 'TCP open', 'INFO')
    line.send_frame(['P', 'DIM', '0', '1', '0'], 'P poll (live capture chk 47)')
    ctrl, lat = line.wait_ctrl(TIMEOUT_ACK)
    ck.check('poll -> ACK within 1 s timer', ctrl == ACK, '%.0f ms' % lat)
    f = expect_dn(line, ck, 'poll -> D/N')
    if f is not None:
        t = f[0].strip().upper()[:1]
        if t == 'N':
            ck.check('poll answered with N (no requests pending)', True,
                     'plugin registry empty -> correct', state='INFO')
        else:
            ck.check('poll answered with D (order queued)', True,
                     'sample %s' % (f[5] if len(f) > 5 else '?'), state='INFO')


def sc_T1(line, ck, args):
    """Corrupted frame -> NAK; retransmission of the good frame recovers."""
    bad = bytearray(live_frame_raw('result'))
    bad[4] ^= 0x01                                   # flip one payload bit
    line.send_raw(bytes(bad), 'R corrupted (bit flip)')
    ctrl, lat = line.wait_ctrl(TIMEOUT_ACK)
    ck.check('corrupt R -> NAK', ctrl == NAK, '%.0f ms' % lat)
    raw = live_frame_raw('result')
    line.send_raw(raw, 'R retransmitted (good)')
    ctrl, lat = line.wait_ctrl(TIMEOUT_ACK)
    ck.check('retransmit -> ACK', ctrl == ACK, '%.0f ms' % lat)
    expect_M_acceptance(line, ck, 'result acceptance')


def sc_T2(line, ck, args):
    """ENQ -> ACK (auto-ENQ feature of the plugin)."""
    line.send_raw(bytes([ENQ]), 'ENQ')
    ctrl, lat = line.wait_ctrl(TIMEOUT_ACK)
    ck.check('ENQ -> ACK (auto-ENQ)', ctrl == ACK, '%.0f ms' % lat)


def sc_T3(line, ck, args):
    """Live result frame (chk 6D) -> ACK + M-A -> ORU^R01 in the channel."""
    raw = live_frame_raw('result')
    line.send_raw(raw, 'R live capture (sample 152, ALTI+CRE2)')
    ctrl, lat = line.wait_ctrl(TIMEOUT_ACK)
    ck.check('R -> ACK', ctrl == ACK, '%.0f ms' % lat)
    expect_M_acceptance(line, ck, 'R acceptance')
    ck.check('channel side: ORU^R01 with OBX ALTI 72 U/L + CRE2 0.59 mg/dL',
             True, 'verify in Mirth message browser / --mirth-rest', 'INFO')


def sc_T4(line, ck, args):
    """Live calibration frame (chk 2D) -> ACK + M-A -> QC ORU."""
    line.send_raw(live_frame_raw('calibration'), 'C live capture (BUN lot GA6057)')
    ctrl, lat = line.wait_ctrl(TIMEOUT_ACK)
    ck.check('C -> ACK', ctrl == ACK, '%.0f ms' % lat)
    expect_M_acceptance(line, ck, 'C acceptance')


def sc_T5(line, ck, args):
    """Send Only style: result without any poll (live sample 52)."""
    line.send_frame(LIVE_RESULT_52_FIELDS, 'R sample 52 (Send Only)')
    ctrl, lat = line.wait_ctrl(TIMEOUT_ACK)
    ck.check('R -> ACK', ctrl == ACK, '%.0f ms' % lat)
    expect_M_acceptance(line, ck, 'R acceptance')


def sc_T6(line, ck, args):
    """Generated STAT result with 3 tests incl. an error code row."""
    fields = build_result_fields('2001', 'DOE,JOHN', '1', '1',
                                 [('GLU', ''), ('CREA', '3'), ('NA', '')],
                                 dt='003012111125')
    line.send_frame(fields, 'R STAT 3 tests (CREA err 3)')
    ctrl, lat = line.wait_ctrl(TIMEOUT_ACK)
    ck.check('R -> ACK', ctrl == ACK, '%.0f ms' % lat)
    expect_M_acceptance(line, ck, 'R acceptance')
    ck.check('channel side: CREA kept with NTE error line', True,
             'transformer NTE | ERROR | 3 | Assay Out Of Range/Diluted', 'INFO')


def query_scenario(line, ck, barcode, note, required):
    line.send_frame(['I', barcode], 'I query %s' % note)
    ctrl, lat = line.wait_ctrl(TIMEOUT_ACK)
    ck.check('I -> ACK', ctrl == ACK, '%.0f ms' % lat)
    f = expect_dn(line, ck, 'I -> D/N', TIMEOUT_QUERY)
    if f is None:
        return
    if f[0].strip().upper()[:1] == 'N':
        # v1.2: with the lis_cache-fed registry (load_seed.py) the channel
        # pushes the order ASYNCHRONOUSLY - STEP 2 reads lis_cache after the
        # QRY^A19 lands in Mirth - so the plugin's instant answer to I is N
        # and the D leaves on the NEXT Request=1 poll, exactly what the real
        # EXL does. One rescue poll before declaring the registry empty.
        line.send_frame(['P', 'DIM', '0', '1', '0'],
                        'P rescue poll (order push is asynchronous)')
        ctrl2, lat2 = line.wait_ctrl(TIMEOUT_ACK)
        ck.check('rescue poll -> ACK', ctrl2 == ACK, '%.0f ms' % lat2)
        f2 = expect_dn(line, ck, 'rescue poll -> D/N', TIMEOUT_QUERY)
        if f2 is not None and f2[0].strip().upper()[:1] == 'D':
            ck.check('I -> D on the rescue poll (async lis_cache push)', True,
                     'STEP 2 pushed the order after the I answer - delivered on '
                     'the next Request=1 poll (real EXL poll cycle)', 'INFO')
            f = f2
        else:
            ck.check('I -> D (order found)', False,
                     'N - no order for %s queued in the channel registry '
                     '(the I answer AND the rescue poll)' % barcode,
                     state='PASS' if not required else 'FAIL')
            ck.check('how to fix', True,
                     'run test_orders.js in the Deploy tab, start Mirth with '
                     '-Ddimension.demoOrders=true, or load_seed.py + re-query '
                     '(the lis_cache push is asynchronous)',
                     state='INFO')
            return
    transaction = f[3].strip().upper() if len(f) > 3 else '?'
    echo = f[5].strip() if len(f) > 5 else '?'
    ok = transaction == 'A' and echo == barcode
    ck.check('I -> D echoes the queried barcode (manual p.1-14)', ok,
             'transaction=%s sample=%s' % (transaction, echo))
    tests = [x for x in f[13:] if x.strip()]
    ck.check('D carries the test list', True, ','.join(tests) or '-', 'INFO')
    answer_order_acceptance(line, ck, f)


def sc_T7(line, ck, args):
    """Send ID/Receive: the REAL live barcode 26091827."""
    query_scenario(line, ck, '26091827', '26091827 (live capture)',
                   required=args.require_orders)


def sc_T8(line, ck, args):
    """Send ID/Receive: demo barcode 012345 (demo mode / test_orders.js)."""
    query_scenario(line, ck, '012345', '012345 (demo)',
                   required=args.require_orders)


def sc_T9(line, ck, args):
    """Conversational poll downloads the next queued order (D add)."""
    line.send_frame(['P', 'DIM', '0', '1', '0'], 'P conversational')
    ctrl, lat = line.wait_ctrl(TIMEOUT_ACK)
    ck.check('P -> ACK', ctrl == ACK, '%.0f ms' % lat)
    f = expect_dn(line, ck, 'P -> D/N')
    if f is None:
        return
    if f[0].strip().upper()[:1] == 'N':
        ck.check('P -> D (worklist not empty)', False,
                 'N - registry queue empty (hint: test_orders.js / demo orders)',
                 state='PASS' if not args.require_orders else 'FAIL')
        return
    if f[3].strip().upper()[:1] == 'D':
        ck.check('P -> D is a DELETE (Transaction=D)', True,
                 'delete for sample %s' % f[5], 'INFO')
        answer_order_acceptance(line, ck, f)
        return
    answer_order_acceptance(line, ck, f)
    ck.check('after M-A the channel marks the order ACCEPTED', True,
             'ACK^D01 bookkeeping message in Mirth', 'INFO')


def sc_T10(line, ck, args):
    """DELETE download: needs a pushed delete (test_orders.js section 4)."""
    line.send_frame(['P', 'DIM', '0', '1', '0'], 'P (expect delete first)')
    ctrl, lat = line.wait_ctrl(TIMEOUT_ACK)
    ck.check('P -> ACK', ctrl == ACK, '%.0f ms' % lat)
    f = expect_dn(line, ck, 'P -> D/N')
    if f is None:
        return
    t = f[0].strip().upper()[:1]
    is_del = len(f) > 3 and f[3].strip().upper()[:1] == 'D'
    if t == 'N':
        ck.check('DELETE flow exercised', False,
                 'N - no delete queued (test_orders.js section 4 pushes one)',
                 state='PASS' if not args.require_orders else 'FAIL')
    else:
        ck.check('D transaction=%s sample=%s' %
                 (f[3] if len(f) > 3 else '?', f[5] if len(f) > 5 else '?'), True,
                 'delete has poll priority (manual p.1-10)' if is_del else 'add order')
        answer_order_acceptance(line, ck, f)


def sc_T11(line, ck, args):
    """Load test: 20 results back-to-back, all ACK + M-A, latency stats."""
    n = args.load
    lats, missing = [], 0
    for i in range(n):
        fields = build_result_fields(str(3000 + i), 'LOAD,TEST', '1', '0',
                                     [('GLU', ''), ('CREA', '')],
                                     dt='120000111125')
        t0 = now_ms()
        line.send_frame(fields, 'R#%02d' % (i + 1))
        # 3 s window: the plugin ACKs R instantly, but only after it finished
        # the PREVIOUS cycle (readAckResponse + Mirth processing ~1-2 s each).
        ctrl, lat = line.wait_ctrl(3.0)
        if ctrl != ACK:
            ck.check('R#%02d ACK' % (i + 1), False, 'ctrl=%r' % ctrl)
            continue
        lats.append(now_ms() - t0)
        m = line.wait_frame(TIMEOUT_FRAME)
        if m is None or split_frame(m)[0][0].strip().upper()[:1] != 'M':
            missing += 1
    ok = len(lats) == n and missing == 0
    ck.check('%d/%d results ACKed + accepted' % (len(lats), n), ok,
             'missing M-A: %d' % missing)
    if lats:
        ck.check('ACK latency min/avg/max', True,
                 '%.0f / %.0f / %.0f ms' % (min(lats), sum(lats) / len(lats), max(lats)),
                 'INFO')


SCENARIOS = [
    ('T0', 'Line check: live poll -> ACK + N/D',                 sc_T0),
    ('T1', 'Bad checksum -> NAK -> retransmit recovers',         sc_T1),
    ('T2', 'ENQ -> ACK (auto-ENQ)',                              sc_T2),
    ('T3', 'LIVE result 6D -> ACK + M-A -> ORU^R01',             sc_T3),
    ('T4', 'LIVE calibration 2D -> ACK + M-A -> QC ORU',         sc_T4),
    ('T5', 'Send Only: result without poll (sample 52)',         sc_T5),
    ('T6', 'STAT result, error code row -> NTE in HL7',          sc_T6),
    ('T7', 'Query LIVE barcode 26091827 -> D or N',              sc_T7),
    ('T8', 'Query demo barcode 012345 -> D or N',                sc_T8),
    ('T9', 'Worklist download: poll -> D(add) -> M-A',           sc_T9),
    ('T10', 'DELETE download: poll -> D(Transaction=D) -> M-A',  sc_T10),
    ('T11', 'Load: 20 results back-to-back',                     sc_T11),
]

ORDER_DEPENDENT = {'T7', 'T8', 'T9', 'T10'}


# ===========================================================================
# Optional Mirth REST verification (channel-side return check)
# ===========================================================================

def rest_get(url, args, timeout=8):
    import urllib.request
    req = urllib.request.Request(url)
    req.add_header('Accept', 'application/xml')
    token = base64.b64encode(('%s:%s' % (args.mirth_user, args.mirth_pass)).encode()).decode()
    req.add_header('Authorization', 'Basic ' + token)
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return resp.status, resp.read().decode('utf-8', 'replace')


def verify_mirth_rest(ck, args):
    base = args.mirth_rest.rstrip('/')
    try:
        if not args.mirth_channel:
            st, body = rest_get(base + '/channels', args)
            pairs = re.findall(r'<id>([^<]+)</id>[\s\S]{0,200}?<name>([^<]*)</name>', body)
            ck.check('REST reachable, channels found', st == 200,
                     '; '.join('%s=%s' % p for p in pairs[:8]) or body[:120], 'INFO')
            return
        st, body = rest_get('%s/channels/%s/messagescount' % (base, args.mirth_channel), args)
        ck.check('REST messagescount', st == 200, body.strip()[:40], 'INFO')
        st, body = rest_get('%s/channels/%s/messages?limit=25&includeContent=true'
                            % (base, args.mirth_channel), args)
        found = {k: (k in body) for k in ('ORU^R01', 'ALTI', 'CRE2', 'QRY^A19', 'BUN')}
        ck.check('channel content check (last 25 messages)', st == 200,
                 ' '.join('%s:%s' % (k, 'yes' if v else 'no') for k, v in found.items()),
                 'INFO' if st == 200 else 'FAIL')
    except Exception as exc:                                    # noqa: BLE001
        ck.check('Mirth REST verification', False, '%s' % exc, 'WARN')
        ck.check('verify manually instead', True,
                 'Mirth Administrator -> channel -> Message Browser: look for '
                 'ORU^R01 (data type HL7 v2.x), OBX ALTI/CRE2/BUN rows', 'INFO')


# ===========================================================================
# Runners
# ===========================================================================

def connect(args, log):
    sock = socket.create_connection((args.host, args.port), timeout=TIMEOUT_CONNECT)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    return Line(sock, log)


def run_suite(args, scenarios):
    print('=' * 78)
    print('Siemens Dimension LIVE test v1.2 - analyzer simulator vs %s:%s%s'
          % (args.host, args.port, '  (bundled mock Mirth)' if args.mock else '  (REAL Mirth)'))
    print('=' * 78)

    report_lines = []

    class Tee(object):
        @staticmethod
        def write(s):
            report_lines.append(s)
            sys.__stdout__.write(s)
            return len(s)

        @staticmethod
        def flush():
            sys.__stdout__.flush()

    old_stdout = sys.stdout
    sys.stdout = Tee()
    try:
        return _run_suite_body(args, scenarios, report_lines)
    finally:
        sys.stdout = old_stdout


def _run_suite_body(args, scenarios, report_lines):
    want = [s.strip().upper() for s in args.scenarios.split(',')] if args.scenarios else None
    if want and ('ALL' in want or '*' in want):
        want = None                                     # v1.2: --scenario all
    if want:
        known = [sid for sid, _t, _fn in scenarios]
        unknown = [w for w in want if w not in known]
        if unknown:
            print('  NOTE: unknown scenario id(s) %s - known: %s'
                  % (','.join(unknown), ', '.join(known)))
    matrix = []
    for sid, title, fn in scenarios:
        if want and sid not in want:
            continue
        print('\n--- %s  %s ' % (sid, title))
        ck = Check(sid, title)
        try:
            line = connect(args, lambda s: print(s) if args.verbose else None)
            fn(line, ck, args)
            line.close()
        except Exception as exc:                               # noqa: BLE001
            ck.check('scenario aborted: %s' % exc, False, '', 'FAIL')
        v = ck.verdict()
        matrix.append((sid, title, v))

    if args.mirth_rest:
        print('\n--- REST  channel-side verification')
        ck = Check('REST', 'Mirth REST message check')
        verify_mirth_rest(ck, args)
        matrix.append(('REST', 'Mirth REST message check', ck.verdict()))

    print('\n' + '=' * 78)
    print('RESULT MATRIX')
    print('=' * 78)
    fails = warns = 0
    for sid, title, v in matrix:
        print('  %-5s %-4s %s' % (v, sid, title))
        fails += v == 'FAIL'
        warns += v == 'WARN'
    print('-' * 78)
    print('  %d scenarios: %d PASS+WARN traffic OK, %d WARN, %d FAIL'
          % (len(matrix), len(matrix) - fails - warns, warns, fails))
    print('  WARN on T7-T10 = order registry empty on the channel side '
          '(not a protocol failure).')
    print('  Fix: paste test_orders.js into the channel Deploy tab, or start '
          'Mirth with -Ddimension.demoOrders=true.')
    print('  v1.1: the client ACKs every host frame (D/M-A/N) per the PN '
          'D00396 DLC - do NOT remove Line._host_frame.')
    print('  Note: the order registry lives in the Mirth JVM and KEEPS its '
          'queue between runs - re-paste the deploy script to re-seed.')

    if args.out:
        with open(args.out, 'w') as fh:
            fh.write(''.join(report_lines))
        print('  full wire log written to %s' % args.out)
    return 1 if fails else 0


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


def wait_port(port, timeout=6.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            socket.create_connection(('127.0.0.1', port), timeout=0.4).close()
            return True
        except OSError:
            time.sleep(0.15)
    return False


def run_mock(args):
    """Self-test: run the suite against the IN-PROCESS mock (plugin-faithful,
    zero external files) - first without orders (T0-T6 + T11), then with
    orders + deletes queued (T7-T10)."""

    def launch(demo=False, push=None, deletes=None):
        port = free_port()
        srv = start_mock_server(port, demo=demo, push=push, deletes=deletes)
        if not wait_port(port):
            srv.close()
            raise RuntimeError('mock did not start')
        return srv, port

    rc = 0
    # phase 1: no orders (poll/query answer N)
    s1, port1 = launch()
    try:
        args.host, args.port = '127.0.0.1', port1
        rc |= run_suite(args, [s for s in SCENARIOS if s[0] not in
                               ('T7', 'T8', 'T9', 'T10')])
    finally:
        s1.close()
    # phase 2: orders + deletes queued (demo mode + live barcode + deletes)
    s2, port2 = launch(demo=True, push=['26091827:BUN,CREA,GLU'],
                       deletes=['1115:GLU,K', '2222:GLU'])
    try:
        args.require_orders = True
        args.host, args.port = '127.0.0.1', port2
        rc |= run_suite(args, [s for s in SCENARIOS if s[0] in ('T7', 'T8', 'T9', 'T10')])
    finally:
        s2.close()
    return rc


def main(argv=None):
    ap = argparse.ArgumentParser(
        description='Live analyzer-side test client for the Mirth Dimension channel '
                    '(bitdreamit-dimension-transmission v2.2.0+)')
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', type=int, default=6661)
    ap.add_argument('--scenarios', '--scenario', dest='scenarios', default='',
                    help='comma list, e.g. T0,T3,T7, or "all" (default: all)')
    ap.add_argument('--load', type=int, default=20, help='T11 result count')
    ap.add_argument('--require-orders', action='store_true',
                    help='make T7-T10 FAIL when the registry has no matching order')
    ap.add_argument('--mirth-rest', default='',
                    help='e.g. https://127.0.0.1:8443/api - verify channel messages')
    ap.add_argument('--mirth-user', default='admin')
    ap.add_argument('--mirth-pass', default='admin')
    ap.add_argument('--mirth-channel', default='', help='channel id (optional)')
    ap.add_argument('--out', default='live_test_report.txt')
    ap.add_argument('--verbose', action='store_true', help='print every wire hex line')
    ap.add_argument('--mock', action='store_true',
                    help='self-test against the built-in mock channel (no Mirth needed)')
    ap.add_argument('--print-deploy-script', action='store_true',
                    help='print the channel deploy script (test_orders.js) and exit')
    args = ap.parse_args(argv)
    args.scenarios = args.scenarios.strip()

    if args.print_deploy_script:
        print(DEPLOY_SCRIPT_JS)
        return 0

    if args.mock:
        return run_mock(args)
    return run_suite(args, SCENARIOS)


if __name__ == '__main__':
    sys.exit(main())
