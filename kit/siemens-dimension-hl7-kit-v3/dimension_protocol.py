#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dimension_protocol.py - Siemens Dimension (PN D00396 Rev. 2) wire-level protocol core
=====================================================================================

The "Java layer" of the bitdreamit architecture, reproduced 1:1 in Python:
STX / FS / ETX / ACK / NAK / ENQ control characters, the 8-bit Add-Mod-256
checksum, frame building/parsing and the data-link-control (DLC) exchange
rules of the "Dimension(R) Clinical Chemistry System Interface Specifications"
Interface Manual, PN D00396 Rev. 2, 2011/08.

Manual references (section -> code in this file):
  1-5  Data Link Protocols   -> control chars, ACK/NAK, NAK retry x4, ENQ
  1-5  Table 1-7             -> general message format <STX><TYPE><FS><data><FS><CHK><ETX>
  1-5  Checksum              -> 8-bit binary addition of all chars incl. FS
                                  between STX and CHK, parity bit 0, uppercase hex
  1-6  Table 1-8             -> host communication errors 316..323
  1-26 Timing                -> 1 s ACK/NAK timer, 3 recovery attempts,
                                  15 s result-reject resend cycle x50,
                                  QUERY = one 15 s timer, no retransmission
"""

# ---------------------------------------------------------------------------
# Control characters (PN D00396 section "Data Link Protocols", page 1-5)
# ---------------------------------------------------------------------------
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

class VirtualClock(object):
    """Scenario clock in seconds (deterministic, virtual - never sleeps)."""

    def __init__(self):
        self.now = 0.0

    def advance(self, seconds):
        self.now += seconds
        return seconds


class Wire(object):
    """The RS-232 line between instrument and computer.

    Every byte travels through push() and is written to the shared wire log,
    so the report shows the exact wire image of the whole dialogue (hex +
    annotated ASCII), both directions.

    DLC is modelled the way the manual describes it: the RECEIVER validates
    the checksum the moment the frame arrives and answers ACK or NAK before
    the application layer sees anything. This is implemented synchronously
    (wire -> dlc handler -> control byte back), which keeps the whole
    simulation deterministic and single-threaded.
    """

    def __init__(self, clock, name_a='INSTRUMENT', name_b='COMPUTER'):
        self.clock = clock
        self.name_a, self.name_b = name_a, name_b
        self._to_b, self._to_a = [], []      # frames queued for the app layers
        self._ctrl_b, self._ctrl_a = [], []  # control bytes (ACK/NAK/ENQ)
        self.log = []                        # (t, direction, kind, raw, note)
        self.dlc_a = None                    # instrument-side DLC handler
        self.dlc_b = None                    # computer-side DLC handler
        self.faults = []                     # FaultInjector hooks
        self.stats = {'frames_inst': 0, 'frames_comp': 0, 'acks': 0, 'naks': 0,
                      'enqs': 0, 'nak_retries': 0, 'corrupted': 0}

    # -- wire primitives -----------------------------------------------------
    def _route(self, to_b, raw):
        return self._to_b if to_b else self._to_a

    def _ctrl_route(self, to_b):
        # a control byte travels in the direction it was sent
        return self._ctrl_b if to_b else self._ctrl_a

    def push_frame(self, to_b, raw, note=''):
        for hook in self.faults:
            raw = hook(self, to_b, raw)
            if raw is None:
                self.log.append((self.clock.now, self._dir(to_b), 'DROPPED', b'', note))
                return
        self.log.append((self.clock.now, self._dir(to_b), 'FRAME', raw, note))
        self.stats['frames_inst' if to_b else 'frames_comp'] += 1
        self.clock.advance(DLC_LINE_DELAY)
        # synchronous DLC of the receiving side: checksum check -> ACK/NAK
        handler = self.dlc_b if to_b else self.dlc_a
        if handler is not None:
            handler(raw)

    def push_control(self, to_b, ctrl, note=''):
        for hook in self.faults:
            raw = hook(self, to_b, bytes([ctrl]))
            if raw is None:
                self.log.append((self.clock.now, self._dir(to_b), 'DROPPED', b'', note))
                return
            ctrl = raw[0]
        self.log.append((self.clock.now, self._dir(to_b),
                         {ACK: 'ACK', NAK: 'NAK', ENQ: 'ENQ'}.get(ctrl, 'CTRL'),
                         bytes([ctrl]), note))
        if ctrl == ACK:
            self.stats['acks'] += 1
        elif ctrl == NAK:
            self.stats['naks'] += 1
        elif ctrl == ENQ:
            self.stats['enqs'] += 1
        self.clock.advance(DLC_LINE_DELAY)
        self._ctrl_route(to_b).append(ctrl)
        if ctrl == ENQ:
            # the receiver asks for a retry of the last ACK/NAK (page 1-5):
            # the peer re-answers immediately with its last control byte
            endpoint = self.dlc_b if to_b else self.dlc_a
            if endpoint is not None:
                endpoint.on_enq()

    def _dir(self, to_b):
        return 'INST -> COMP' if to_b else 'COMP -> INST'


class FaultInjector(object):
    """Attach to wire.faults. Modes (one-shot or count-limited):
       'corrupt'     - flip a payload bit of the next frame(s) -> checksum error -> NAK path
       'drop_ack'    - swallow the next frame(s) on the line -> ACK/NAK timeout path
       'corrupt_ack' - corrupt the next ACK/NAK control byte -> parity error -> ENQ path
    """

    def __init__(self):
        self.mode = None
        self.count = 0

    def arm(self, mode, count=1):
        self.mode, self.count = mode, count

    def _consume(self):
        self.count -= 1
        if self.count <= 0:
            self.mode = None

    def __call__(self, wire, to_b, raw):
        mode = self.mode
        if mode == 'corrupt' and len(raw) > 6:
            self._consume()
            raw = bytearray(raw)
            raw[2] = raw[2] ^ 0x01
            raw = bytes(raw)
            wire.stats['corrupted'] += 1
        elif mode == 'drop_ack':
            self._consume()
            return None
        elif mode == 'corrupt_ack' and len(raw) == 1:
            self._consume()
            raw = bytes([raw[0] ^ 0x20])       # parity/framing error on the control byte
        return raw


class DlcEndpoint(object):
    """One end of the line: data link control + application inbox.

    send_message()  - transmit a frame; on NAK retransmit up to 4 times
                      (4th NAK = host error 318); if the ACK/NAK never comes,
                      recover up to 3 times (host error 321).
    handle_frame()  - receiver DLC: checksum check, ACK/NAK, valid frames go
                      to the application inbox.
    take_frame()    - application layer pops the next validated frame.
    send_control()/take_controls() - ENQ handling for parity-error recovery.
    """

    def __init__(self, wire, is_instrument):
        self.wire = wire
        self.is_instrument = is_instrument
        self.app_inbox = []                  # validated frames for the app layer
        self.controls = []                   # received ACK/NAK/ENQ
        self.last_control_sent = None
        self.errors = []                     # raised host error codes (Table 1-8)
        self.log_fn = lambda text: None

    def __call__(self, raw):
        self.handle_frame(raw)

    # -- receive side (registered as the wire's DLC handler) ------------------
    def handle_frame(self, raw):
        fields, chk, calc, err = split_frame(raw)
        # the ACK/NAK travels BACK to the sender: if I am the instrument the
        # sender is the computer (to_b=True = my own direction), and vice versa
        to_sender = self.is_instrument
        if err:
            self.last_control_sent = NAK
            self.wire.push_control(to_sender, NAK, 'checksum BAD (got %s, calc %s)' % (chk, calc))
            self.log_fn('[dlc] frame rejected - NAK sent (%s)' % err)
            return
        self.last_control_sent = ACK
        self.wire.push_control(to_sender, ACK, 'checksum %s OK' % chk)
        self.log_fn('[dlc] checksum %s verified OK - ACK sent' % chk)
        self.app_inbox.append(raw)

    def on_enq(self):
        """Peer detected a parity/framing error while waiting for our ACK/NAK
        and sent ENQ - we re-answer with our last control byte (page 1-5)."""
        if self.last_control_sent is not None:
            self.wire.push_control(self.is_instrument, self.last_control_sent,
                                   're-answer after ENQ line reset')

    # -- send side -------------------------------------------------------------
    def send_message(self, fields, note='', retransmit_note=''):
        """Send one frame with the full NAK/timeout handling of page 1-5/1-26."""
        attempt = 0
        while True:
            attempt += 1
            self.wire.push_frame(self.is_instrument, build_frame(fields),
                                 note if attempt == 1 else
                                 (retransmit_note or note) + ' - RETRANSMISSION %d' % attempt)
            ack = self.wait_ack()
            if ack == ACK:
                return True
            if ack == NAK:
                if attempt >= NAK_RETRANSMIT_MAX:
                    self.errors.append(318)
                    self.log_fn('[dlc] ERROR 318 - fourth NAK received, message abandoned')
                    return False
                self.wire.stats['nak_retries'] += 1
                self.log_fn('[dlc] NAK received - retransmitting (attempt %d of max %d)'
                            % (attempt + 1, NAK_RETRANSMIT_MAX))
                continue
            # no ACK/NAK within the 1 s timer -> communication recovery (page 1-26)
            ack = None
            ok = False
            for recovery in range(1, RECOVERY_ATTEMPTS + 1):
                self.log_fn('[dlc] ACK/NAK timer (1 s) expired - communication recovery '
                            'attempt %d of %d' % (recovery, RECOVERY_ATTEMPTS))
                self.clock_advance(ACK_NAK_TIMER)
                self.wire.push_frame(self.is_instrument, build_frame(fields),
                                     note + ' - recovery retransmission %d' % recovery)
                ack = self.wait_ack()
                if ack == ACK:
                    ok = True
                    break
                if ack == NAK:
                    break
            if ok:
                return True
            if ack == NAK:
                continue
            self.errors.append(321)
            self.log_fn('[dlc] ERROR 321 - no ACK/NAK from host after 3 recovery attempts')
            return False

    def wait_ack(self):
        """Drain the control inbox: first ACK/NAK wins. A corrupted control
        byte (parity/framing error while expecting ACK/NAK) triggers the ENQ
        path of page 1-5; the peer re-answers synchronously."""
        guard = 0
        while True:
            if self.controls:
                ctrl = self.controls.pop(0)
                if ctrl in (ACK, NAK):
                    return ctrl
                if ctrl == ENQ:
                    self.log_fn('[dlc] ENQ received - line reset by peer, waiting for re-answer')
                    continue
                self.log_fn('[dlc] parity/framing error while expecting ACK/NAK '
                            '(got 0x%02X) - sending ENQ' % ctrl)
                self.wire.push_control(self.is_instrument, ENQ,
                                       'ENQ - parity error during ACK/NAK wait')
                continue
            guard += 1
            if guard > 2:
                return None

    def clock_advance(self, seconds):
        self.wire.clock.advance(seconds)

    def send_control(self, ctrl, note=''):
        """Send a control byte (ENQ) toward the peer."""
        self.last_control_sent = ctrl
        self.wire.push_control(self.is_instrument, ctrl, note)

    def take_frame(self):
        """Application layer: pop the next validated frame (or None)."""
        return self.app_inbox.pop(0) if self.app_inbox else None

    def take_controls(self):
        out, self.controls = self.controls, []
        return out


def link_endpoints(wire, log_a=None, log_b=None):
    """Create the two DLC endpoints of a wire and register them.
    Each endpoint's control inbox IS the wire's control queue for its side.
    Returns (instrument_endpoint, computer_endpoint)."""
    inst = DlcEndpoint(wire, is_instrument=True)
    comp = DlcEndpoint(wire, is_instrument=False)
    inst.log_fn = log_a or (lambda text: None)
    comp.log_fn = log_b or (lambda text: None)
    inst.controls = wire._ctrl_a          # instrument control inbox
    comp.controls = wire._ctrl_b          # computer control inbox
    wire.dlc_a = inst
    wire.dlc_b = comp
    return inst, comp
