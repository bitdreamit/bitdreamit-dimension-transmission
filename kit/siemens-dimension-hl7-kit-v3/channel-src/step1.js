// ==========================================================================
// DimensionEXL-hl7 - STEP 1: CFG + MACHINE_CONFIG + HL7 parse + mode detect
// (v2.0 - machine-config generation on the bitdreamit-dimension extension:
//  ErbaXL v15 / Pentra 400 v6 / MaglumiX8 v5 parity - the tube-suffix
//  pattern is learned from MACHINE_CONFIG and works for ALL test families,
//  now on the Dimension wire (PN D00396) too)
// ==========================================================================
// Companion bundle: siemens-dimension-hl7-kit-v3 (runner, simulator, mock
// channel, seed SQL, loaders, LOGIC/scenarios/FIX-NOTES docs). Same
// lis_cache DB as the ErbaXL / MaglumiX8 channels - different device_model
// ('DimensionEXL') and different demo barcodes, so all analyzers coexist
// in one schema.
//
// TRANSPORT (Siemens PN D00396 Rev. 2 + the bitdreamit-dimension v2.2.0
// transmission mode plugin): the analyzer speaks Dimension frames
// (<STX>TYPE<FS>data<FS>CHK<ETX>) over TCP 6661 (direct TCP, or RS232
// through a USR RS232->TCP converter). The PLUGIN owns the wire:
//   - DLC layer: STX/ETX framing, Add-Mod-256 checksum, ACK/NAK,
//     max 4 retransmissions, ackTimeoutMs 1000 ms - SYMMETRIC (both
//     sides ACK every frame they receive)
//   - auto responses: poll -> D (order) / N (No Request), ENQ -> ACK,
//     results -> Result Acceptance M-A
//   - CONVERSION: R -> ORU^R01, C -> ORU^R01 (CALIBRATION), I -> QRY^A19,
//     M -> ACK^D01, P -> ACK^P01 - the scripts here see standard HL7 v2.5.1
//     ER7 text, exactly like the MaglumiX8 channel sees MLLP ER7.
//
// Message classes this channel handles (converted by the plugin):
//   ORU^R01  instrument -> LIS  patient result (R frame)   -> STEP 3 maps it,
//                               the 'lis_cache DB Writer' queues it
//   ORU^R01  instrument -> LIS  calibration (C frame, OBR-4.2 CALIBRATION)
//                               -> STEP 3 stores it under the QC composite
//   QRY^A19  instrument -> LIS  barcode query (I frame)   -> STEP 2 feeds
//                               DimensionOrderRegistry so the plugin's NEXT
//                               poll downloads the order (zero-retry:
//                               post-download poll cycle is 1 s, p.1-24)
//   ACK^D01  instrument -> LIS  download acceptance M-A / rejection M-R
//                               -> STEP 2 confirms/requeues the registry
//                               order and updates the worklist rows
//   ACK^P01 / ACK^N01        plugin self-acks for polls - logged, NOISE
//
// CFG is the ONLY channel-level block you normally edit. MACHINE_CONFIG is
// the Dimension chemistry mapping (mirror of machine_test_mappings in
// Laravel) used by STEP 3 to turn OBX codes into the Laravel payload - the
// SAME payload shape the ErbaXL / MaglumiX8 channels emit, so lis_sync_push
// / Laravel need no change.
// ==========================================================================

var CFG = {
    // Identity - MUST match machines.device_model in Laravel AND the
    // device_model column lis_sync_pull writes into lis_cache.lis_worklists.
    DEVICE_MODEL: 'DimensionEXL',
    HOST_ID: 'LIS',                    // MSH-3 sending app in OUR messages
    PEER_APP: 'Dimension',             // MSH-3 of plugin-built messages (kept for filters)

    // ---- local cache database (MariaDB 11.8 DEFAULT, PostgreSQL optional)
    // ONE pattern block stays active; the flavor decides driver + URL + the
    // result-INSERT SQL (the writer branches on DB_FLAVOR).
    //
    // -- Pattern A: MariaDB 11.8 (DEFAULT) --------------------------------
    DB_FLAVOR: 'MARIADB',
    DB_DRIVER: 'com.mysql.cj.jdbc.Driver',
    DB_URL: 'jdbc:mysql://127.0.0.1:3306/lis_cache?useSSL=false&allowPublicKeyRetrieval=true&characterEncoding=UTF-8',
    DB_USER: 'mirth',
    DB_PASS: 'CHANGE_ME',
    //
    // -- Pattern B: PostgreSQL --------------------------------------------
    // Comment the 5 Pattern-A lines above, uncomment these 5:
    // DB_FLAVOR: 'POSTGRESQL',
    // DB_DRIVER: 'org.postgresql.Driver',
    // DB_URL: 'jdbc:postgresql://127.0.0.1:5432/mirthdb',
    // DB_USER: 'mirth',
    // DB_PASS: '',

    MATCH_DEVICE_MODEL: true,          // false = match barcode only

    MIN_BARCODE_LENGTH: 2,             // ignore junk ids like '0'

    // ---- bidirectional download (DimensionOrderRegistry) ----------------
    // MUST equal the channel transmission-mode property 'orderQueueKey'
    // (default 'default'). STEP 2 pushes served orders into the registry;
    // the plugin answers the analyzer's next poll with the D frame.
    // Registry orders carry the INSTRUMENT test spelling (component.code,
    // uppercase) - the instrument rejects unknown applications with
    // M-R reason 5 ("Error in test request", manual p.1-13).
    REGISTRY_KEY: 'default',
    // Dimension Sample # field limit (PN D00396 Table 1-12): keep barcodes
    // within 12 chars; the patient field takes up to 27 chars.
    MAX_SAMPLE_ID_LENGTH: 12,
    MAX_PATIENT_LENGTH: 27,

    // lis_worklists.sample_type (lowercase) -> Dimension sample-type digit
    // (PN D00396 Table 1-12: 1 serum, 2 plasma, 3 urine, 4 CSF, W WB).
    SAMPLE_TYPE_CODE_MAP: { serum: '1', plasma: '2', urine: '3', csf: '4',
                            'whole blood': 'W', wb: 'W' },
    DEFAULT_SAMPLE_TYPE_CODE: '1',

    // lis_worklists.priority -> Dimension priority digit
    // (Table 1-12: 0 routine, 1 STAT, 2 ASAP, 3 QC, 4 XQC).
    PRIORITY_CODE_MAP: { routine: '0', low: '0', urgent: '1', high: '1',
                         stat: '1' },
    DEFAULT_PRIORITY_CODE: '0',

    // ---- v4 targets pattern --------------------------------------------
    // A target whose test_id is still null (config TODO - the user's own
    // 'not in export: paste its test_id' row) is SKIPPED with a loud log
    // when this is true; set false to emit such rows with test_id null
    // anyway. Passthrough rows (analyzer codes no component maps) are
    // ALWAYS emitted with test_id / component_id null - zero data loss,
    // Laravel parks them (parkUnmatched) exactly like the ErbaXL channel.
    OMIT_ROWS_WITHOUT_TEST_ID: true,

    // ---- optional mirror (TCP Sender destination, default OFF) ---------
    // When MIRROR_HOST is non-empty AND MIRROR_PORT > 0, every ORU^R01
    // result message is ALSO forwarded (ER7 re-serialized by the HL7 v2.x
    // outbound encoder) through the 'TCP Sender (optional mirror)'
    // destination. Keep it empty for the plain lis_cache deployment.
    // NEVER point it at this channel's own listener (TCP 6661).
    MIRROR_HOST: '',
    MIRROR_PORT: 0,

    // The lis_cache demo rows have NO department / diagnosis columns.
    // Dimension worklist downloads carry patient + sample fields only
    // (Table 1-12), so PV1 / DG1 equivalents do not exist - the switches
    // are kept for cross-kit parity and are logged as no-ops.
    SERVE_INCLUDE_PV1: false,
    SERVE_INCLUDE_DG1: false,
    DEFAULT_PATIENT_CLASS: 'Outpatient',
    DEFAULT_DEPARTMENT: '',
    DEFAULT_DOCTOR: ''
};

