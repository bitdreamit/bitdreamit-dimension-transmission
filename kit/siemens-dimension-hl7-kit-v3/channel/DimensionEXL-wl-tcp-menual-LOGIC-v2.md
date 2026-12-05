# DimensionEXL-wl-tcp-menual-v2 — LOGIC v2 (rev 1, MAGLUMI PATTERN rebuild)

**Channel:** `DimensionEXL-wl-tcp-menual-v2` (id `d1a00002-0000-4000-8000-00000000d002`, rev 1)
**Wire:** Siemens PN D00396 Rev. 2 over TCP 6661 via the **bitdreamit-dimension v2.2.0** transmission mode
**Body pattern:** `MaglumiX8-wl-tcp-menual-v5` skeleton — the fleet "machine-config generation"
pattern (ErbaXL v15 / Pentra 400 v6 / MaglumiX8 v5 parity) with ONLY the wire dialect swapped.
**Companion bundle:** `siemens-dimension-hl7-kit-v2`
**Pattern map:** see `docs/MAGLUMI-PATTERN-TO-DIMENSION-MAP.md` for the element-by-element
Maglumi→Dimension table this doc references.

---

## 0. What "Maglumi pattern, Dimension dialect" means (read this first)

The fleet channels share ONE body and differ ONLY in the wire dialect:

| Layer | Who owns it | This channel |
|---|---|---|
| Wire framing, ACK/NAK, checksum, retries, polls, ENQ | **The plugin** (`DimensionStreamHandler`) | PN D00396: `<STX>TYPE<FS>data<FS>CHK<ETX>` |
| Frame → HL7 conversion | **The plugin** (`DimensionHL7Translator`) | R→`ORU^R01`, C→`ORU^R01` (CALIBRATION), I→`QRY^A19`, M→`ACK^D01` |
| HL7 parse, mode detect, CFG, MACHINE_CONFIG | **STEP 1** (channel) | identical engine to MaglumiX8 v5 |
| Serve cascade + download | **STEP 2** (channel) | Maglumi v5 cascade, answer = `DimensionOrderRegistry.pushOrder()` instead of a custom HL7 response |
| Mapping engine → Laravel payload | **STEP 3** (channel) | identical engine to MaglumiX8 v5 (targets, fan-out, remap, honesty) |
| lis_cache queueing | **DB Writer destination** | identical engine, `run_id = 'DimensionEXL-<MSH-10>'` |
| Optional mirror | **TCP Sender destination** | identical, filter OFF by default |

The channel scripts see **standard HL7 v2.5.1 ER7 text** — exactly what the MaglumiX8 channel
sees after MLLP strips its frame. That is why the Maglumi body works for the Dimension with only
dialect-level edits.

## 1. Protocol and roles

- **PN D00396 Rev. 2 (2011/08)** — Siemens Dimension EXL host interface. Frame:
  `<STX> TYPE <FS> data <FS> CHK <ETX>`; STX `0x02`, ETX `0x03`, FS `0x1C` (28), CHK = 2 upper-case
  hex digits of the sum of every byte **between `<STX>` and `<CHK>`** (TYPE + data + all FS
  separators; STX, CHK, ETX excluded), carries beyond bit 8 lost (mod 256) — manual p.1-5.
- **Control bytes:** ENQ `0x05` (session start), ACK `0x06`, NAK `0x15` (max 4 retransmissions,
  **symmetric** — both sides ACK every frame they receive). Plugin timing: `ackTimeoutMs=200`,
  `frameTimeoutMs=5000`.
- **Roles:** LIS = **server** (this channel listens on TCP 6661, `serverMode=true`), instrument =
  **client** (connects, sends ENQ, polls). Direct TCP or RS232 through a USR serial-to-TCP converter
  (`docs/RS232-TO-TCP-GUIDE.md`).
- **Poll cycles:** idle polling every **15 s**; after a download the instrument shortens the cycle
  to **1 s** (manual p.1-24) — this is why STEP 2 pre-pushes into the registry instead of answering
  SQL inline: the answer goes out on the next poll, within seconds, without touching the 1000 ms
  ACK budget.
- **Frame types** (TYPE byte): `P` poll, `N` no request, `D` download (add/delete, DELETE has
  priority), `M` order-level acceptance (M-A accepted / M-R rejected), `R` result, `C` calibration,
  `I` barcode inquiry (host query). The plugin auto-answers P/N/ENQ and auto-ACKs M-A; only
  `R`, `C`, `I`, `M` reach the channel as HL7.

