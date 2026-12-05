#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mock_mirth_server.py - wire-faithful TCP mock of a real Mirth Connect channel
=============================================================================

Emulates EXACTLY the wire behaviour of the
"bitdreamit-dimension-transmission v2.2.0 (HL7 mode)" plugin running inside a
Mirth TCP Listener (Siemens Dimension transmission mode, Response = None):

    inbound valid frame      -> 0x06 (ACK) immediately, then auto-response
      P (conversational)     -> D (Sample Request) when an order is queued,
                                otherwise N (No Request)
      I (barcode query)      -> D echoing the queried Sample ID when found,
                                otherwise N
      R / C (result/calib)   -> M-acceptance frame  M <FS> A <FS> <FS>  (chk E2)
    inbound bad checksum     -> 0x15 (NAK)
    inbound ENQ              -> 0x06 (ACK, auto-ENQ)
    inbound M / N            -> consumed silently (bookkeeping only)

This lets you prove the live test client end-to-end BEFORE pointing it at the
real Mirth server, and diagnose whether a failure is on the wire side or the
Mirth side. The server-side HL7/E4X conversion happens inside Mirth only -
the mock prints the frames it received instead.

Usage:
    python3 dimension_mock_channel.py --port 6661 --demo-orders
    python3 dimension_mock_channel.py --port 6661            # no orders: I/P answer N
    python3 mock_mirth_server.py --push 26091827:BUN,CREA,GLU --push 012345:GLU

Console output shows every frame received (hex + ASCII) and every byte sent.
"""

import argparse
import socket
import sys
import threading

from dimension_protocol import (ACK, NAK, ENQ, STX, ETX, build_frame,
                               split_frame, to_hex, to_wire_text)
from dimension_examples import ExampleOrder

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
                    self.log('[MOCK] stray %s consumed (instrument ACKed our frame)'
                             % ('ACK' if first == ACK else 'NAK'))
            else:
                self.log('[MOCK] unexpected byte 0x%02X outside frame - ignored' % first)
                self.buf = self.buf[1:]

    def on_frame(self, raw):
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


def main(argv=None):
    ap = argparse.ArgumentParser(
        description='Wire-faithful TCP mock of the Mirth Dimension channel '
                    '(bitdreamit-dimension-transmission v2.2.0 behaviour)')
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', type=int, default=6661)
    ap.add_argument('--demo-orders', action='store_true',
                    help='seed barcodes 012345 / 043092011 (like '
                         '-Ddimension.demoOrders=true on real Mirth)')
    ap.add_argument('--push', action='append', default=[],
                    metavar='BARCODE:TESTS[,TEST..]',
                    help='queue an order, e.g. --push 26091827:BUN,CREA,GLU')
    ap.add_argument('--delete', action='append', default=[],
                    metavar='BARCODE:TESTS[,TEST..]',
                    help='queue a DELETE (Transaction=D) for the next poll')
    ap.add_argument('--quiet', action='store_true', help='suppress MOCK log lines')
    args = ap.parse_args(argv)

    orders, deletes = [], []

    def add_order(sample_id, tests_csv, transaction='A'):
        tests = [t.strip().upper() for t in tests_csv.split(',') if t.strip()]
        order = ExampleOrder(sample_id, 'DOE,JOHN', '1', 'ER-01', '0',
                             tuple(tests), transaction=transaction)
        (deletes if transaction == 'D' else orders).append(order.to_frame_fields())

    if args.demo_orders:
        for sid, pat, stype, prio, tests in DEMO_ORDERS:
            orders.append(order_to_fields(sid, pat, stype, prio, tests.split(',')))
    for spec in args.push:
        if ':' not in spec:
            print('bad --push %r (want BARCODE:TESTS)' % spec, file=sys.stderr)
            return 2
        sid, tests = spec.split(':', 1)
        add_order(sid.strip(), tests)
    for spec in args.delete:
        if ':' not in spec:
            print('bad --delete %r (want BARCODE:TESTS)' % spec, file=sys.stderr)
            return 2
        sid, tests = spec.split(':', 1)
        add_order(sid.strip(), tests, transaction='D')

    state = {'log': (lambda s: None) if args.quiet else
             (lambda s: print(s, flush=True))}

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((args.host, args.port))
    srv.listen(5)
    if not args.quiet:
        print('mock Dimension channel (dimension_mock_channel.py) listening on %s:%d '
              '(orders=%d deletes=%d demo=%s)'
              % (args.host, args.port, len(orders), len(deletes), args.demo_orders),
              flush=True)

    def acceptor():
        while True:
            try:
                sock, addr = srv.accept()
            except OSError:
                return
            state['log']('[MOCK] analyzer connected from %s:%d' % addr[:2])
            chan = MockChannel(sock, addr, orders, deletes,
                               state['log'] if not args.quiet else lambda s: None)
            threading.Thread(target=reader, args=(chan,), daemon=True).start()

    def reader(chan):
        try:
            while True:
                data = chan.sock.recv(4096)
                if not data:
                    break
                chan.handle_bytes(data)
        except OSError:
            pass
        finally:
            state['log']('[MOCK] connection closed')
            try:
                chan.sock.close()
            except OSError:
                pass

    acceptor()
    return 0


if __name__ == '__main__':
    sys.exit(main())