// ------------------------------------------------------------------
// MACHINE_CONFIG - v4 TARGETS pattern (demo config - paste YOUR pairs)
// ------------------------------------------------------------------
// ONE entry per analyzer code; the Laravel rows resolve through TARGETS:
//   code     : the DIMENSION INSTRUMENT test name (PN D00396 application
//              mnemonic, e.g. ALTI / CRE2 / GLU / BUN). It is BOTH the
//              OBX-3.1 code the plugin reports AND the test name pushed
//              into the download registry - one spelling everywhere.
//   suffix   : GENERIC SUFFIX round (ErbaXL v15 / Pentra 400 v6 /
//              MaglumiX8 v5 parity) - the tube-suffix pattern works for
//              ALL test families on the Dimension wire too. A tube
//              barcode that ENDS in a taught suffix (2612190016-1H)
//              targets exactly that variant; a NO-SUFFIX tube
//              (2612190016) targets the WHOLE family (order side: the
//              bare rows PLUS the taught variant barcodes are pushed;
//              result side: a bare family code fans out to every
//              variant, a bare code on a SUFFIXED tube is remapped to
//              that variant). Data-driven: adding a component
//              { code:'GLU', suffix:'GLU-1H' } teaches the whole
//              pattern with no code edit.
//   channel  : the machine's test channel number (metadata, logged only;
//              null = computed-only code, never downloaded)
//   unit     : unit of the EMITTED row (config unit WINS over OBX-6 -
//              the mmol/L GLU variants convert a mg/dL report)
//   targets  : [{ test_id, component_id }, ...] - ONE payload row PER
//              TARGET, each row carrying BOTH ids, so Laravel binds the
//              result to the exact test + component with NO lookup.
//              One reported code fans out to EVERY target of EVERY
//              component with that code; Laravel routes rows by
//              test_id + component_id and parks the ones not ordered.
//   functions: run in order (identical engine to ErbaXL / MaglumiX8):
//                unit_convert { factor, from, to }  (reported-unit aware)
//                round        { decimal }
//                format       { type:'comma' }
//                computed     { formula }  BII_FROM_BIT_BID,
//                             LDLC_FRIEDEWALD (inputs resolved by
//                             component NAME; guards kept)
//
// The config below is the DEMO config: demo machine_id / api_key and
// demo UUID pairs you can paste straight into a fresh Laravel - replace
// them with YOUR production pairs. The placeholder comments are the
// config TODOs kept from the kit pattern: BUN has targets: [] and one
// GLU-2H target has test_id: null ('not in export: paste its test_id').
// Until those are pasted:
//   - components with NO targets never consume their code - the raw
//     value still reaches Laravel as a passthrough row (zero data loss);
//   - targets with a null test_id are SKIPPED with a loud log
//     (CFG.OMIT_ROWS_WITHOUT_TEST_ID, default true).
var MACHINE_CONFIG = {
    machine_id: '01a23811-0000-7000-8000-d1a00000e001',
    api_key:    '01a23810-0000-7000-8000-d1a00000e002',
    directional: 'bidirectional',
    sample_type: 'serum',

    serve_orders: true,
    manual_barcode_expand: true,

    components: [
        // ---- GLUCOSE family: one instrument code (GLU), four timing variants
        // (the demo family that proves the generic suffix machinery on the
        // Dimension wire; mmol/L variants convert the mg/dL report)
        { name: 'Fasting Plasma Glucose', code: 'GLU', suffix: 'GLU-F', channel: 1, unit: 'mg/dL', ref_range: null, order: 1,
          targets: [
              { test_id: '01a23900-0000-7000-8000-d1a00b000101', component_id: '01a23900-0000-7000-8000-d1a00b000201' }
          ],
          functions: [{ name: 'round', params: { decimal: 2 } }] },
        { name: 'Random Plasma Glucose', code: 'GLU', suffix: 'GLU-R', channel: 1, unit: 'mg/dL', ref_range: null, order: 1,
          targets: [
              { test_id: '01a23900-0000-7000-8000-d1a00b000102', component_id: '01a23900-0000-7000-8000-d1a00b000202' }
          ],
          functions: [{ name: 'round', params: { decimal: 2 } }] },
        { name: 'Fasting Plasma Glucose (mmol/L)', code: 'GLU', suffix: 'GLU-F', channel: 1, unit: 'mmol/L', ref_range: null, order: 1,
          targets: [
              { test_id: '01a23900-0000-7000-8000-d1a00b000103', component_id: '01a23900-0000-7000-8000-d1a00b000203' }
          ],
          functions: [{ name: 'unit_convert', params: { factor: 0.05551, from: 'mg/dL', to: 'mmol/L' } }, { name: 'round', params: { decimal: 2 } }] },
        { name: 'Plasma Glucose 1 hr after 75gm glucose intake', code: 'GLU', suffix: 'GLU-1H', channel: 1, unit: 'mg/dL', ref_range: null, order: 3,
          targets: [
              { test_id: '01a23900-0000-7000-8000-d1a00b000104', component_id: '01a23900-0000-7000-8000-d1a00b000204' }
          ],
          functions: [{ name: 'round', params: { decimal: 2 } }] },
        { name: 'Plasma Glucose 2 hrs after BF', code: 'GLU', suffix: 'GLU-2H', channel: 1, unit: 'mg/dL', ref_range: null, order: 3,
          targets: [
              { test_id: '01a23900-0000-7000-8000-d1a00b000105', component_id: '01a23900-0000-7000-8000-d1a00b000205' },
              { test_id: null, component_id: '01a23900-0000-7000-8000-d1a00b000206' }   // not in export: paste its test_id
          ],
          functions: [{ name: 'round', params: { decimal: 2 } }] },

        // ---- REAL capture codes (live EXL captures 11-Nov-2025: ALTI 72
        // U/L + CRE2 0.59 mg/dL on sample 152)
        { name: 'ALT (SGPT)', code: 'ALTI', channel: 2, unit: 'U/L', ref_range: null, order: 1,
          targets: [
              { test_id: '01a23900-0000-7000-8000-d1a00a000101', component_id: '01a23900-0000-7000-8000-d1a00a000201' }
          ],
          functions: [{ name: 'round', params: { decimal: 2 } }] },
        { name: 'Creatinine', code: 'CRE2', channel: 3, unit: 'mg/dL', ref_range: null, order: 1,
          targets: [
              { test_id: '01a23900-0000-7000-8000-d1a00c000101', component_id: '01a23900-0000-7000-8000-d1a00c000201' }
          ],
          functions: [{ name: 'round', params: { decimal: 2 } }] },

        // ---- PLACEHOLDER code: paste-pending (the AST/Alb/Urea class of
        // the reference kits) - the code stays UNCONSUMED, its values pass
        // through with null ids until the Laravel pairs are pasted
        { name: 'Urea (BUN)', code: 'BUN', channel: 4, unit: 'mg/dL', ref_range: null, order: 1,
          targets: [],   // NEW TEST: paste test_id + component_id
          functions: [{ name: 'round', params: { decimal: 2 } }] }
    ]
};