### Message classes this channel handles (after plugin conversion)

| Class | From | Meaning | Handled by |
|---|---|---|---|
| `ORU^R01` | R frame | patient result | STEP 3 → DB Writer |
| `ORU^R01` (OBR-4.2 = CALIBRATION) | C frame | calibration/QC run | STEP 3 → DB Writer (QC composite) |
| `QRY^A19` | I frame | barcode query (barcode in PID-3.1 / QRD-8) | STEP 2 → registry push |
| `ACK^D01` MSA\|AA | M frame (M-A) | download accepted | STEP 2 confirm: rows → `processing` |
| `ACK^D01` MSA\|AE | M frame (M-R) | download rejected | STEP 2 reject: requeue + loud reason log |
| `ACK^P01` / plugin self-acks | P frames | poll acks | logged, **NOISE**, write nothing |

**No HL7 custom response anywhere** (`responseVariable=None`): the plugin already ACKed and
accepted everything at the DLC layer. The Maglumi channel answers TSREQ with an OML^O33 through
the source-connector custom response; the Dimension replaces that whole path with the registry.

## 2. Channel structure (Mirth 4.5.2)

```
sourceConnector  TCP Listener 0.0.0.0:6661   (serverMode, responseVariable=None)
  transmissionModeProperties = DimensionTransmissionModeProperties   <- THE dialect swap
  inboundDataType = HL7V2   outboundDataType = HL7V2                 (HL7_V2 pairing rule)
  transformer: STEP 1 -> STEP 2 -> STEP 3 (JavaScriptStep chain)
  filter: none
destination 1  'TCP Sender (optional mirror)'  MLLP 127.0.0.1:6663 placeholder
  filter 'Only when mirror configured (default OFF)'  -> runs only for results when
         CFG.MIRROR_HOST / CFG.MIRROR_PORT are set (default OFF)
destination 2  'lis_cache DB Writer'  JavaScript Writer, queue ON
  filter 'Only for result messages'  -> RESULTS / QC_RESULTS only
```

### 2.1 The dialect swap (the ONLY structural difference from the Maglumi body)

| Element | MaglumiX8-wl-tcp-menual-v5 | DimensionEXL-wl-tcp-menual-v2 |
|---|---|---|
| transmissionModeProperties | `MLLPModeProperties` (0x0B … 0x1C 0x0D) | `DimensionTransmissionModeProperties` (25 props, below) |
| listener port | 3607 | **6661** |
| responseVariable | Auto-generate (After source transformer) | **None** |
| STEP 2 answer path | builds OML^O33 → custom response map | `DimensionOrderRegistry.pushOrder()` → plugin serves D on next poll |
| result message type | OUL^R22 | ORU^R01 (plugin conversion) |
| barcode location | QPD-3.1 (query) / SPM-2 (result) | PID-3.1 + QRD-8 (query) / **OBR-4.1** (result) |
| mirror placeholder | 127.0.0.1:3610 | 127.0.0.1:6663 (OFF by default) |

Everything else — STEP 1 engine, serve cascade, download gate, targets pattern, generic suffix
engine, mapping functions, writer, mirror — is the fleet pattern verbatim.

### 2.2 DimensionTransmissionModeProperties (the 25 shipped values)

```
pluginPointName          = Siemens Dimension       class = ...dimension.shared.DimensionTransmissionModeProperties
startOfMessageBytes      = 02    endOfMessageBytes = 03      (STX / ETX)
startOfFrameByte         = 2     endOfFrameByte   = 3
fieldSeparatorByte       = 28    (0x1C FS)
enquiryByte              = 5     (ENQ)
useChecksum              = true  checksumByteLength = 2     (Add-Mod-256, 2 upper-case hex)
positiveAckByte          = 6     negativeAckByte  = 21       (ACK 0x06 / NAK 0x15)
maxRetransmissions       = 4     ackTimeoutMs     = 200      frameTimeoutMs = 5000
autoResultAcceptance     = true  resultAcceptanceStatus = A  (auto M-A)
autoPollResponse         = true  (D from registry / N)
autoEnqAck               = true  (ENQ -> ACK)
orderLookupEnabled       = true  orderQueueKey    = default  (STEP 2 CFG.REGISTRY_KEY MUST match)
includeChecksumInPayload = true
messageOutputFormat      = HL7_V2   <-- pairing rule: plugin >= 2.2.0 + HL7_V2 + inbound HL7V2
serverMode               = true     wireDebugEnabled = false
```

