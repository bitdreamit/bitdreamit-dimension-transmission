# Siemens Dimension EXL ↔ LIS — ALL-IN-ONE documentation
## kit `siemens-dimension-hl7-kit-v3` · Mirth Connect 4.5.2 · bitdreamit-dimension-transmission v2.2.0

**This single file is the complete documentation for the kit.** It replaces and merges the
previously separate docs (00-START-HERE, wire dialect, A-to-Z, bidirectional guide, plugin
install, datatype guide, TCP/RS232 guides, troubleshooting, fix notes, scenarios). Everything
an installer, operator, tester or developer needs is below.

- Analyzer: Siemens Dimension EXL (with LM module) — host interface manual **PN D00396 Rev. 2 (2011/08)**
- Engine: Mirth Connect 4.5.2 + the **"Siemens Dimension"** transmission mode plugin
  `bitdreamit-dimension-transmission v2.2.0` (HL7 output build)
- Channel: `DimensionEXL-wl-tcp-menual-v2` (id `d1a00002-0000-4000-8000-00000000d002`), TCP **6661**,
  built on the **MaglumiX8-wl-tcp-menual-v5 pattern body** (fleet generation: ErbaXL v15 /
  Pentra 400 v6 / MaglumiX8 v5) with the Dimension wire swapped in
- LIS side: `lis_cache` DB (MariaDB or PostgreSQL) → Laravel (`lis_sync_push` consumes the queued rows)

> The requirement this kit implements, verbatim: *"i need siemens dimension like Maglumi
> pattern but transmission mode dimensions"* — Maglumi channel pattern as the body,
> `DimensionTransmissionModeProperties` as the wire.

---

## Contents