// --------------------------------------------------- channel behavior
var MCFG = MACHINE_CONFIG;
var MACHINE_DIR = String(MCFG.directional == null ? 'bidirectional' : MCFG.directional).toLowerCase();
var SERVE_ORDERS = (MCFG.serve_orders === undefined || MCFG.serve_orders === null)
    ? (MACHINE_DIR === 'bidirectional')
    : !!MCFG.serve_orders;

// manual_barcode_expand (config parity with the ErbaXL pattern): in the
// ErbaXL ASTM channel it expands assistant-keyed 4/5-digit tube ids. The
// Dimension flow has NO keyed short-barcode input - the I frame carries
// the full barcode - so the switch is derived and logged at deploy for
// parity, but expands nothing here.
var EXPAND_MANUAL_BARCODES = (MCFG.manual_barcode_expand === undefined
        || MCFG.manual_barcode_expand === null)
    ? true
    : !!MCFG.manual_barcode_expand;

// -------------------------------------------- config duplicate self-check
// v4 TARGETS-aware guard: the GLU family (five components, one code,
// disjoint targets) is LEGAL. What Laravel cannot version is the SAME
// (code, unit, test_id, component_id) pair emitted twice. Warn once per
// deploy (same guard as the ErbaXL audit H6, retargeted to pairs).
if (!globalChannelMap.get('dimensionComponentDupWarned')) {
    var _pairSeen = {}, _pairFound = [];
    for (var _dci = 0; _dci < MACHINE_CONFIG.components.length; _dci++) {
        var _dc = MACHINE_CONFIG.components[_dci];
        if (!_dc || !_dc.code || !_dc.targets) { continue; }
        for (var _dti = 0; _dti < _dc.targets.length; _dti++) {
            var _dt = _dc.targets[_dti] || {};
            var _dkey = String(_dc.code).toUpperCase() + '|'
                      + String(_dc.unit == null ? '' : _dc.unit).toLowerCase() + '|'
                      + String(_dt.test_id == null ? '' : _dt.test_id) + '|'
                      + String(_dt.component_id == null ? '' : _dt.component_id);
            if (_pairSeen[_dkey] && _pairFound.indexOf(_dkey) < 0) { _pairFound.push(_dkey); }
            _pairSeen[_dkey] = 1;
        }
    }
    if (_pairFound.length > 0) {
        logger.warn('[DimensionEXL] MACHINE_CONFIG emits DUPLICATE payload rows for: '
            + _pairFound.join(', ') + ' - keep ONE component per '
            + '(code, unit, test_id, component_id) or Laravel versions one '
            + 'row over the other (audit H6)');
    }
    globalChannelMap.put('dimensionComponentDupWarned', 'true');
}