Never change `messageOutputFormat` to `RAW` while inbound stays HL7V2, and never leave the
plugin out of `$MIRTH_HOME/extensions/` — both break the pairing contract and Mirth will throw
on import or runtime (`docs/DATATYPE-GUIDE-HL7V2.md`, `plugin/PLUGIN-INSTALL.md`).

## 3. Datatype mapping — "machine-config generation" (log the dialect, keep the engine)

### 3.1 Order direction: lis_worklists row → registry order (PN D00396 Table 1-12)

STEP 2 serves pending `lis_worklists` rows for the queried barcode and pushes ONE registry order
per sample:

- `barcode` (≤ 12 chars, Sample # field limit) → registry sampleId; patient id / name → patient
  field (≤ 27 chars).
- `sample_type` → Dimension digit via `CFG.SAMPLE_TYPE_CODE_MAP`: serum `1`, plasma `2`, urine `3`,
  CSF `4`, whole blood `W` (default `1`).
- `priority` → `CFG.PRIORITY_CODE_MAP`: routine/low `0`, urgent/high/stat `1` (0 routine, 1 STAT,
  2 ASAP, 3 QC, 4 XQC).
- tests → **instrument spellings**: the component `code` field, upper-cased, gate-filtered. The
  instrument rejects unknown applications with M-R reason 5 ("Error in test request"), so the
  **download gate** (§3.6) drops unknown/computed-only codes with a named warning.

### 3.2 Result direction: ORU^R01 → lis_results payload (R frame)

The plugin's R→ORU^R01 puts the Sample # in **OBR-4.1** — NOT PID-3 (PID-3 carries the patient
text, e.g. `Doe,John`, or is empty). STEP 3 groups by OBR: every OBX/NTE after an OBR attaches to
it; a group with no usable specimen id is quarantined under `NOBC-<ts>` (audit C2b parity).

Per OBX the mapping engine resolves the MACHINE_CONFIG component by the reported code, then:

- **unit**: config unit WINS over OBX-6 (the mmol/L variants convert a mg/dL report);
- **functions**: run in order (`unit_convert` factor/from/to → `round` decimal → `computed`
  formula → `map` from named map — identical engine to ErbaXL / MaglumiX8);
- **targets**: ONE payload row PER TARGET with BOTH ids — scalar `test_id` + `component_id` per
  row, so Laravel binds with no lookup (v4 pattern);
- computed-only codes (`channel: null`) are never downloaded (gate) but are derived per formula
  when reported (Friedewald / bilirubin rules, v11 M2 guards); null-`test_id` targets are skipped
  loudly (`CFG.OMIT_ROWS_WITHOUT_TEST_ID`);
- unmapped codes pass through with null ids — **zero data loss** — and are NAMED in the v5
  honesty log;
- error rows: the plugin turns analyzer faults into NTE trace rows (`NTE|||Error 3: Assay Out Of
  Range/Diluted`); STEP 3 captures them into the payload `comments` array;
- the Dimension `specimen` block: sample type / priority / analysis time from the NTE trace rows
  (`NTE|||SAMPLE_TYPE|Serum`, `NTE|||PRIORITY|Routine`) and OBR-22.

### 3.3 QC results (C frame, OBR-4.2 = CALIBRATION)

Stored under the QC composite barcode `<test>^<lot>^CAL` built from the OBR-4.1 test code and the
OBX LOT value (e.g. `GLU^GA6057^CAL`), flagged QC in the payload; the LOT passthrough row is kept.

### 3.4 The v4 TARGETS pattern

Every MACHINE_CONFIG component carries `targets: [{ test_id, component_id }, ...]`. One payload
row per target with BOTH ids. Components with NO targets (`targets: []`, the paste-pending BUN
class) leave their code unconsumed → passthrough rows with null ids until the Laravel pairs are
pasted (zero data loss, loud TODO log).

### 3.5 The GENERIC SUFFIX round (MaglumiX8 v5 parity — data-driven, no hardcode)

`SUFFIX_MAP`, `FAMILY_VARIANTS` and the variant rules are learned from the components at STEP 1
deploy:

- a tube barcode ENDING in a taught suffix (`2612190016-1H`) targets exactly that variant
  (`-1H`); sibling variants never;