1. [Kit contents](#1-kit-contents)
2. [The 60-second picture](#2-the-60-second-picture)
3. [Install (first time)](#3-install-first-time)
4. [Configuration (what you actually edit)](#4-configuration)
5. [PN D00396 wire dialect](#5-pn-d00396-wire-dialect)
6. [Bidirectional communication — and the MLLP question](#6-bidirectional-communication)
7. [The order flow end-to-end — and why the I query answers N first](#7-the-order-flow)
8. [The lis_cache database and the seed loader](#8-the-lis_cache-database)
9. [Demo tooling — every command and what you should see](#9-demo-tooling)
10. [Testing (three layers)](#10-testing)
11. [Troubleshooting index](#11-troubleshooting-index)
12. [Ports and fleet coexistence](#12-ports-and-fleet-coexistence)
13. [Glossary](#13-glossary)
14. [Version history](#14-version-history)

---

## 1. Kit contents

| Path | What it is |
|---|---|
| `channel/DimensionEXL-wl-tcp-menual-v2.xml` | **THE channel** — Maglumi v5 skeleton + Dimension transmission mode. Import this. |
| `channel-src/*.js` | The channel's 9 scripts as plain .js (review copies extracted from the XML): `step1.js` (CFG + MACHINE_CONFIG + parse), `step2.js` (serve + registry), `step3.js` (mapping + Laravel payload), `writer.js` (lis_cache DB Writer), `deploy.js` / `undeploy.js`, `dest1_mirror_*`, `dest2_writer_filter.js` |
| `plugin/bitdreamit-dimension-transmission-v2.2.0-hl7.zip` | The extension package (shared + server + client jars + plugin.xml + transmissionmode.xml) |
| `load_seed.py` / `load_seed.bat` | Schema-aware seed loader **v5.1** (pymysql) with the UUID pre-flight |
| `dimension-exl-lis-cache-seed-v2-mariadb.sql` | lis_cache demo seed, MariaDB flavor (coexists with ErbaXL/MaglumiX8 rows) |
| `dimension-exl-lis-cache-seed-v2-postgres.sql` | Same seed, PostgreSQL flavor |
| `dimension_protocol.py` | PN D00396 Python codec (checksum, frame build/split) |
| `dimension_exl_demo_runner.py` | Demo runner **v1.1** — query (I→poll→D), results (R→M-A), QC (C→M-A), poll, selftest |
| `dimension_exl_simulator.py` | Analyzer-side simulator **v1.2** — 12 scenarios T0–T11 vs a REAL Mirth |
| `dimension_live_test.py` | Twin of the simulator (same scenarios, own name for ops habit) |
| `dimension_mock_channel.py` | Mock Mirth channel — test the tools without Mirth |
| `dimension_examples.py` | Copy-paste frame examples |
| `scripts/` | `build_channel_xml_v2.py` (the builder), `validate_channel_xml.py` (pre-import guard), `validate_seed_dimension.py` (16 checks), `test_channel_logic.js` (offline harness, 97 assertions), `channel_runtime.js`, `check_port_6661.sh/.bat`, `run_all_checks.sh`, `demo_db.js`, `extract_channel_src_v2.py` |
| `ALL-IN-ONE.md` | **This document** |

## 2. The 60-second picture

```
[Dimension EXL] --RS232--> [USR serial-to-TCP converter] --\
                                                            \  (both land here)
[Dimension EXL] ------------- direct TCP --------------------+==> [Mirth TCP 6661]
                                                             |    'Siemens Dimension'
                                                             |    transmission mode (v2.2.0)
                                                             v
                                                    plugin owns the PN D00396 wire
                                          (DLC ACK/NAK, auto M-A, auto poll D/N, ENQ-ACK)
                                                             |  converts to standard HL7 v2.5.1
                                                             v
                       STEP 1 CFG+MACHINE_CONFIG+parse -> STEP 2 serve+registry
                        -> STEP 3 mapping+Laravel payload -> lis_cache DB Writer
                                                             -> TCP Sender (optional mirror, OFF)
```

Identity card (paste into your ops notes):

```
channel name : DimensionEXL-wl-tcp-menual-v2
channel id   : d1a00002-0000-4000-8000-00000000d002      (v1 lineage: ...d001)
revision     : 1        message storage: DEVELOPMENT
listener     : 0.0.0.0:6661   serverMode=true   responseVariable=None
transmission : DimensionTransmissionModeProperties  pluginPointName='Siemens Dimension'
               messageOutputFormat=HL7_V2  orderQueueKey=default  ackTimeoutMs=200
               frameTimeoutMs=5000  maxRetransmissions=4
inbound/outbound data types: HL7V2 / HL7V2 (pairing rule!)
device_model : 'DimensionEXL'   PEER_APP: 'Dimension'
registry key : default  (= CFG.REGISTRY_KEY in STEP 1 - keep in sync)
machine_id   : 01a23811-0000-7000-8000-d1a00000e001        (DEMO - paste yours)
api_key      : 01a23810-0000-7000-8000-d1a00000e002        (DEMO - paste yours)
components   : 8 (GLU x5 family, ALTI, CRE2, BUN)
run_id       : 'DimensionEXL-<MSH-10>'   (wire-replay safe)
mirror       : OFF (placeholder 127.0.0.1:6663 - set CFG.MIRROR_HOST/MIRROR_PORT to enable)
```

## 3. Install (first time)

### 3.1 The extension

```bash
# stop Mirth first
unzip plugin/bitdreamit-dimension-transmission-v2.2.0-hl7.zip \
      -d $MIRTH_HOME/extensions/bitdreamit-dimension-transmission/
# verify the layout:
#   $MIRTH_HOME/extensions/bitdreamit-dimension-transmission/plugin.xml
#   .../bitdreamit-dimension-transmission-shared.jar
#   .../bitdreamit-dimension-transmission-server.jar
#   .../bitdreamit-dimension-transmission-client.jar
#   .../transmissionmode.xml
# start Mirth
```

Verify: open any TCP Listener connector → Transmission Mode dropdown → **"Siemens Dimension"**
must be listed (pluginPointName). Version check: Mirth Extension list shows 2.2.0.

**The pairing rule (break it and nothing works):**

| Leg | Required value | Where |
|---|---|---|
| plugin version | ≥ 2.2.0 | extensions folder |
| `messageOutputFormat` | `HL7_V2` | channel transmission block |
| source inbound data type | `HL7V2` | channel source transformer |

All three are already set in `DimensionEXL-wl-tcp-menual-v2.xml`. If you switch
`messageOutputFormat` to `RAW`, you MUST also switch inbound to `RAW` — and then the fleet
scripts will not parse (they expect HL7). Symptom of a broken pairing at runtime: HL7 parse
errors like "Element type R" (RAW bytes fed to the HL7 parser).

The channel XML references these plugin classes; all must exist in the installed jars —
install first, import second:

- `com.bitdreamit.connect.plugins.transmission.dimension.shared.DimensionTransmissionModeProperties`
- `com.bitdreamit.connect.plugins.transmission.dimension.server.DimensionOrderRegistry`

Importing a channel never modifies the extension package — the jars stay byte-identical.

### 3.2 The database + demo seed

```bash
python load_seed.py          # MariaDB on 127.0.0.1:3306 as user 'mirth' (prompts for password)
```

The loader is schema-aware: if `lis_cache` with all 3 tables already exists, DDL is skipped and
no CREATE privilege is needed. It fails fast on any invalid UUID BEFORE touching the server
(v5.1 pre-flight), commits all-or-nothing, and is idempotent (scoped DELETEs first). See §8.

### 3.3 The channel

```bash
python scripts/validate_channel_xml.py channel/DimensionEXL-wl-tcp-menual-v2.xml   # ALL GREEN
bash scripts/check_port_6661.sh        # 6661 must be free - stop any OLD Dimension channel first
```

Then Mirth dashboard → Import Channel → pick the XML → **Deploy**.

### 3.4 Optional JVM flags (bench only)

```
-Ddimension.wireDebug=true      # per-frame wire log, logger 'dimension.wire'
-Ddimension.demoOrders=true     # registry demo orders at startup (T7-T10 without SQL)
-Ddimension.pollDownload=false  # disable plugin-side poll downloads (feeder owns them)
```

## 4. Configuration

All runtime config lives in ONE place: the STEP 1 CFG + MACHINE_CONFIG blocks in the source
transformer (`channel-src/step1.js` is the review copy).

| Switch | Default | Meaning |
|---|---|---|
| `machine_id` / `api_key` | demo pair `...d1a00000e001/e002` | paste YOUR Laravel registration pair |
| `serve_orders` | true | false = never download orders (plugin answers N) |
| `REGISTRY_KEY` | 'default' | MUST equal the transmission block's `orderQueueKey` |
| `DB_FLAVOR` / `DB_DRIVER` / `DB_URL` / `DB_USER` / `DB_PASS` | MariaDB demo (`jdbc:mysql://127.0.0.1:3306/lis_cache...`, user `mirth`) | the lis_cache connection STEP 2 and the Writer use |
| `MATCH_DEVICE_MODEL` | true | worklist lookups also filter `device_model='DimensionEXL'` |
| `MIRROR_HOST` / `MIRROR_PORT` | '' / 0 | enable the MLLP mirror destination (keep OFF unless wanted) |
| `OMIT_ROWS_WITHOUT_TEST_ID` | true | null-target rows skipped loudly |
| `SAMPLE_TYPE_CODE_MAP` | 1/2/3/4/W | lis_worklists.sample_type → Dimension digit (Table 1-12) |
| `PRIORITY_CODE_MAP` | 0/1 | routine vs STAT/urgent |
| `MAX_SAMPLE_ID_LENGTH` | 12 | Sample # field limit (Table 1-12) |
| `MAX_PATIENT_LENGTH` | 27 | patient name field limit |
| components[] | 8 demo rows | code/suffix/unit/targets/functions — the teaching config |

After editing STEP 1, REBUILD the channel XML
(`python3 scripts/build_channel_xml_v2.py` regenerates from the same body) — the deploy script
inlines build-time literals and a plain re-import does NOT refresh them.

## 5. PN D00396 wire dialect

Scope: the wire the **bitdreamit-dimension v2.2.0** transmission mode speaks on TCP 6661, and the
exact HL7 the channel sees after conversion. Source: PN D00396 Rev. 2 (2011/08) coverage audit +
live captures (11-Nov-2025, EXL with LM).

### 5.1 Frame layout

```
  <STX> TYPE <FS> data <FS> CHK <ETX>
    0x02  1B   0x1C  ...   0x1C  2B   0x03
```

| Byte | Value | Meaning |
|---|---|---|
| STX | `0x02` (startOfMessageBytes 02) | frame start |
| TYPE | one ASCII letter | frame type (§5.2) |
| FS | `0x1C` = 28 (fieldSeparatorByte 28) | separator before data and before CHK |
| data | TYPE-specific ASCII fields | field tables per manual (Table 1-12 for D) |
| CHK | 2 upper-case hex digits | **Add-Mod-256** checksum |
| ETX | `0x03` (endOfMessageBytes 03) | frame end |

**Checksum** (useChecksum=true, checksumByteLength=2): sum of every byte **between `<STX>` and
`<CHK>`** — TYPE, data, all FS separators; STX, CHK and ETX are NOT included — with carries
beyond bit 8 lost (mod 256), printed as 2 upper-case hex digits. The shipped codec even masks
each byte to 7 bits before summing (manual p.1-5). Worked example from the live captures:

```
poll frame: 02 50 1C 44 49 4D 1C 30 1C 31 1C 30 1C 34 37 03
            P | DIM | 0 | 1 | 0  ->  sum 0x250+0x1C*4+0x4449... = 0x47 -> "47"
```

**DLC rules (symmetric):**

- Every frame received is ACKed (`0x06`) or NAKed (`0x15`) — **both sides**; NAK on checksum or
  framing error; the sender retransmits up to **maxRetransmissions=4**.
- `ackTimeoutMs=200` (wait for ACK), `frameTimeoutMs=5000` (wait for a frame once ENQ accepted).
- Session start: instrument sends **ENQ `0x05`**, LIS answers **ACK** (autoEnqAck=true).
- LIS = **server** (TCP 6661, serverMode=true); instrument = client — it owns the dialogue
  (ENQ, polls, uploads); the LIS never talks first.

### 5.2 Frame types and the plugin's auto-behaviour

| TYPE | Direction | Purpose | Who handles it |
|---|---|---|---|
| P | INST→LIS | poll ("anything for me?") | **plugin auto**: answers `D` (download from DimensionOrderRegistry) or `N` (No Request) — autoPollResponse=true |
| N | LIS→INST | No Request | plugin auto |
| D | LIS→INST | download: ADD (transaction A) or **DELETE (transaction D — poll priority, manual p.1-10)** | plugin builds the frame from the registry order (Table 1-12 layout) |
| M | INST→LIS | order-level acceptance: M-A (accepted) / M-R (rejected, reason) | plugin converts → `ACK^D01` MSA\|AA / MSA\|AE\|id\|reason; auto-ACKs the wire layer (autoResultAcceptance=true, status A) |
| R | INST→LIS | patient result | plugin converts → `ORU^R01` → STEP 3 |
| C | INST→LIS | calibration result | plugin converts → `ORU^R01` with **OBR-4.2 = CALIBRATION** → STEP 3 QC composite |
| I | INST→LIS | barcode inquiry (host query) | plugin converts → `QRY^A19` → STEP 2 registry push |

Poll cadence: idle every **15 s**; **1 s** after any download (manual p.1-24); DELETE downloads
outrank ADDs. The plugin keeps its own state machine — the channel scripts NEVER touch the wire.

### 5.3 HL7 the channel sees (messageOutputFormat=HL7_V2)

**R → ORU^R01 (patient result):**

```
MSH|^~\&|DimensionEXL|Dimension|LIS|LIS|20251111||ORU^R01|DIM152...|P|2.5.1
PID|1||Doe,John|||
OBR|1|||ALT (SGPT)^||||...|||20251111103000        <- OBR-4.1 = Sample # (THE barcode)
OBX|1|NM|ALTI||72|U/L||...||||F||||20251111103000
NTE|||Error 3: Assay Out Of Range/Diluted          <- analyzer faults arrive as NTE rows
NTE|||SAMPLE_TYPE|Serum                            <- Dimension trace rows (STEP 3 specimen block)
NTE|||PRIORITY|Routine
```

- **barcode = OBR-4.1** (the Sample #) — PID-3 carries patient text (`Doe,John`) or is empty.
- OBX-3.1 = the Dimension application mnemonic — the SAME spelling the download registry pushes
  (one spelling everywhere: ALTI / CRE2 / GLU / BUN).
- Multi-test results arrive as multiple OBR groups in one ORU (the plugin splits per frame).

**C → ORU^R01 (calibration, OBR-4.2 = CALIBRATION):**

```
MSH|...||ORU^R01|DIMCALGLU...|P|2.5.1
OBR|1|||GLU^CALIBRATION||||...|||20251111103000
OBX|1|NM|GLU||...|mg/dL|...|LOT|GA6057...
```
STEP 3 stores it under the QC composite barcode `GLU^GA6057^CAL` (test^lot^CAL) and keeps the LOT
passthrough row.

**I → QRY^A19 (barcode query):**

```
MSH|...||QRY^A19|DIMQRY...|P|2.5.1
QRD|...|...|26091827
PID|1||26091827|||
```
Barcode in **PID-3.1** (also echoed in QRD-8). STEP 2 reads lis_cache, applies the serve cascade
+ download gate and pushes into the registry; the plugin answers the NEXT poll with the D frame —
1 s post-download cycle, so the answer lands within seconds.

**M → ACK^D01 (order acceptance):**

```
MSA|AA|<control id>                    -> STEP 2 confirmLastDownload: served rows -> processing
MSA|AE|<id>|<reason>                   -> STEP 2 rejectLastDownload: requeue + loud reason log
                                          (reason 5 = "Error in test request" = unmapped test name:
                                          fix the LIS order, not the channel)
```

### 5.4 D frame layout (Table 1-12, what the registry push becomes)

```
02 44 1C <transaction> <sample id> <patient> <sample type> <priority> <test,test,...> 1C <CHK> 03
   transaction: A = ADD, D = DELETE (DELETE has poll priority)
   sample id  : <= 12 chars (Sample # field limit)
   patient    : <= 27 chars
   sample type: 1 serum, 2 plasma, 3 urine, 4 CSF, W WB      (CFG.SAMPLE_TYPE_CODE_MAP)
   priority   : 0 routine, 1 STAT, 2 ASAP, 3 QC, 4 XQC       (CFG.PRIORITY_CODE_MAP)
   tests      : Dimension application mnemonics, comma-separated, gate-filtered
```
Instrument rejects unknown applications with M-R reason 5 — the download gate exists so this
never happens from lis_cache rows.

Registry facts: JVM-wide, keyed by `orderQueueKey` (default) — `CFG.REGISTRY_KEY` in STEP 1 MUST
equal it; the registry **survives undeploy** (restart Mirth or re-seed to clear).

## 6. Bidirectional communication
### — and the answer to "Source says Siemens Dimension, destination shows MLLP"

The question, verbatim:

> tcp SENDER SOURCE TRANSMISSION MODE SIEMEND DIMENTION BUT DISTINATION IT SHOW mllP
> so how bidireactional comunication ni dimention

You open the channel in Mirth and see:

| Connector | Type | Transmission mode shown |
|---|---|---|
| **Source** | TCP Listener, port 6661 | **Siemens Dimension** (`DimensionTransmissionModeProperties`) |
| **Destination 1** | TCP Sender "(optional mirror)" | **MLLP** (`MLLPModeProperties`) |
| **Destination 2** | JavaScript Writer "lis_cache DB Writer" | (no transmission mode - it writes SQL, not TCP) |

The short answer:

> **The MLLP TCP Sender destination is NOT the road to the analyzer.**
> ALL analyzer traffic — results UP and worklists DOWN — flows through the ONE
> Source listener socket in "Siemens Dimension" mode. The MLLP sender is an
> optional mirror that forwards the *normalized HL7* to a THIRD system
> (a mock LIS, a monitoring port, a second LIS). It ships **disabled**
> (filter OFF) and it never touches the Dimension.

### 6.1 One socket, two directions

PN D00396 is a **half-duplex, single-session, symmetric-ACK** protocol. The analyzer is the TCP
**client**: it dials your Mirth server (LIS host) on port 6661 and keeps that one session open
forever. Both directions use the SAME frame format and the SAME transmission mode:

```
              Siemens Dimension EXL  (TCP CLIENT)
              analyzer LIS-host settings: IP = your Mirth server, port = 6661
                            |
                            |   ONE TCP session - PN D00396 frames
                            |   <STX>TYPE<FS>data<FS>CHK<ETX>
                            |   every frame ACKed (0x06) / NAKed (0x15) BOTH ways
                            v
+==============================================================================+
|  Mirth SOURCE connector - "TCP Listener" 6661                                |
|  transmission mode = "Siemens Dimension" (bitdreamit-dimension v2.2.0)       |
|  serverMode=true - the plugin's DimensionStreamHandler owns this socket      |
|                                                                              |
|    UP   (analyzer -> Mirth)              DOWN (Mirth -> analyzer)            |
|    R  patient results                    polls (15 s idle / ~1 s after a     |
|       -> auto-ACK 0x06                      download) -> auto-ACK, then the  |
|       -> auto Result Acceptance          plugin pulls orders from            |
|          M-A confirm frame               DimensionOrderRegistry and writes   |
|    C  QC results                         D frames (orders) or N (no request) |
|       -> ORU^R01 (CALIBRATION)                                               |
|    I  barcode query                                                          |
|       -> QRY^A19 -> STEP 2 reads lis_cache -> serve cascade ->               |
|          registry (the D answer leaves on the NEXT poll);                    |
|    M  order confirm (M-A / M-R) -> ACK^D01 (MSA|AA flips served rows         |
|          to processing); M-R -> requeue + log                                |
|                                                                              |
|  messageOutputFormat = HL7_V2: everything above is converted by the plugin,  |
|  so the channel scripts only ever see plain HL7 v2.5.1 ER7 text.             |
+==============================================================================+
        | standard HL7 v2.5.1 messages (ORU^R01 / ACK^D01 / QRY^A19)
        v
+--------------------------------------+  +-------------------------------------+
| Destination "lis_cache DB Writer"    |  | Destination "TCP Sender (optional   |
| JavaScript Writer, queue ON          |  | mirror)" - transmission mode MLLP   |
| idempotent by run_id                 |  | 127.0.0.1:6663 placeholder          |
| -> lis_results + worklist status     |  | FILTER = OFF (shipped default)      |
| -> stays inside Mirth/lis_cache      |  | -> talks to a THIRD system only     |
+--------------------------------------+  +-------------------------------------+
```

### 6.2 The three roles, cleanly separated

1. **Source connector + "Siemens Dimension" mode = the analyzer link.** It is bidirectional BY
   ITSELF. There is nothing to configure on any destination for the analyzer to receive worklists.
2. **"lis_cache DB Writer" = the LIS cache.** Persists results, never speaks TCP.
3. **"TCP Sender (optional mirror)" = an outbound mirror to a third system.** Its MLLP mode
   frames the normalized HL7 for THAT target only (`0x0B ... 0x1C 0x0D` — classic MLLP). Shipped
   with its filter "Only when mirror configured (default OFF)": it runs only when STEP 3 sets
   `mirror.send=true`, which happens only when you configure `MIRROR_HOST`/`MIRROR_PORT` in
   STEP 1. Leave it OFF unless you actually want mirroring.

### 6.3 Why there is no "Dimension TCP Sender" destination

Because PN D00396 does not work that way. The host NEVER opens a second connection to the
analyzer. The download direction is piggy-backed on the analyzer's own polling:

```
Analyzer                          Mirth (Source socket, plugin)
   |  --- ENQ (0x05) ----------------->|   analyzer asks: anything for me?
   |  <--- ACK (0x06) -----------------|   plugin: yes, orders queued
   |  <--- D frame (orders) ----------|   plugin pulls DimensionOrderRegistry
   |  --- ACK (0x06) ----------------->|   (ackTimeout 200 ms, max 4 retries)
   |  <--- D frame -------------------|   ... one frame per order batch
   |  --- ACK (0x06) ----------------->|
   |  <--- M frame -------------------|   analyzer confirms receipt (M-A)
   |  --- ACK (0x06) ----------------->|   STEP 2 maps M-A -> ACK^D01 MSA|AA
   |                                   |   served rows -> 'processing'
   |   (idle 15 s -> ENQ again, plugin answers N = No Request when empty)
```

The order queue that feeds the D frames is `DimensionOrderRegistry` (plugin-side, globalMap,
key = `orderQueueKey`, default `default`). STEP 2 fills it when the analyzer sends an **I frame**
(barcode query → `QRY^A19`), or your test harness fills it directly. No second socket, no sender
connector, no second channel.

### 6.4 Why `responseVariable = None` (do not "fix" this to Auto-generate)

In Mirth you normally answer a TCP query with a custom HL7 response. On this channel that would
CORRUPT the wire: the plugin has already ACKed every frame at the DLC layer (0x06 inside the PN
D00396 session). If Mirth additionally injected an auto-generated HL7 ACK onto the socket, the
analyzer would see bytes that are not a legal frame. That is why the source connector's response
is set to **None** — Mirth sends nothing itself; the plugin owns every byte on that connection.

### 6.5 Common misconceptions (read before editing the channel)

| Misconception | Reality |
|---|---|
| "The destination TCP Sender is how orders reach the analyzer" | No. Orders leave through the Source socket: registry → poll → D frames. |
| "I must change the destination's MLLP mode to Siemens Dimension" | No. That destination is the third-system mirror. Leave it OFF. |
| "I need a second channel / TCP Sender to push worklists" | No. STEP 2 + DimensionOrderRegistry do it in THIS channel. |
| "responseVariable should be Auto-generate (After source transformer)" | No. Must stay `None` — the plugin ACKed at the DLC layer already. |
| "The mirror destination should point at the analyzer" | Never. Point it at a mock LIS / mirror port, or disable it. |

## 7. The order flow
### — and why the I query answers N first (the poll carries the order)

**Results (R frame):** instrument ENQ→ACK, sends R frame → plugin ACKs wire + auto M-A →
ORU^R01 → STEP 1 mode=RESULTS → STEP 3 maps (barcode = OBR-4.1; fan-out/remap/targets/units) →
payload rows → DB Writer queues (run_id idempotent, worklist rows completed per test) →
`lis_sync_push` ships to Laravel.

**Calibration (C frame):** same path; OBR-4.2=CALIBRATION → stored under `<test>^<lot>^CAL`.

**Query (I frame) — the two-phase answer.** This is the timing most people trip over on the
bench, so here it is precisely:

```
Analyzer                          Plugin (wire layer, instantly)        Mirth channel (async)
   |  --- I <barcode> -------------->|                                      |
   |  <--- ACK (0x06) ---------------|  frame accepted                      |
   |                                 |  registry lookup NOW:                |  QRY^A19
   |  <--- N (No Request) -----------|  MISS (push has not landed yet) -->  |  STEP 2: SELECT
   |                                 |                                      |  lis_worklists
   |                                 |                                      |  -> serve cascade
   |                                 |                                      |  -> download gate
   |                                 |  <--- Reg.pushOrder(key, ...) ------ |  -> registry push
   |  --- P | DIM | 0 | 1 | 0 ------>|  poll Request=1                      |
   |  <--- ACK ----------------------|                                      |
   |  <--- D (ADD order) ------------|  FIFO head served = YOUR order       |
   |  --- ACK ---------------------->|                                      |
   |  --- M | A | ... (M-A) -------->|  order accepted                      |  ACK^D01 -> rows
   |  <--- ACK ----------------------|                                      |  'processing'
```

Why the N first: the plugin answers the I frame **immediately at the wire level** from the
registry, while STEP 2's DB read + registry push happens **asynchronously inside Mirth** (a few
hundred milliseconds later). The real EXL behaves exactly the same way — it keeps polling
(15 s idle / 1 s after a download) and picks the order up on the next poll. Consequences:

- `query` in the demo runner (v1.1) and T7/T8 in the simulator (v1.2) automatically send
  follow-up Request=1 polls after an N, so the D frame is caught within seconds.
- If the polls keep answering N, the order never reached the registry — see §11 (N answers).
- The registry is FIFO: a poll serves the HEAD, which with several queued orders may not be
  the one you just queried.

**Delete (D transaction=D):** DELETE downloads outrank ADDs (p.1-10); pushed via `pushDelete`
by the feeder path.

**Polls (P):** plugin auto-answers D or N — the channel sees nothing unless a download happened.

## 8. The lis_cache database

### 8.1 Tables

| Table | Purpose | Key columns |
|---|---|---|
| `lis_worklists` | orders waiting for download | id/tenant_id/machine_id (uuid), device_model, barcode, suffix, patient_*, test_code, sample_type, priority, **status** (`pending` → `processing` → `completed`) |
| `lis_results` | results filed by the Writer | id, worklist_id, device_model, payload JSON, run_id |
| `lis_sync_state` | Laravel pull/push bookkeeping | device_model (PK), last_pull_at, last_push_at |

Status flow: STEP 2 reads rows with `status IN ('pending','processing')` for a barcode; on
M-A the served rows flip to `processing`; the Writer completes them per test when the ORU^R01
arrives.

### 8.2 The seed loader (`load_seed.py` v5.1)

- Asks for the MariaDB password (user `mirth`, host 127.0.0.1:3306), reads the 9 statements of
  the seed SQL, skips DDL when the schema already exists, DELETE-then-INSERT (idempotent:
  worklist ids LIKE '6d1a0000%' OR device_model='DimensionEXL…'), commits all-or-nothing.
- **UUID pre-flight:** aborts BEFORE touching the server if any id-shaped value is not a valid
  RFC UUID — the kit v2 → v3 fix (see §8.3).
- Seeded demo content: 21 worklist rows (barcodes `26121910`…`26121917` + variants `-F/-R/-1H/-2H`,
  tests ALTI/CRE2/GLU-F/GLU-R/GLU-1H/GLU-2H/BUN/LDLC), 1 sync-state row. Runs `selftest`,
  `query`, `results`, `simulator` next steps at the end.

### 8.3 The v3 UUID fix (MariaDB error 1292) — why it happened and the guard rails

Kit v2 shipped token-style demo identities into MariaDB **native `uuid` columns**:
machine_id `01a23811-0000-7000-8000-dimensionex01` (37 chars, non-hex tail) →
`ERROR 1292 Incorrect uuid value` at statement 8 → whole-seed rollback (39 invalid values
total: 21 machine_id + 18 test_id). The fleet pattern ships REAL RFC UUIDs (the MaglumiX8 seed
does), and v3 restores that:

| What | v2 (broken) | v3 (valid RFC UUID) |
|---|---|---|
| machine_id | `...-dimensionex01` | `01a23811-0000-7000-8000-d1a00000e001` |
| api_key | `...-dimensionex02` | `01a23810-0000-7000-8000-d1a00000e002` |
| ALTI ids | `...-dimalt000101` | `...-d1a00a000101` |
| CRE2 ids | `...-dimcre000101` | `...-d1a00c000101` |
| GLU ids | `...-dimglu000101` | `...-d1a00b000101` |

Mnemonic: `d1a` ~ "dim", `e001/e002` ~ EXL-01/02, `a`=ALT, `c`=CRE, `b`=blood glucose (g/u are
not hex digits). Guard rails: loader pre-flight (fail fast), validator check [5] (16 checks),
builder banned-token assertions, column-mapped verification (MariaDB 210/210, PostgreSQL 212/212,
negative test reproduces the 39). Note for OLD schemas: if you ever created `machine_id` as
`char(36)`/`uuid` and need a longer value, ALTER the column to `varchar(64)` — but with v3
identities the native `uuid` type fits fine.

## 9. Demo tooling

### 9.1 `dimension_exl_demo_runner.py` (v1.1)

```
python dimension_exl_demo_runner.py selftest                 # offline: checksum engine + plugin goldens
python dimension_exl_demo_runner.py query  --barcode 26121910 --expect-order
python dimension_exl_demo_runner.py query  --barcode 26121999 --expect-empty
python dimension_exl_demo_runner.py results --barcode 26121910 --tests GluP=101:mg/dL
python dimension_exl_demo_runner.py results --barcode 26121916 --tests GLU=94.6:mg/dL,ALTI=72:U/L
python dimension_exl_demo_runner.py qc --test GLU --lot 65318
python dimension_exl_demo_runner.py poll
```

- `query` replays the REAL analyzer dialogue: I → ACK → (D | N). On N it automatically polls
  (P Request=1, `--poll-retries` 3 × `--poll-gap` 2 s) to catch the async lis_cache push (§7).
- `results` / `qc` expect ACK + Result Acceptance **M-A**; verify the ORU^R01 in the Mirth
  message browser.
- `--tests` accepts `CODE`, `CODE=value`, `CODE=value|unit`, `CODE=value|unit|flag`.
- Exit codes: 0 OK, 2 order/flow expectation not met. The instrument ACKs every host frame
  (D/M-A/N) — the symmetric DLC.

### 9.2 `dimension_exl_simulator.py` (v1.2) — the 12-scenario suite

```
python dimension_exl_simulator.py --mock                    # self-test vs the in-process mock, no Mirth
python dimension_exl_simulator.py                           # full suite vs 127.0.0.1:6661 (REAL Mirth)
python dimension_exl_simulator.py --scenario all            # same (v1.2: --scenario alias + "all")
python dimension_exl_simulator.py --scenarios T0,T3,T7      # subset
python dimension_exl_simulator.py --print-deploy-script     # print test_orders.js for the Deploy tab
python dimension_exl_simulator.py --require-orders          # T7-T10 FAIL when the registry is empty
python dimension_exl_simulator.py --mirth-rest https://127.0.0.1:8443/api --mirth-user admin \
       --mirth-pass admin --mirth-channel <channelId>       # also verify messages inside Mirth
```

| ID | Scenario |
|---|---|
| T0 | Line check: live poll → ACK + N/D |
| T1 | Bad checksum → NAK → retransmit recovers |
| T2 | ENQ → ACK (auto-ENQ) |
| T3 | LIVE result 6D → ACK + M-A → ORU^R01 |
| T4 | LIVE calibration 2D → ACK + M-A → QC ORU |
| T5 | Send Only: result without poll (sample 52) |
| T6 | STAT result, error code row → NTE in HL7 |
| T7 | Query LIVE barcode 26091827 → D or N (+ v1.2 rescue poll) |
| T8 | Query demo barcode 012345 → D or N (+ v1.2 rescue poll) |
| T9 | Worklist download: poll → D(add) → M-A |
| T10 | DELETE download: poll → D(Transaction=D) → M-A |
| T11 | Load: 20 results back-to-back + ACK latency stats |

Reading the result matrix: **WARN on T7–T10 = order registry empty on the channel side (not a
protocol failure)** — seed via `test_orders.js` (Deploy tab), `-Ddimension.demoOrders=true`, or
`load_seed.py` + a query. Exit code 0 = all mandatory scenarios PASSED. `live_test_report.txt`
holds the full wire log. The registry lives in the Mirth JVM and KEEPS its queue between runs —
re-paste the deploy script to re-seed.

### 9.3 The three ways to feed the registry

| Method | What | When |
|---|---|---|
| `load_seed.py` + an I query | STEP 2 reads `lis_cache.lis_worklists` and pushes | production-shaped; proves the DB path |
| `test_orders.js` (simulator `--print-deploy-script`) pasted into the channel **Deploy** script | pushes fixed demo orders at every deploy | quick bench, T7–T10 without SQL |
| `-Ddimension.demoOrders=true` JVM flag | plugin seeds the two demo barcodes 012345 / 043092011 | fastest smoke test |

## 10. Testing

1. **Offline, no Mirth:** `node scripts/test_channel_logic.js` (97 assertions — serve cascade,
   registry push/confirm/reject, suffix fan-out/remap, QC composite, targets, honesty, gate,
   deploy isolation, mirror OFF) and `python3 dimension_exl_simulator.py --mock` (wire self-test),
   `python3 dimension_exl_demo_runner.py selftest` (checksum + conversion goldens).
2. **Static:** `python3 scripts/validate_channel_xml.py` (pre-import; the "XML is null" guard)
   + `python3 scripts/validate_seed_dimension.py` (16 checks incl. UUID-safety).
3. **Live bench:** `python3 dimension_exl_simulator.py` — T0–T11 vs the REAL channel (§9.2).

Operation notes: message storage DEVELOPMENT (bench) — switch to RAW/complete per retention
policy in production; the registry survives undeploy (restart Mirth or re-seed to clear);
wire debugging with `-Ddimension.wireDebug=true` → logger `dimension.wire` logs every frame hex;
idempotency by run_id (`DimensionEXL-<MSH-10>`), row completion per test; Laravel binding rows
carry scalar test_id + component_id (targets pattern — no Laravel-side lookup).

## 11. Troubleshooting index

| Symptom | Cause | Fix |
|---|---|---|
| loader: `Access denied ... 'mirth'@'localhost' (using password: NO)` | MariaDB service down, wrong user/password | check the service; enter the password at the prompt (empty = try empty) |
| loader: `Incorrect uuid value: ... (1292)` | token-style ids in native uuid columns — only in kit ≤ v2 | use kit v3 (valid UUIDs + v5.1 pre-flight); §8.3 |
| loader: rolled back, nothing committed | all-or-nothing by design | fix the reported statement, re-run (idempotent) |
| simulator: `0 scenarios: 0 PASS+WARN...` | old build knew only `--scenarios`; `--scenario all` prefix-matched into an empty filter | simulator v1.2: `--scenario all` works; unknown ids print a NOTE |
| query: `N` right after the I frame | NORMAL with the lis_cache path — the push is asynchronous (§7) | the runner polls automatically; or send P Request=1 yourself |
| query: still N after the rescue polls | registry never got the order | (1) seed committed (status='pending', device_model='DimensionEXL'); (2) channel CFG DB user/URL reads lis_cache — check `[DimensionEXL]` lines in the Mirth log; (3) test codes mapped in MACHINE_CONFIG (gate skips unknown/computed-only); (4) `serve_orders=true`, `REGISTRY_KEY`=orderQueueKey |
| Mirth import: "channel element or XML is null" | truncated/hand-edited XML | run `scripts/validate_channel_xml.py` on the file |
| BindException on deploy | 6661 already bound (old channel) | stop the old channel; `scripts/check_port_6661.sh/.bat` |
| M-R reason 5 on M-A | unmapped test name in the LIS order | fix the LIS order (uppercase instrument mnemonics) |
| Results not stored | writer filter (mode RESULTS/QC_RESULTS?) + DB credentials | STEP 3/writer config; check `[DimensionEXL]` log lines |
| QC rows missing | OBR-4.2 CALIBRATION + LOT in OBX | C-frame path (§5.3) |
| Wire garbage / NAK loops | checksum/cable | `dimension.wire` log; §5.1 checksum rules |
| "Element type R" parse error | HL7_V2 pairing broken (RAW output or inbound) | restore plugin ≥2.2.0 + HL7_V2 + inbound HL7V2 |
| T11 flaky ACK latencies (old build) | client did not ACK host frames | simulator v1.2 auto-ACKs (Line.wait_frame) |

## 12. Ports and fleet coexistence

| Port | Owner |
|---|---|
| 6661 | **this channel** (Dimension canonical) |
| 6663 | this kit's mirror placeholder (OFF until CFG.MIRROR_* set) |
| 6669 | historical claude-channel live-test port |
| 3607 | MaglumiX8-wl-tcp-menual-v5 (MLLP) |
| 3610 | Pentra 400 (ASTM) |
| 6662 | the rejected MaglumiX8-in-Dimension-mode clone (never deploy) |

Same `lis_cache` schema; `device_model` separates machines ('DimensionEXL' / 'ErbaXL' /
'MaglumiX8'); row-id markers (6d1a0000 / 5eed0000 / 6eed0000) keep DELETEs scoped.

**RS232 → TCP:** the analyzer's serial port (RS232, PN D00396 framing unchanged) plugs into a
USR converter; the converter's TCP side points at `MIRTH_HOST:6661`. Byte-for-byte identical
dialogue — the plugin cannot tell the cable from a direct TCP link.

## 13. Glossary

- **DLC** — Data Link Control layer of PN D00396: framing, checksum, ACK/NAK, retransmissions.
- **M-A / M-R** — the instrument's order-level Message Acceptance / Message Rejection (M frame).
- **Registry** — `DimensionOrderRegistry`: the JVM-wide order queue the plugin serves on polls.
- **Serve cascade** — the STEP 2 rule choosing which rows a barcode serves (exact / base+variants
  / base+suffix / stripped suffix).
- **Download gate** — STEP 2 filter that never pushes codes the instrument does not have.
- **Targets pattern** — one payload row per {test_id, component_id} pair (Laravel binds directly).
- **Honesty policy** — unmapped codes pass through with null ids and are NAMED in logs (zero
  data loss, no silent drops).

## 14. Version history

| Version | Date | Change |
|---|---|---|
| kit v1 | 2026-09 | first Dimension channel (id …d001), port 6669 lineage |
| plugin 2.0.x | 2026-09 | doc-exact outbound frames, serial verification |
| plugin 2.1.0 | 2026-09 | full-request DELETE, M-A/M-R bookkeeping, DB feeder |
| plugin 2.2.0 | 2026-09 | HL7 output mode (ASTM pattern) — frames → HL7 v2.5.1 |
| kit v2 | 2026-12-04 | Maglumi-pattern rebuild, lis_cache seed, demo tooling, T0–T11 |
| **kit v3** | 2026-12-05 | **UUID fix**: valid RFC identities everywhere, loader v5.1 pre-flight, validator [5], builder assertions; BIDIRECTIONAL doc |
| runner v1.1 | 2026-12-05 | query polls after an N (async lis_cache push caught) |
| simulator v1.2 | 2026-12-05 | `--scenario all` alias, `all`/`*` = full suite, unknown-id NOTE, T7/T8 rescue poll |