// ======================= GENERIC SUFFIX ROUND ==========================
// Ported verbatim from the ErbaXL-wl-rs v15 / Pentra-400 v6 / MaglumiX8 v5
// channel generation onto the Dimension HL7 conversion output. The
// tube-suffix pattern is GENERIC for ALL test families and learned from
// MACHINE_CONFIG - no hardcoded family:
//
//   SUFFIX_MAP        tube suffix 'F' -> variant test code 'GLU-F'
//                     (taught by every component { code, suffix } pair)
//   FAMILY_VARIANTS   family 'GLU' -> ['GLU-F','GLU-R','GLU-1H','GLU-2H']
//   parseTubeBarcode  '2612190016-1H' -> { full, base:'2612190016', suffix:'1H' }
//   barcodeCandidatesFor  [full, base] + taught variant barcodes when the
//                     tube names no variant (no-suffix tube = WHOLE family)
//   selectServeRows   the serve cascade (exact / base+variants / base+suffix
//                     / suffix-unmapped-base / no-match / suffix-no-match)
//   remapBareByTubeSuffix  a bare family code reported on a SUFFIXED tube
//                     is renamed to the variant the tube names (sibling
//                     variants never - mislabel protection)
//
// Families WITHOUT variants (ALTI, CRE2, BUN, ...) are unaffected: one
// row, one target set - the generic rule degenerates to the old behavior.
// MIXED-CASE LESSON (Maglumi v5 fix kept): the raw maps key UPPERCASE -
// every family lookup uppercases BEFORE bareCodeOf.
var SUFFIX_MAP = (function () {
    var m = {};
    for (var i = 0; i < MACHINE_CONFIG.components.length; i++) {
        var c = MACHINE_CONFIG.components[i];
        if (!c || !c.code || !c.suffix) { continue; }
        var code = String(c.code).toUpperCase();
        var suf = String(c.suffix).toUpperCase();
        if (suf.indexOf(code + '-') !== 0) { continue; }        // not a variant of code
        var tube = suf.substring(code.length + 1);
        if (tube.length === 0) { continue; }
        if (m[tube] === undefined) { m[tube] = suf; }           // first component wins
    }
    return m;
})();

// tube suffix ('F','R','1H',...) -> LIS variant test code ('GLU-F',...) or ''
function suffixTestCode(tubeSuffix) {
    return SUFFIX_MAP[String(tubeSuffix == null ? '' : tubeSuffix).trim().toUpperCase()] || '';
}

// bare analyzer code behind a variant ('GLU-F' -> 'GLU'), or ''
function bareCodeOf(variantCode) {
    var v = String(variantCode == null ? '' : variantCode);
    var dash = v.indexOf('-');
    return (dash > 0) ? v.substring(0, dash) : '';
}

// families learned ONCE from the SUFFIX_MAP: { family: [variants...] }
var FAMILY_VARIANTS = (function () {
    var m = {};
    for (var k in SUFFIX_MAP) {
        if (!SUFFIX_MAP.hasOwnProperty(k)) { continue; }
        var variant = String(SUFFIX_MAP[k]).toUpperCase();
        var fam = bareCodeOf(variant);
        if (fam === '') { continue; }
        if (m[fam] === undefined) { m[fam] = []; }
        if (m[fam].indexOf(variant) < 0) { m[fam].push(variant); }
    }
    return m;
})();

// does testCode belong to the variant family 'familyBare'? Data-driven:
// true for the bare code itself and for every variant the config teaches.
// Unknown codes are never family members.
function isVariantOfFamily(testCode, familyBare) {
    var tc = String(testCode == null ? '' : testCode).trim().toUpperCase();
    var fam = String(familyBare == null ? '' : familyBare).trim().toUpperCase();
    if (tc.length === 0 || fam.length === 0) { return false; }
    if (tc === fam) { return true; }
    var variants = FAMILY_VARIANTS[fam];
    if (variants === undefined) { return false; }
    for (var i = 0; i < variants.length; i++) {
        if (variants[i] === tc) { return true; }
    }
    return false;
}

// tube barcode -> { full, base, suffix }. The suffix is everything after
// the FIRST dash, uppercased; QC composites and NOBC- quarantine barcodes
// carry no taught suffix and stay variant-blind.
function parseTubeBarcode(bc) {
    var v = String(bc == null ? '' : bc).trim();
    var out = { full: v, base: v, suffix: '' };
    if (v.length === 0) { return out; }
    var dash = v.indexOf('-');
    if (dash > 0) {
        out.base = v.substring(0, dash);
        out.suffix = v.substring(dash + 1).toUpperCase();
    }
    return out;
}

// does the TUBE name a specific variant? true when the tube suffix is empty
// OR not taught by any component (unmapped suffixes are stripped - the tube
// is variant-blind). A mapped suffix (-1H -> GLU-1H) names one variant.
function tubeNamesNoVariant(bcInfo) {
    return suffixTestCode(bcInfo.suffix) === '';
}

// barcode lookup candidates for ONE parsed tube: the analyzer-sent pair
// [full, base] - plus, for a NO-SUFFIX tube, the taught variant barcodes
// of the same base (2612190016-F / -R / -1H / -2H ...). The no-suffix rule
// serves the WHOLE family, so rows stored under variant barcodes must be
// fetched too. Used by STEP 2 (serve select) and STEP 3 (payload
// candidates -> Writer link select).
function barcodeCandidatesFor(bcInfo) {
    var cands = [String(bcInfo.full)];
    if (String(bcInfo.base) !== String(bcInfo.full)) { cands.push(String(bcInfo.base)); }
    if (tubeNamesNoVariant(bcInfo)) {
        for (var k in SUFFIX_MAP) {
            if (SUFFIX_MAP.hasOwnProperty(k)) {
                var vc = bcInfo.base + '-' + k;
                if (cands.indexOf(vc) < 0) { cands.push(vc); }
            }
        }
    }
    return cands;
}

