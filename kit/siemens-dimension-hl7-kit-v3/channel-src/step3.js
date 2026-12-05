// ==========================================================================
// DimensionEXL-hl7 - STEP 3: map ORU^R01 results through MACHINE_CONFIG
// (v2.0 - GENERIC SUFFIX round on the v4 TARGETS pattern: a bare family
//  code on a no-suffix tube FANS OUT to every variant component of the
//  family - one row per variant, each with its OWN code + unit conversion
//  + targets; a bare code on a SUFFIXED tube is remapped to the variant
//  the tube names (siblings never); one payload row per MACHINE_CONFIG
//  target, each row carrying test_id + component_id)
// ==========================================================================
// Runs when STEP 1 detected hasResults (ORU^R01 converted from the R / C
// frame by the plugin - exact shapes of DimensionHL7Translator):
//
// patient result (R frame -> ORU^R01):
//     MSH|^~\&|DimensionEXL|Dimension|LIS|LIS|20251111||ORU^R01|DIM152...|P|2.5.1
//     PID|||Doe,John|||
//     OBR|1|||152^DIMENSIONSAMPLE||||||||||||||||||||20251111102919
//     OBX|1|NM|ALTI^^LN:ALTI|1|72|U/L|||||F|||20251111
//     OBX|2|NM|CRE2^^LN:CRE2|2|0.59|mg/dL|||||F|||20251111
//     NTE|||Error 3: Assay Out Of Range/Diluted      (on error rows)
//     NTE|||SAMPLE_TYPE|Serum
//     NTE|||PRIORITY|Routine
//
// calibration (C frame -> ORU^R01, OBR-4.2 = CALIBRATION):
//     MSH|...||ORU^R01|DIMCALGLU...|P|2.5.1
//     PID||||||
//     OBR|1|||GLU^CALIBRATION||||||||||||||||||||20251111103000
//     OBX|1|ST|LOT^^LN:LOT|1|65318|||||F|||20251111
//     OBX|2|ST|UNITS^^LN:UNITS|2|mg/dL|||||F|||20251111
//     ...
//
// HL7 datatype -> payload mapping: OBX-3.1 code (ST), OBX-5.1 value
// (quantitative NM or qualitative ST - a non-numeric value is kept as a
// raw-string row with numeric:false - zero data loss, ErbaXL audit C2a
// parity), OBX-6 unit, OBX-11 status F, OBX-14 analysis date. The
// BARCODE is OBR-4.1 (the Sample # the LIS matches on) - NOT PID-3
// (PID-3 carries the patient id 'Doe,John' or is empty).
//
// GROUPS: the OBR segment starts the specimen group; OBX/NTE after it
// attach to it (the plugin emits ONE OBR per message - groups exist so a
// stray multi-OBR message still splits per specimen). A group with NO
// usable specimen id is quarantined under 'NOBC-<ts>' (audit C2b parity).
//
// QC (OBR-4.2 = CALIBRATION): stored under the QC composite barcode
// <test>^<lot>^CAL built from the OBR-4.1 test and the OBX LOT value -
// only non-empty parts join (MaglumiX8 name^lot^qcid parity). Worklist
// linking never matches QC barcodes.
//
// The payload shape matches the ErbaXL / MaglumiX8 channels EXACTLY
// (machine_id, api_key, directional, sample_type, barcode, barcode_base,
// barcode_suffix, device_model, date, results[] with per-row test_id +
// component_id, one row per MACHINE_CONFIG target - variant rows carry
// the variant spelling 'GLU-F') plus the DIMENSION additions 'specimen'
// (sample type / priority / analysis time / instrument - Laravel ignores
// unknown keys; documented in the LOGIC doc). lis_sync_push POSTs it
// unchanged. The plugin has ALREADY accepted the result on the wire
// (Result Acceptance M-A) - no application reply exists at this layer.
// ==========================================================================