- a NO-SUFFIX tube (`2612190016`) targets the WHOLE family — order side: bare rows PLUS every
  taught variant-barcode row (rule `base+variants`); result side: a bare family code fans out to
  EVERY variant row, each carrying its OWN code, unit conversion and targets;
- a bare code on a SUFFIXED tube is remapped to the variant the tube names (mislabel protection);
- an UNMAPPED suffix (`-X`) is stripped — the tube behaves like the bare base;
- families without variants are unaffected; adding a component `{ code:'X', suffix:'X-y' }`
  teaches the whole pattern with no code edit;
- family lookups uppercase BEFORE `bareCodeOf` (mixed-case lesson kept).

### 3.6 Download gate

Unknown / computed-only worklist codes are skipped with a named warning (Pentra parity) — the
instrument never receives an application it does not have. The gate does not touch row status;
unserved rows stay `pending`.

## 4. Writer (lis_cache DB Writer destination)

- Queue ON; MariaDB default / PostgreSQL variant (`CFG.DB_FLAVOR` in STEP 1).
- `run_id = 'DimensionEXL-<MSH-10>[-gN]'` — MSH-10 is the analyzer's own message control id, so a
  wire replay INSERTs nothing twice (idempotent, per-group `-gN` suffix).
- Per-test lock: the payload-embedded barcode candidates (including the taught variant barcodes)
  complete the matched worklist rows per test — a bare tube's fan-out completes the family rows.
- Only RESULTS / QC_RESULTS queue rows; QUERY / DOWNLOAD_ACK / PLUGIN_SELF_ACK / NOISE write
  nothing.
- Never calls Laravel directly — `lis_sync_push` picks the queued rows up.

## 5. Constraints and deferred features

- Rack/position-only inquiries cannot be served — the Dimension I frame carries a single barcode;
  lis_cache has no rack columns (documented constraint, same class as the Maglumi rule 4.3).
- PV1 / DG1 equivalents do not exist in the Dimension download (Table 1-12 carries patient +
  sample fields only) — the switches are kept for cross-kit parity and logged as no-ops.
- `manual_barcode_expand` is a parity switch, no-op in the Dimension flow (the I frame always
  carries the full barcode).
- T11 (20-result back-to-back load) shows each result's ACK arriving one full poll cycle late —
  protocol-correct (traffic OK) but latency-visible; see `FIX-NOTES-dimension-v2.md` §3.

## 6. Coexistence with the ErbaXL / MaglumiX8 channels (same DB)

Same `lis_cache` schema, different `device_model` (`'DimensionEXL'`) and different demo barcodes.
The seed deletes only `6d1a0000`-marker rows with `device_model='DimensionEXL'` — ErbaXL
(`5eed0000`) and MaglumiX8 (`6eed0000`) rows are never touched. Port plan: 6661 Dimension /
3607 MaglumiX8 / 3610 Pentra / 6663 this kit's mirror placeholder / 6669 the historical
claude-channel test port.

## 7. Deploy checklist

1. Plugin installed (`plugin/PLUGIN-INSTALL.md`): shared + server + client jars in
   `$MIRTH_HOME/extensions/bitdreamit-dimension-transmission/`, then **restart Mirth**.
2. Seed loaded (`load_seed.py`, `dimension-exl-lis-cache-seed-v2-mariadb.sql`).
3. `python3 scripts/check_port_6661.sh` — nothing else may bind 6661. If the OLD
   `Dimention HL7 TCP` channel (rev 24, port 6669-era) or any other channel still binds 6661,
   stop it first (`docs/TROUBLESHOOT-port-6661-BindException.md`).
4. Import `channel/DimensionEXL-wl-tcp-menual-v2.xml` (validate first:
   `python3 scripts/validate_channel_xml.py channel/DimensionEXL-wl-tcp-menual-v2.xml`).
5. Deploy, read the deploy log line — it carries ALL build-time literals (machine_id, component
   count, registry key, mirror state).
6. JVM flags for bench testing: `-Ddimension.wireDebug=true` (wire log `dimension.wire`),
   `-Ddimension.demoOrders=true` (registry demo seeds), `-Ddimension.pollDownload=false`
   (disable plugin-side poll downloads if a feeder channel owns downloads).
7. Bench test: `python3 dimension_live_test.py` (T0–T11; `--mock` runs without Mirth).