// matching cascade over the pending rows fetched for the barcode candidates
// (ErbaXL v15 verbatim semantics):
//   1. rows stored under the exact tube barcode   -> serve them all
//   2. rows stored under the base barcode:
//        suffix mapped   -> LIS test of the suffix (or the bare base code
//                           wildcard) first, then every other NON-VARIANT
//                           test of the base (sibling variants of the SAME
//                           family are NEVER served - they would mislabel
//                           the tube)
//        suffix unmapped -> the suffix is auto-STRIPPED and ALL base rows
//                           are served with their normal codes
//        no suffix       -> the WHOLE FAMILY - all rows of the bare
//                           barcode PLUS the rows stored under the taught
//                           variant barcodes (rule base+variants)
// returns { rows: [...], rule: 'exact|base+variants|base|base+suffix|suffix-unmapped-base|no-match|suffix-no-match' }
function selectServeRows(rows, bcInfo) {
    var fullRows = [];
    var baseRows = [];
    var variantTubeRows = [];      // rows under <base>-<taught suffix>
    for (var i = 0; i < rows.length; i++) {
        var rb = String(rows[i].barcode == null ? '' : rows[i].barcode);
        if (rb === bcInfo.full) { fullRows.push(rows[i]); }
        else if (rb === bcInfo.base) { baseRows.push(rows[i]); }
        else if (tubeNamesNoVariant(bcInfo)
                 && rb.indexOf(bcInfo.base + '-') === 0
                 && suffixTestCode(rb.substring(bcInfo.base.length + 1)) !== '') {
            variantTubeRows.push(rows[i]);        // taught variant barcode of THIS tube
        }
    }
    if (tubeNamesNoVariant(bcInfo)) {
        // no-suffix rule (variant-blind tube: no suffix, or a suffix no
        // component teaches - it is stripped): everything pending for this
        // tube base - the exact/bare rows AND every taught variant-barcode
        // row. Sibling isolation only applies when the tube NAMES a variant.
        var all = fullRows.concat(baseRows).concat(variantTubeRows);
        if (all.length > 0) {
            return { rows: all, rule: (variantTubeRows.length > 0 ? 'base+variants' : 'exact') };
        }
        return { rows: [], rule: 'no-match' };
    }
    if (fullRows.length > 0) { return { rows: fullRows, rule: 'exact' }; }
    if (baseRows.length > 0) {
        var want = suffixTestCode(bcInfo.suffix);
        if (want === '') {
            // NO component teaches this tube suffix -> strip it and serve
            // the plain base rows (normal codes). Logged loudly in STEP 2
            // so an unexpected suffix is never silent.
            return { rows: baseRows, rule: 'suffix-unmapped-base' };
        }
        // the suffix IS the tube identity: serve only when the variant
        // it names (or the bare family code as a wildcard) is actually
        // pending; sibling variants are never served (would mislabel).
        var bare = bareCodeOf(want);
        var variantRows = [];
        var otherRows = [];
        for (var j = 0; j < baseRows.length; j++) {
            var tc = String(baseRows[j].testCode == null ? '' : baseRows[j].testCode).trim().toUpperCase();
            if (tc === want || (bare !== '' && tc === bare)) { variantRows.push(baseRows[j]); }
            else if (!isVariantOfFamily(tc, bare)) { otherRows.push(baseRows[j]); }
        }
        if (variantRows.length === 0) { return { rows: [], rule: 'suffix-no-match' }; }
        return { rows: variantRows.concat(otherRows), rule: 'base+suffix' };
    }
    return { rows: [], rule: 'no-match' };
}

// result-side remap: the analyzer reported the BARE family code (e.g.
// GLU) on a tube whose barcode carries a mapped suffix -> rename it to
// the LIS variant code the tube names (2612190016-1H + OBX-3 GLU ->
// GLU-1H). Generic: works for ANY variant family a component defines.
// Mutates the raw* maps. Returns a note or '' when nothing moved.
function remapBareByTubeSuffix(rawValues, rawStrings, rawMeta, tubeSuffix) {
    if (tubeSuffix == null || String(tubeSuffix) === '') { return ''; }
    var want = suffixTestCode(tubeSuffix);
    if (want === '') { return ''; }
    var bare = bareCodeOf(want);
    if (bare === '') { return ''; }
    if (rawValues[want] !== undefined || rawStrings[want] !== undefined) { return ''; }
    var hadNum = rawValues[bare] !== undefined;
    var hadStr = rawStrings[bare] !== undefined && String(rawStrings[bare]).length > 0;
    if (!hadNum && !hadStr) { return ''; }
    if (hadNum) { rawValues[want] = rawValues[bare]; delete rawValues[bare]; }
    if (hadStr) { rawStrings[want] = rawStrings[bare]; delete rawStrings[bare]; }
    if (rawMeta[bare] !== undefined) { rawMeta[want] = rawMeta[bare]; delete rawMeta[bare]; }
    return bare + ' -> ' + want + ' (tube suffix -' + tubeSuffix + ')';
}

// ------------------------------------- test code -> component lookup
// Built ONCE: LIS test_code (worklist side) -> MACHINE_CONFIG component.
// Exact variant first ('GLU-F'), then the family wildcard (bare 'GLU'
// resolves through any component of the GLU family - the same cascade the
// serve rows use). STEP 2 uses this as the DOWNLOAD GATE: a worklist code
// that resolves to NO component (unknown) or to a computed-only row
// (channel null) is skipped with a warning - the instrument never
// receives a test name it has no application for (M-R reason 5 guard).
var TEST_CODE_COMPONENT = (function () {
    var exact = {}, family = {};
    for (var i = 0; i < MACHINE_CONFIG.components.length; i++) {
        var c = MACHINE_CONFIG.components[i];
        if (!c || !c.code) { continue; }
        var full = String(c.suffix ? c.suffix : c.code).toUpperCase();
        if (exact[full] === undefined) { exact[full] = c; }
        var dash = full.indexOf('-');
        if (dash > 0) {
            var bare = full.substring(0, dash);
            if (family[bare] === undefined) { family[bare] = c; }
        }
    }
    return { exact: exact, family: family };
})();