if (String(channelMap.get('hasResults')) === 'true') {

    // -------------------------------------------------- derived helpers
    function computeDerived(formula, ctx) {
        var rawMap = (ctx && ctx.rawValues) ? ctx.rawValues : {};
        var metaMap = (ctx && ctx.rawMeta) ? ctx.rawMeta : {};
        // v4: resolve formula input codes through MACHINE_CONFIG component
        // NAMES first, falling back to the classic ErbaXL codes.
        function codeByName(name, fallback) {
            var comps = (typeof MACHINE_CONFIG !== 'undefined'
                         && MACHINE_CONFIG.components) || [];
            for (var i = 0; i < comps.length; i++) {
                if (comps[i] && comps[i].code
                        && String(comps[i].name || '').toLowerCase()
                           === String(name).toLowerCase()) {
                    return String(comps[i].code).toUpperCase();
                }
            }
            return fallback;
        }
        if (formula === 'BII_FROM_BIT_BID') {
            var bitC = codeByName('S. Bilirubin (Total)', 'BIT');
            var bidC = codeByName('Serum Bilirubin (Direct)', 'BID');
            if (rawMap[bitC] === undefined || rawMap[bidC] === undefined) { return undefined; }
            if (rawMap[bitC] < rawMap[bidC]) { return undefined; }   // v11 M2
            return rawMap[bitC] - rawMap[bidC];
        }
        if (formula === 'LDLC_FRIEDEWALD') {
            var cholC = codeByName('Total Cholesterol', 'CHOL');
            var hdlC = codeByName('HDL Cholesterol', 'HDLC');
            var tgC = codeByName('Triglyceride', 'TG');
            if (rawMap[cholC] === undefined || rawMap[hdlC] === undefined
                    || rawMap[tgC] === undefined) { return undefined; }
            var isMgdl = function (m) {
                var u = String((m && m.unit) || '').toLowerCase();
                return (u === '' || u === 'mg/dl');
            };
            if (!isMgdl(metaMap[cholC]) || !isMgdl(metaMap[hdlC]) || !isMgdl(metaMap[tgC])) { return undefined; }
            if (rawMap[tgC] >= 400) { return undefined; }            // v11 M2
            return rawMap[cholC] - rawMap[hdlC] - (rawMap[tgC] / 5);
        }
        return undefined;
    }

    function applyFunctions(value, functions, ctx) {
        if (value === undefined || value === null) { return undefined; }
        var result = value;
        var fns = (functions == null) ? [] : functions;
        for (var i = 0; i < fns.length; i++) {
            var fn = fns[i];
            if (!fn || !fn.name) { continue; }
            var params = fn.params || {};
            if (fn.name === 'unit_convert' || fn.name === 'convert_unit') {
                if (typeof result !== 'number') { continue; }
                var rep = String((ctx && ctx.reportedUnit) || '').toLowerCase();
                var toU = String(params.to == null ? '' : params.to).toLowerCase();
                var fromU = String(params.from == null ? '' : params.from).toLowerCase();
                if (toU !== '' && rep === toU) { continue; }
                if (fromU !== '' && rep !== '' && rep !== fromU) { continue; }
                var factor = (params.factor === undefined) ? 1 : params.factor;
                result = result * factor;
            } else if (fn.name === 'round') {
                if (typeof result !== 'number') { continue; }
                var dec = (params.decimal === undefined) ? 0 : params.decimal;
                result = result.toFixed(dec);
            } else if (fn.name === 'format') {
                if (params.type === 'comma') {
                    var s = String(result);
                    var dot = s.indexOf('.');
                    var intPart = (dot >= 0) ? s.substring(0, dot) : s;
                    var decPart = (dot >= 0) ? s.substring(dot + 1) : '';
                    intPart = intPart.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
                    result = (dot >= 0) ? intPart + '.' + decPart : intPart;
                }
            } else if (fn.name === 'computed') {
                var derived = computeDerived(params.formula, ctx);
                if (derived !== undefined) { result = derived; }
            }
        }
        return result;
    }

    // ------------------------------------------------ 1. patient (PID)
    var patientId = '';
    var patientName = '';
    for (var pi = 0; pi < segments.length; pi++) {
        if (segments[pi].name === 'PID') {
            patientId = hl7ToDbName(fld(segments[pi].fields, 3));   // 'Doe,John' style
            patientName = hl7ToDbName(fld(segments[pi].fields, 5));
            if (patientName.length === 0 && patientId.length > 0) {
                patientName = patientId;   // the plugin puts the patient text in PID-3
            }
            break;
        }
    }

    // -------------------- 2. split the message into specimen groups ----
    // OBR starts a group; OBX/NTE attach to the current one.
    var groups = [];
    var curGroup = null;
    for (var gi = 0; gi < segments.length; gi++) {
        var grec = segments[gi];
        if (grec.name === 'OBR') {
            curGroup = { obr: grec.fields, recs: [] };
            groups.push(curGroup);
        } else if (grec.name === 'OBX' || grec.name === 'NTE') {
            if (curGroup == null) {
                curGroup = { obr: null, recs: [] };
                groups.push(curGroup);
            }
            curGroup.recs.push(grec);
        }
        // MSH/PID/MSA/ERR/QRD do not belong to any specimen group
    }

    // per-group pipeline -> payload (null when the group yielded no rows)
    function buildGroupPayload(grp, groupIdx) {
        // ---- barcode: OBR-4.1 (the Sample #), QC composite on CALIBRATION
        var barcode = '';
        var qcTest = '';
        var qcLot = '';
        var isQcGroup = false;
        var analysisTime = '';
        if (grp.obr != null) {
            var obr4 = fld(grp.obr, 4);
            qcTest = comp(obr4, 1).trim();
            isQcGroup = comp(obr4, 2).trim().toUpperCase() === 'CALIBRATION';
            analysisTime = dbDateString(fld(grp.obr, 22));
        }
        if (grp.obr != null && !isQcGroup) {
            barcode = validBarcode(qcTest);
        }
        if (barcode.length === 0) {
            if (isQcGroup) {
                // QC composite: <test>^<lot>^CAL - the lot comes from the
                // OBX LOT row (parsed below); build after the recs loop.
                barcode = '';
            } else {
                barcode = 'NOBC-' + String(channelMap.get('headerTimestamp'))
                        + (patientId.length > 0 ? '-' + patientId : '')
                        + (groups.length > 1 ? '-g' + (groupIdx + 1) : '');
                logger.warn('[DimensionEXL] RESULT group ' + (groupIdx + 1)
                    + ' without a usable specimen id - stored under quarantine '
                    + 'barcode ' + barcode);
            }
        }

        // parse the tube barcode for the GENERIC SUFFIX round (v1). QC
        // composites and NOBC- quarantine barcodes carry no taught suffix
        // and stay variant-blind.
        var bcInfo = null;   // set below once the barcode is final

        // ----------------------------------- 3. parse OBX/NTE -> raw maps
        var rawValues = {};      // code -> number
        var rawStrings = {};     // code -> original string (may be non-numeric)
        var rawMeta = {};        // code -> { unit, ref, flags, status, completed }
        var comments = [];       // error-row texts of this specimen
        var sampleTypeText = '';
        var priorityText = '';
        var resultDate = null;

        for (var ri = 0; ri < grp.recs.length; ri++) {
            var rec = grp.recs[ri];
            if (rec.name === 'NTE') {
                var nte3 = fld(rec.fields, 3).trim();
                var nte4 = fld(rec.fields, 4).trim();
                if (nte3.toUpperCase() === 'SAMPLE_TYPE') {
                    sampleTypeText = nte4;
                } else if (nte3.toUpperCase() === 'PRIORITY') {
                    priorityText = nte4;
                } else if (nte3.length > 0) {
                    // error row: 'Error 3: Assay Out Of Range/Diluted'
                    comments.push(nte3);
                }
                continue;
            }
            if (rec.name !== 'OBX') { continue; }

            var code = comp(fld(rec.fields, 3), 1).trim().toUpperCase();
            var quant = comp(fld(rec.fields, 5), 1).trim();
            if (isQcGroup && code === 'LOT') {
                qcLot = quant;
                rawStrings[code] = quant;   // keep for the CAL passthrough rows
                rawMeta[code] = { unit: '', ref: '', flags: '', status: '',
                                  completed: '', recheck: '0' };
                continue;
            }

            if (code.length === 0) { continue; }
            var rowCompleted = dbDateString(fld(rec.fields, 14));

            rawStrings[code] = quant;
            rawMeta[code] = {
                unit: fld(rec.fields, 6).trim(),
                ref: fld(rec.fields, 7).trim(),
                flags: fld(rec.fields, 8).trim(),
                status: fld(rec.fields, 11).trim(),
                completed: rowCompleted,
                recheck: '0'
            };

            var num = parseFloat(quant.replace(/^\*/, ''));
            if (!isNaN(num) && quant.length > 0) { rawValues[code] = num; }
            else { delete rawValues[code]; }   // qualitative-only row: string, NO math

            if (resultDate == null) { resultDate = rowCompleted; }
        }
        if (resultDate == null) {
            resultDate = dbDateString(channelMap.get('headerTimestamp'));
        }

        if (isQcGroup && barcode.length === 0) {
            var qcParts = [qcTest, qcLot, 'CAL'];
            var qcKeep = [];
            for (var qp = 0; qp < qcParts.length; qp++) {
                if (qcParts[qp].length > 0) { qcKeep.push(qcParts[qp]); }
            }
            barcode = validBarcode(qcKeep.join('^')) || ('CAL-' + qcTest);
            logger.info('[DimensionEXL] QC group ' + (groupIdx + 1) + ' stored under '
                + 'the QC composite barcode ' + barcode + ' (test^lot^CAL)');
        }
        bcInfo = parseTubeBarcode(barcode);

        // ---------- 3a2. tube-suffix remap (GENERIC SUFFIX round) ---------
        // The analyzer reported the BARE family code (OBX-3 'GLU') on a
        // tube whose barcode carries a MAPPED suffix -> rename it to the
        // variant the tube names (2612190016-1H + GLU -> GLU-1H). On a
        // mapped-suffix tube the sibling variants then have nothing to
        // adopt - the mislabel protection. Unmapped suffixes are stripped
        // (no remap, normal codes).
        var remapNote = remapBareByTubeSuffix(rawValues, rawStrings, rawMeta, bcInfo.suffix);
        if (remapNote !== '') {
            logger.info('[DimensionEXL] group ' + (groupIdx + 1) + ' remap: ' + remapNote
                + ' - the bare family code reported on a suffixed tube files under '
                + 'the variant the tube names (sibling variants never)');
        }

        // ------------ 3b. pre-derive computed-only codes (v4) --------------
        // A component whose functions include 'computed' but whose analyzer
        // code was NOT reported is derived here from the other raw values
        // of the SAME specimen (ErbaXL v11 M2 parity). Reported values
        // always win. Formula inputs resolve through MACHINE_CONFIG
        // component NAMES, falling back to the classic codes.
        var derivedNotes = [];
        for (var dvI = 0; dvI < MACHINE_CONFIG.components.length; dvI++) {
            var dvComp = MACHINE_CONFIG.components[dvI];
            if (!dvComp || !dvComp.code || !dvComp.functions) { continue; }
            var dvKey = String(dvComp.code).toUpperCase();
            if (rawValues[dvKey] !== undefined || rawStrings[dvKey] !== undefined) { continue; }
            for (var dvF = 0; dvF < dvComp.functions.length; dvF++) {
                var dvFn = dvComp.functions[dvF];
                if (!dvFn || dvFn.name !== 'computed') { continue; }
                var dvVal = computeDerived((dvFn.params || {}).formula,
                                           { rawValues: rawValues, rawMeta: rawMeta });
                if (dvVal !== undefined) {
                    rawValues[dvKey] = dvVal;
                    derivedNotes.push(dvKey + '=' + ((dvFn.params || {}).formula || '')
                        + ' -> ' + dvVal);
                }
                break;
            }
        }
        if (derivedNotes.length > 0) {
            logger.info('[DimensionEXL] group ' + (groupIdx + 1) + ' derived: '
                + derivedNotes.join(', '));
        }

        // ----------------------------- 4. build the mapped result rows ----
        var results = [];
        var consumed = {};

        // v4 TARGETS PATTERN: one payload row PER TARGET, each row
        // carrying BOTH ids (test_id + component_id) so Laravel binds the
        // result to the exact test + component with NO lookup. One reported
        // code fans out to EVERY target of EVERY component with that code
        // (the GLU family: one 'GLU' result -> F/R/1H/2H rows, each in its
        // component's own unit after its own functions); Laravel routes
        // rows by test_id + component_id, parks the ones not ordered.
        var targetSkips = [];

        // GENERIC SUFFIX round: fan-out state. A bare family code
        // reported on a tube that names NO variant is consumed by EVERY
        // variant component of that family (rule: no suffix = ALL of the
        // family's test_id + component_id pairs). Generic - learned from
        // the components, not family-hardcoded; suffixed tubes and
        // variant-less families unaffected.
        var bareTube = tubeNamesNoVariant(bcInfo);
        var fanoutVariants = [];       // labels for the one-line audit log
        var fanoutFamily = '';

        for (var cmpI = 0; cmpI < MACHINE_CONFIG.components.length; cmpI++) {
            var compObj = MACHINE_CONFIG.components[cmpI];
            if (!compObj || !compObj.code) { continue; }
            // a VARIANT component keys on its own variant spelling
            // (GLU-F ...); a plain component on the bare code (ALTI, CRE2)
            var rowCode = compObj.suffix ? compObj.suffix : compObj.code;
            var rawKey = String(rowCode).toUpperCase();
            var hasNum = rawValues[rawKey] !== undefined;
            var hasStr = rawStrings[rawKey] !== undefined && String(rawStrings[rawKey]).length > 0;
            // fan-out: a VARIANT component with nothing reported under its
            // own code adopts the BARE family value when the tube names no
            // variant (bare GLU on 2612190016 -> GLU-F/R/1H/2H rows); on a
            // mapped-suffix tube the remap above already moved the value to
            // the named variant, so siblings have nothing to adopt.
            if (!hasNum && !hasStr && compObj.suffix && bareTube) {
                var fam = bareCodeOf(String(compObj.suffix).toUpperCase());
                var famNum = (fam !== '') ? rawValues[fam] !== undefined : false;
                var famStr = (fam !== '' && !famNum)
                    ? (rawStrings[fam] !== undefined && String(rawStrings[fam]).length > 0)
                    : false;
                if (fam !== '' && (famNum || famStr)) {
                    rawKey = fam;                       // consume the bare value
                    hasNum = famNum;
                    hasStr = famStr;
                    if (fanoutFamily !== fam) { fanoutFamily = fam; fanoutVariants = []; }
                    if (fanoutVariants.indexOf(rowCode) < 0) { fanoutVariants.push(rowCode); }
                }
            }
            if (!hasNum && !hasStr) { continue; }        // nothing reported for it

            var tgtList = (compObj.targets != null && typeof compObj.targets.length === 'number')
                ? compObj.targets : [];
            if (tgtList.length === 0) {
                // config TODO (the shipped BUN row): NO targets pasted yet.
                // The code stays UNCONSUMED so the raw value still reaches
                // Laravel as a passthrough row - zero data loss.
                logger.warn('[DimensionEXL] MACHINE_CONFIG "' + compObj.name
                    + '" (' + rawKey + ') has NO targets - paste test_id + '
                    + 'component_id; raw value goes out as passthrough');
                continue;
            }

            var m = rawMeta[rawKey] || {};
            var formatted = hasNum
                ? applyFunctions(rawValues[rawKey], compObj.functions,
                                 { rawValues: rawValues, rawMeta: rawMeta, reportedUnit: m.unit })
                : rawStrings[rawKey];
            if (formatted === undefined || formatted === null || String(formatted).length === 0) { continue; }

            var pushedAny = false;
            for (var ti = 0; ti < tgtList.length; ti++) {
                var tgt = tgtList[ti] || {};
                var tid = (tgt.test_id == null || String(tgt.test_id).length === 0)
                    ? null : String(tgt.test_id);
                var cid = (tgt.component_id == null || String(tgt.component_id).length === 0)
                    ? null : String(tgt.component_id);
                if (tid == null && CFG.OMIT_ROWS_WITHOUT_TEST_ID !== false) {
                    targetSkips.push(rawKey + ' -> component '
                        + (cid == null ? '?' : cid)
                        + ' (test_id not pasted yet - config TODO)');
                    continue;
                }
                consumed[rawKey] = true;
                pushedAny = true;
                results.push({
                    code: rowCode,               // variant spelling (GLU-F) or bare (ALTI)
                    name: compObj.name,
                    value: String(formatted),
                    unit: compObj.unit || m.unit || '',   // v4: config unit wins (converted rows)
                    flag: m.flags || '',
                    status: m.status || '',
                    numeric: hasNum,
                    completed_at: m.completed || resultDate,
                    ref_range: m.ref || compObj.ref_range || '',
                    recheck: m.recheck || '0',
                    test_id: tid,
                    component_id: cid
                });
            }
        }
        if (targetSkips.length > 0) {
            logger.warn('[DimensionEXL] targets skipped (OMIT_ROWS_WITHOUT_TEST_ID='
                + (CFG.OMIT_ROWS_WITHOUT_TEST_ID === false ? 'false' : 'true')
                + '): ' + targetSkips.join('; '));
        }

        // fan-out audit: one line per family that fanned out
        if (fanoutVariants.length > 0) {
            logger.info('[DimensionEXL] no-suffix fan-out on tube ' + bcInfo.full + ': the bare '
                + fanoutFamily + ' value filed under EVERY taught variant ('
                + fanoutVariants.join(', ') + ') - all family test_id + component_id pairs travel');
        }

        // passthrough: reported codes no component consumed - never lose data
        var passKeys = {};
        var pk;
        for (pk in rawValues)  { if (rawValues.hasOwnProperty(pk)) { passKeys[pk] = 1; } }
        for (pk in rawStrings) { if (rawStrings.hasOwnProperty(pk)) { passKeys[pk] = 1; } }

        // honesty policy (ErbaXL v12 parity): NAME every reported code no
        // component consumed, so an unmapped analyzer application is never
        // silent - the rows still pass through with null ids and Laravel
        // heals the linkage until the component row is added.
        var passWarn = [];
        for (pk in passKeys) {
            if (passKeys.hasOwnProperty(pk) && !consumed[pk]) { passWarn.push(pk); }
        }
        if (passWarn.length > 0) {
            logger.warn('[DimensionEXL] result code(s) ' + passWarn.join(', ')
                + ' not in MACHINE_CONFIG - stored as passthrough rows (add a '
                + "component { code: '<code>' } to STEP 1 MACHINE_CONFIG)");
        }
        for (pk in passKeys) {
            if (!passKeys.hasOwnProperty(pk)) { continue; }
            if (consumed[pk]) { continue; }
            var pm = rawMeta[pk] || {};
            results.push({
                code: pk,
                name: pk,
                value: (rawStrings[pk] !== undefined && String(rawStrings[pk]).length > 0)
                       ? rawStrings[pk] : String(rawValues[pk]),
                unit: pm.unit || '',
                flag: pm.flags || '',
                status: pm.status || '',
                numeric: rawValues[pk] !== undefined,
                completed_at: pm.completed || resultDate,
                ref_range: pm.ref || '',
                recheck: pm.recheck || '0',
                test_id: null,
                component_id: null
            });
        }

        if (results.length === 0) { return null; }

        // ------------------------------------------ 5. build the payload ----
        var payload = {
            machine_id: MACHINE_CONFIG.machine_id,
            api_key: MACHINE_CONFIG.api_key,
            directional: MACHINE_CONFIG.directional,
            sample_type: MACHINE_CONFIG.sample_type,
            barcode: bcInfo.full,             // full tube barcode (base + suffix)
            barcode_base: bcInfo.base,        // without suffix
            barcode_suffix: bcInfo.suffix,    // 'F','R','1H','2H' or ''
            device_model: CFG.DEVICE_MODEL,
            date: resultDate,
            results: results
        };
        // DIMENSION additions (Laravel ignores unknown keys; ErbaXL payload
        // parity is unchanged): specimen fields from the NTE trace rows
        payload.specimen = {
            sample_type: sampleTypeText,           // 'Serum' / 'Plasma' (NTE SAMPLE_TYPE)
            priority: priorityText,                // 'Routine' / 'STAT'   (NTE PRIORITY)
            analysis_time: analysisTime || '',     // OBR-22 (YYYYMMDDHHMMSS -> DB string)
            instrument: 'Dimension',               // MSH-4 sending facility of the plugin
            qc: isQcGroup,
            qc_test: isQcGroup ? qcTest : '',
            qc_lot: isQcGroup ? qcLot : ''
        };
        if (patientId.length > 0 || patientName.length > 0) {
            payload.patient = { id: patientId, name: patientName };
        }
        if (comments.length > 0) { payload.comments = comments; }
        // no-suffix tubes embed the taught variant barcodes too - the
        // Writer link select then reaches the family worklist rows (the
        // 2612190016-F/GLU-F row completes from the bare tube's result).
        payload.barcode_candidates = barcodeCandidatesFor(bcInfo);

        return payload;
    }

    var payloads = [];
    for (var gp = 0; gp < groups.length; gp++) {
        var gpPayload = buildGroupPayload(groups[gp], gp);
        if (gpPayload != null) { payloads.push(gpPayload); }
    }

    if (payloads.length === 0) {
        channelMap.put('resultCount', 0);
        logger.warn('[DimensionEXL] RESULT message produced no payload rows - nothing stored');
    } else {
        var totalRows = 0;
        var codesJoined = [];
        for (var pr = 0; pr < payloads.length; pr++) {
            totalRows += payloads[pr].results.length;
            for (var prr = 0; prr < payloads[pr].results.length; prr++) {
                var prCode = String(payloads[pr].results[prr].code);
                if (codesJoined.indexOf(prCode) < 0) { codesJoined.push(prCode); }
            }
        }

        channelMap.put('output', JSON.stringify(payloads[0]));
        if (payloads.length > 1) { channelMap.put('outputList', JSON.stringify(payloads)); }

        channelMap.put('barcode', payloads[0].barcode);
        channelMap.put('machine_id', MACHINE_CONFIG.machine_id);
        channelMap.put('patientId', patientId);
        channelMap.put('deviceModel', CFG.DEVICE_MODEL);
        channelMap.put('date', payloads[0].date);
        channelMap.put('resultCodes', codesJoined.join(','));
        channelMap.put('resultCount', totalRows);
        channelMap.put('barcodeCandidatesJson', JSON.stringify(payloads[0].barcode_candidates));

        logger.info('[DimensionEXL] transformer completed: ' + payloads.length
            + ' specimen group(s), ' + totalRows + ' result row(s) ['
            + codesJoined.join(',') + ']'
            + (String(channelMap.get('isQc')) === 'true' ? ' [QC/calibration specimen]' : ''));
    }
}

// ==========================================================================
// NO custom response block (MaglumiX8/ErbaXL difference)
// ==========================================================================
// The bitdreamit-dimension plugin OWNS the wire: it ACKed the analyzer's
// frame at the DLC layer (checksum) and answered the Result Acceptance
// M-A BEFORE this transformer ran. There is no HL7-level reply to send -
// the Dimension wire has no HL7 response concept at all. The source
// connector's response setting is therefore left at the Mirth default
// and nothing here touches the response map.
// ==========================================================================

// optional mirror (TCP Sender destination stays OFF unless the CFG block
// in STEP 1 sets MIRROR_HOST + MIRROR_PORT)
var mirrorOnV3 = String(channelMap.get('hasResults')) === 'true'
    && CFG.MIRROR_HOST != null && String(CFG.MIRROR_HOST).length > 0
    && CFG.MIRROR_PORT > 0;
channelMap.put('mirror.send', mirrorOnV3 ? 'true' : 'false');