// LIS test_code -> component (exact variant, then family wildcard), or null
function componentForTestCode(tc) {
    var v = String(tc == null ? '' : tc).trim().toUpperCase();
    if (v.length === 0) { return null; }
    return TEST_CODE_COMPONENT.exact[v] || TEST_CODE_COMPONENT.family[v] || null;
}

// --------------------------------------------------- deploy audit (once)
// Logs the resolved variant-families map, the machine-code map and the
// targets paste list, so a deploy log answers "which families does this
// channel isolate?" and "which UUID pairs are still missing?" without
// reading the config.
if (!globalChannelMap.get('dimensionSuffixAuditLogged')) {
    var _famParts = [];
    for (var _fk in FAMILY_VARIANTS) {
        if (FAMILY_VARIANTS.hasOwnProperty(_fk)) {
            _famParts.push(_fk + '=' + FAMILY_VARIANTS[_fk].join('|'));
        }
    }
    logger.info('[DimensionEXL] v1 variant families (tube-suffix pattern, generic): '
        + (_famParts.length > 0 ? _famParts.join(', ')
                                : '(none taught - every component is variant-less)'));
    var _cmMap = {}, _cmComputed = [];
    for (var _ci = 0; _ci < MACHINE_CONFIG.components.length; _ci++) {
        var _cc = MACHINE_CONFIG.components[_ci];
        if (!_cc || !_cc.code) { continue; }
        var _clabel = String(_cc.suffix ? _cc.suffix : _cc.code);
        if (_cc.channel === null) { _cmComputed.push(_clabel); continue; }
        var _ck = String(_cc.code).toUpperCase();
        if (_cmMap[_ck] === undefined) { _cmMap[_ck] = []; }
        if (_cmMap[_ck].indexOf(_clabel) < 0) { _cmMap[_ck].push(_clabel); }
    }
    var _cmParts = [];
    for (var _cmK in _cmMap) {
        if (_cmMap.hasOwnProperty(_cmK)) { _cmParts.push(_cmK + '=' + _cmMap[_cmK].join('|')); }
    }
    if (_cmComputed.length > 0) { _cmParts.push('computed(never ordered):' + _cmComputed.join('|')); }
    logger.info('[DimensionEXL] MACHINE_CONFIG machine-code map (code=variants): ' + _cmParts.join(', '));
    // targets audit: name every component that still lacks its Laravel
    // UUID pairs (targets [], or a pair with test_id null) - the paste list.
    var _tgMissing = [], _tgNullTest = [], _tgTotal = 0, _tgPairs = 0;
    for (var _ti = 0; _ti < MACHINE_CONFIG.components.length; _ti++) {
        var _tc2 = MACHINE_CONFIG.components[_ti];
        if (!_tc2 || !_tc2.code) { continue; }
        var _tg = (_tc2.targets != null && typeof _tc2.targets.length === 'number') ? _tc2.targets : [];
        _tgTotal++;
        _tgPairs += _tg.length;
        if (_tg.length === 0) {
            _tgMissing.push(String(_tc2.suffix ? _tc2.suffix : _tc2.code));
        } else {
            for (var _tj = 0; _tj < _tg.length; _tj++) {
                var _tp = _tg[_tj] || {};
                if (_tp.test_id == null) {
                    _tgNullTest.push(String(_tc2.suffix ? _tc2.suffix : _tc2.code)
                        + '(' + (_tp.component_id == null ? '?' : _tp.component_id) + ')');
                }
            }
        }
    }
    if (_tgMissing.length > 0 || _tgNullTest.length > 0) {
        logger.warn('[DimensionEXL] v1 targets audit: ' + _tgPairs + ' UUID pair(s) loaded for '
            + _tgTotal + ' component(s); PASTE STILL NEEDED ->'
            + (_tgMissing.length > 0 ? ' empty targets: [' + _tgMissing.join(', ') + ']' : '')
            + (_tgNullTest.length > 0 ? ' test_id:null pairs: [' + _tgNullTest.join(', ') + ']' : '')
            + ' (rows still emit and Laravel heals by code until the pairs are pasted)');
    } else {
        logger.info('[DimensionEXL] v1 targets audit: ' + _tgPairs + ' UUID pair(s) loaded for '
            + _tgTotal + ' component(s) - all linked');
    }
    globalChannelMap.put('dimensionSuffixAuditLogged', 'true');
}

// ----------------------------------------------------------------- helpers
// (declared here so STEP 2 / STEP 3 share them - transformer steps run in
//  one JavaScript scope, same as the ErbaXL / MaglumiX8 channels)

function fld(fields, n) {
    // 1-based HL7 field of a segment fields list. MSH fields were spliced
    // so fields[n] == MSH-n (fields[1] = '|', fields[2] = '^~\&').
    return (fields != null && fields.length > n) ? String(fields[n] == null ? '' : fields[n]) : '';
}

function comp(value, n) {
    // n-th (1-based) '^' component of an HL7 field
    var parts = String(value == null ? '' : value).split('^');
    return (parts.length >= n) ? String(parts[n - 1] == null ? '' : parts[n - 1]) : '';
}

function escXml(s) {
    return String(s == null ? '' : s)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

// MSH-7 timestamps - yyyyMMddHHmmss, Dhaka-local.
// Belt and braces: also start Mirth with -Duser.timezone=Asia/Dhaka.
function hl7Timestamp() {
    try {
        var f = new java.text.SimpleDateFormat('yyyyMMddHHmmss');
        f.setTimeZone(java.util.TimeZone.getTimeZone('Asia/Dhaka'));
        return String(f.format(new java.util.Date()));
    } catch (noJava) {
        // outside Mirth (offline unit tests): Asia/Dhaka = UTC+6, no DST
        var d = new Date(Date.now() + 6 * 3600 * 1000);
        function p(n, w) { var s = String(n); while (s.length < w) { s = '0' + s; } return s; }
        return String(d.getUTCFullYear()) + p(d.getUTCMonth() + 1, 2) + p(d.getUTCDate(), 2)
             + p(d.getUTCHours(), 2) + p(d.getUTCMinutes(), 2) + p(d.getUTCSeconds(), 2);
    }
}

// HL7 TS -> 'YYYY-MM-DD HH:MM:SS' (payload date / completed_at), else null
function dbDateString(hl7ts) {
    var digits = String(hl7ts == null ? '' : hl7ts).replace(/[^0-9]/g, '');
    if (digits.length >= 14) {
        return digits.substring(0, 4) + '-' + digits.substring(4, 6) + '-' + digits.substring(6, 8)
             + ' ' + digits.substring(8, 10) + ':' + digits.substring(10, 12) + ':' + digits.substring(12, 14);
    }
    if (digits.length >= 8) {
        return digits.substring(0, 4) + '-' + digits.substring(4, 6) + '-' + digits.substring(6, 8) + ' 00:00:00';
    }
    return null;
}

function validBarcode(bc) {
    // Dimension sample ids are plain strings (Sample # field, Table 1-12).
    var v = String(bc == null ? '' : bc).trim();
    if (v.length < CFG.MIN_BARCODE_LENGTH) { return ''; }
    if (v === '0') { return ''; }
    return v;
}

function dbToHl7Name(dbName) {
    // DB patient_name 'LAST,FIRST' -> HL7 PID-5 'LAST^FIRST'
    var n = String(dbName == null ? '' : dbName).trim();
    if (n.length === 0) { return ''; }
    var idx = n.indexOf(',');
    if (idx >= 0) {
        var last = n.substring(0, idx).trim();
        var first = n.substring(idx + 1).trim();
        return last + (first.length > 0 ? '^' + first : '');
    }
    return n.replace(/\s+/g, '^');
}

function hl7ToDbName(hl7Name) {
    // HL7 PID-5 'LAST^FIRST' -> DB patient_name 'LAST,FIRST'
    var n = String(hl7Name == null ? '' : hl7Name).trim();
    if (n.length === 0) { return ''; }
    var comps = n.split('^');
    var last = (comps.length > 0 ? comps[0] : '').trim();
    var first = (comps.length > 1 ? comps[1] : '').trim();
    if (last.length > 0 && first.length > 0) { return last + ',' + first; }
    return last.length > 0 ? last : first;
}

function sexCodeOf(gender) {
    // Dimension downloads carry no gender field (Table 1-12) - the map is
    // kept for payload parity; DEFAULT '' travels as unknown.
    return '';
}

function sampleTypeCodeOf(sampleType) {
    var s = String(sampleType == null ? '' : sampleType).trim().toLowerCase();
    return CFG.SAMPLE_TYPE_CODE_MAP[s] || CFG.DEFAULT_SAMPLE_TYPE_CODE;
}

function priorityCodeOf(priority) {
    var p = String(priority == null ? '' : priority).trim().toLowerCase();
    return CFG.PRIORITY_CODE_MAP[p] || CFG.DEFAULT_PRIORITY_CODE;
}

// Dimension sample-type digit -> readable text (Table 1-12 codes)
function sampleTypeTextOf(code) {
    var m = { '1': 'Serum', '2': 'Plasma', '3': 'Urine', '4': 'CSF', 'W': 'Whole Blood' };
    var c = String(code == null ? '' : code).trim().toUpperCase();
    return m[c] || '';
}

// Dimension priority digit -> readable text (Table 1-12 codes)
function priorityTextOf(code) {
    var m = { '0': 'Routine', '1': 'STAT', '2': 'ASAP', '3': 'QC', '4': 'XQC' };
    var c = String(code == null ? '' : code).trim();
    return m[c] || '';
}

// ------------------------------------------------------------------- parse
var raw = String(connectorMessage.getRawData());
var normalized = raw.replace(/\r\n/g, '\r').replace(/\n/g, '\r');
var rawLines = normalized.split('\r');

var segments = [];                 // [{name, fields}]
var unknownSegments = 0;

for (var li = 0; li < rawLines.length; li++) {
    var line = String(rawLines[li] == null ? '' : rawLines[li]);
    // strip any residual control chars; KEEP the ER7 delimiters
    line = line.replace(/[\x00-\x08\x0b\x0c\x0e-\x1f]/g, '').trim();
    if (line.length === 0) { continue; }

    var name = line.substring(0, 3).toUpperCase();
    if ('MSH,PID,OBR,OBX,NTE,QRD,MSA,ERR'.indexOf(name) < 0
            || name.length !== 3) {
        unknownSegments++;
        continue;
    }

    var fields = line.split('|');
    if (name === 'MSH' && fields.length > 1) {
        // splice the field separator itself: fields[n] == MSH-n afterwards
        fields = ['MSH', '|'].concat(fields.slice(1));
    }
    segments.push({ name: name, fields: fields });
}

// ------------------------------------------------------- mode detection
var msgType = '';
var ctrlId = '';
var firstMsh = null;
for (var mi = 0; mi < segments.length; mi++) {
    if (segments[mi].name === 'MSH') { firstMsh = segments[mi]; break; }
}
if (firstMsh != null) {
    msgType = fld(firstMsh.fields, 9).trim().toUpperCase();
    ctrlId = fld(firstMsh.fields, 10).trim();
}

var firstObr = null;
for (var oi = 0; oi < segments.length; oi++) {
    if (segments[oi].name === 'OBR') { firstObr = segments[oi]; break; }
}
// Dimension QC = the C frame conversion: OBR-4.2 == 'CALIBRATION'
var isQc = (firstObr != null
            && comp(fld(firstObr.fields, 4), 2).trim().toUpperCase() === 'CALIBRATION');

var hasQuery = false;              // QRY^A19 (I frame barcode query)
var hasResults = false;            // ORU^R01 patient result (R frame)
var isQcResults = false;           // ORU^R01 calibration (C frame)
var hasDownloadAck = false;        // ACK^D01 (M-A / M-R acceptance)
var isSelfAck = false;             // ACK^P01 / ACK^N01 plugin self-acks

var query = { barcode: '', qrdEcho: '' };
var downloadAck = { status: '', sampleId: '', reason: '', errText: '' };

if (msgType.indexOf('QRY^A19') >= 0) {
    hasQuery = true;
    for (var qi = 0; qi < segments.length; qi++) {
        if (segments[qi].name === 'PID') {
            // the plugin puts the scanned barcode in PID-3.1 (and QRD-8)
            query.barcode = comp(fld(segments[qi].fields, 3), 1).trim();
            break;
        }
    }
    for (var qi2 = 0; qi2 < segments.length; qi2++) {
        if (segments[qi2].name === 'QRD') {
            query.qrdEcho = comp(fld(segments[qi2].fields, 8), 1).trim();
            break;
        }
    }
    if (query.barcode.length === 0 && query.qrdEcho.length > 0) {
        query.barcode = query.qrdEcho;   // QRD-8 fallback
    }
} else if (msgType.indexOf('ORU^R01') >= 0) {
    hasResults = true;
    isQcResults = isQc;
} else if (msgType.indexOf('ACK^D01') >= 0) {
    hasDownloadAck = true;
    for (var ai = 0; ai < segments.length; ai++) {
        if (segments[ai].name === 'MSA') {
            downloadAck.status = fld(segments[ai].fields, 1).trim().toUpperCase();   // AA / AE
            downloadAck.sampleId = fld(segments[ai].fields, 2).trim();
            downloadAck.reason = fld(segments[ai].fields, 3).trim();
            break;
        }
    }
    for (var ai2 = 0; ai2 < segments.length; ai2++) {
        if (segments[ai2].name === 'ERR') {
            downloadAck.errText = fld(segments[ai2].fields, 3).trim();
            break;
        }
    }
} else if (msgType.indexOf('ACK^P01') >= 0 || msgType.indexOf('ACK^N01') >= 0) {
    isSelfAck = true;
}

var mode = 'NOISE';
if (hasQuery)                     { mode = 'QUERY'; }
else if (hasResults && isQcResults) { mode = 'QC_RESULTS'; }
else if (hasResults)              { mode = 'RESULTS'; }
else if (hasDownloadAck)          { mode = 'DOWNLOAD_ACK'; }
else if (isSelfAck)               { mode = 'PLUGIN_SELF_ACK'; }

// --------------------------------------- propagate config to the channel
// STEP 2 runs in this scope and reads CFG directly; the destinations have
// their own scopes, so the DB config travels through the channel map -
// ONE edit point (the CFG block above).
channelMap.put('mode', mode);
channelMap.put('mirth_source', comp(fld(firstMsh != null ? firstMsh.fields : null, 3), 1).trim() || CFG.PEER_APP);
channelMap.put('mirth_type', msgType);
channelMap.put('hasQuery', String(hasQuery));
channelMap.put('hasResults', String(hasResults));
channelMap.put('isQc', String(isQcResults));
channelMap.put('hasDownloadAck', String(hasDownloadAck));
channelMap.put('msgType', msgType);
channelMap.put('mshCtrlId', ctrlId);
channelMap.put('deviceModel', CFG.DEVICE_MODEL);
channelMap.put('segmentCount', segments.length);
channelMap.put('unknownSegmentCount', unknownSegments);
channelMap.put('queryJson', JSON.stringify(query));
channelMap.put('downloadAckJson', JSON.stringify(downloadAck));
channelMap.put('familyVariantsJson', JSON.stringify(FAMILY_VARIANTS));
channelMap.put('headerTimestamp', hl7Timestamp());
channelMap.put('rawMessage', raw);
channelMap.put('cfgDbFlavor', CFG.DB_FLAVOR);
channelMap.put('cfgDbDriver', CFG.DB_DRIVER);
channelMap.put('cfgDbUrl', CFG.DB_URL);
channelMap.put('cfgDbUser', CFG.DB_USER);
channelMap.put('cfgDbPass', CFG.DB_PASS);
channelMap.put('machineDirectional', MACHINE_DIR);
channelMap.put('serveOrders', String(SERVE_ORDERS));
channelMap.put('registryKey', CFG.REGISTRY_KEY);
channelMap.put('sampleTypeText', isQcResults ? '' : (function () {
    // last-resort specimen text lives on the NTE SAMPLE_TYPE row (STEP 3
    // re-reads it per group); here only for the log
    for (var nI = 0; nI < segments.length; nI++) {
        if (segments[nI].name === 'NTE'
                && fld(segments[nI].fields, 3).trim().toUpperCase() === 'SAMPLE_TYPE') {
            return fld(segments[nI].fields, 4).trim();
        }
    }
    return '';
})());

logger.info('[DimensionEXL] parsed ' + segments.length + ' segment(s); type=' + msgType
    + '; mode=' + mode + (mode === 'QUERY'
        ? '; query barcode=' + query.barcode + ' (QRD echo ' + query.qrdEcho + ')'
        : (hasResults ? '; QC=' + isQcResults + ' ctrl=' + ctrlId
           : (hasDownloadAck ? '; MSA=' + downloadAck.status + ' sample=' + downloadAck.sampleId
              + (downloadAck.reason.length > 0 ? ' reason=' + downloadAck.reason : '') : '')))
    + '; directional=' + MACHINE_DIR + ' serve_orders=' + SERVE_ORDERS
    + ' registryKey=' + CFG.REGISTRY_KEY);
if (unknownSegments > 0) {
    logger.warn('[DimensionEXL] ' + unknownSegments + ' unknown segment(s) skipped');
}
if (isSelfAck) {
    logger.info('[DimensionEXL] ' + msgType + ' plugin self-ack received - '
        + 'poll acceptance is handled inside the transmission mode (logged only)');
}
