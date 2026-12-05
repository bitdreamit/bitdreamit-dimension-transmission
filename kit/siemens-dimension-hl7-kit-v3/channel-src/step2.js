// ==========================================================================
// DimensionEXL-hl7 - STEP 2: order download via DimensionOrderRegistry
// (v2.0 - GENERIC SUFFIX round: a no-suffix tube pushes the bare rows PLUS
//  every row stored under a taught variant barcode - the WHOLE family; a
//  mapped-suffix tube isolates its variant; the download gate skips codes
//  with no MACHINE_CONFIG application)
// ==========================================================================
// This is THE structural difference from the MaglumiX8/ErbaXL channels:
// the plugin owns the wire, so the channel does NOT build an HL7 answer.
// The bidirectional flow (PN D00396 + bitdreamit-dimension v2.2.0):
//
//   1. the operator scans the tube -> the instrument sends I <barcode>
//      (converted by the plugin to QRY^A19, barcode in PID-3.1 / QRD-8);
//   2. THIS step reads lis_cache.lis_worklists for the barcode candidates,
//      applies the serve cascade + download gate, and pushes the order
//      INTO DimensionOrderRegistry.pushOrder(key, sampleId, patient,
//      type, priority, tests) - the JVM-wide queue the plugin polls;
//   3. the plugin answers the instrument's NEXT poll with the D frame
//      (ADD sample request). Post-download the instrument's poll cycle
//      is 1 s (manual p.1-24), so the answer goes out within seconds;
//   4. the instrument stores the order -> M-A (converted ACK^D01 /
//      MSA|AA). THIS step calls confirmLastDownload and flips the served
//      worklist rows to 'processing' (awaiting results);
//      M-R (MSA|AE|<id>|<reason> + ERR text) -> rejectLastDownload: the
//      registry order is requeued, the rows stay pending, the reason is
//      logged loudly (usually an unmapped test name = fix the LIS order).
//
// Why a registry instead of an inline SQL answer: the instrument's ACK
// budget is 1000 ms and the poll dialogue is fixed-length - a live SQL
// query inside that window cannot be guaranteed; the pre-push design
// (feeder channel / this step) keeps the wire timing unbreakable. This
// is the same architecture as dimension_order_feeder.js (status='NEW'
// scan), reached here ALSO from the analyzer's own query.
//
// The status is NOT changed at push time: the rows are completed by the
// 'lis_cache DB Writer' destination when the ORU^R01 result arrives.
// ==========================================================================

// The registry handle. In Mirth this resolves through the plugin's server
// jar; the offline harness injects a stub with the same 4 methods.
var Reg = Packages.com.bitdreamit.connect.plugins.transmission.dimension.server
              .DimensionOrderRegistry;

// ------------------------------- 1. QUERY: push served rows into the registry
if (String(channelMap.get('hasQuery')) === 'true') {

    var serveOrders = String(channelMap.get('serveOrders')) === 'true';
    if (!serveOrders) {
        // serve_orders=false: never download orders. The plugin answers the
        // instrument's poll with N (No Request) on its own - nothing to do.
        logger.info('[DimensionEXL] QRY received but serve_orders=false - '
            + 'no registry push, the plugin answers N (analyzer keeps manual entry)');
        channelMap.put('queryServed', 0);
        channelMap.put('registryPushed', 'false');
    } else {

    var q = JSON.parse(String(channelMap.get('queryJson')));
    var bcQuery = validBarcode(q.barcode);
    var dbConn = null;

    try {
        if (bcQuery.length === 0) {
            logger.warn('[DimensionEXL] QRY without a usable barcode (raw '
                + q.barcode + ') - no registry push; the plugin answers N');
            channelMap.put('queryServed', 0);
            channelMap.put('registryPushed', 'false');
        } else {
            var _drv = java.lang.Class.forName(String(CFG.DB_DRIVER)).getDeclaredConstructor().newInstance();
            var _props = new java.util.Properties();
            _props.setProperty('user', String(CFG.DB_USER));
            _props.setProperty('password', String(CFG.DB_PASS));
            dbConn = _drv.connect(String(CFG.DB_URL), _props);
            if (dbConn == null) {
                throw 'JDBC driver ' + CFG.DB_DRIVER + ' rejected URL ' + CFG.DB_URL;
            }

            // GENERIC SUFFIX round: the lookup candidates gain the taught
            // variant barcodes of a NO-SUFFIX tube (2612190016-F/-R/-1H/-2H)
            // - the no-suffix tube targets the WHOLE family, so rows stored
            // under variant barcodes are fetched too (rule base+variants).
            var bcInfo = parseTubeBarcode(bcQuery);
            var candidates = barcodeCandidatesFor(bcInfo);
            var ph = [];
            for (var phI = 0; phI < candidates.length; phI++) { ph.push('?'); }

            var sql = 'SELECT barcode, patient_id, patient_name, sample_type,'
                    + ' priority, test_code'
                    + ' FROM lis_cache.lis_worklists WHERE barcode IN (' + ph.join(',') + ')'
                    + " AND status IN ('pending','processing')";
            if (CFG.MATCH_DEVICE_MODEL) { sql += ' AND device_model = ?'; }
            sql += ' ORDER BY created_at ASC';

            var ps = dbConn.prepareStatement(sql);
            for (var ci = 0; ci < candidates.length; ci++) { ps.setString(ci + 1, candidates[ci]); }
            if (CFG.MATCH_DEVICE_MODEL) { ps.setString(candidates.length + 1, String(CFG.DEVICE_MODEL)); }
            var rs = ps.executeQuery();

            var rowsHere = [];
            while (rs.next()) {
                rowsHere.push({
                    barcode:     rs.getString('barcode'),
                    patientId:   rs.getString('patient_id'),
                    patientName: rs.getString('patient_name'),
                    sampleType:  rs.getString('sample_type'),
                    priority:    rs.getString('priority'),
                    testCode:    rs.getString('test_code')
                });
            }
            rs.close();
            ps.close();

            if (rowsHere.length === 0) {
                logger.info('[DimensionEXL] QRY ' + bcQuery + ': no pending '
                    + 'worklist row (rule=no-match; device_model=' + CFG.DEVICE_MODEL
                    + ') - no registry push; the plugin answers N, analyzer '
                    + 'keeps manual entry');
                channelMap.put('queryServed', 0);
                channelMap.put('registryPushed', 'false');
                channelMap.put('serveRule', 'no-match');
            } else {
                // GENERIC SUFFIX serve cascade (ErbaXL v15 parity):
                //   mapped-suffix tube (2612190016-1H) -> ONLY the variant it
                //       names (+ other families; sibling variants never),
                //       rule 'exact' / 'base+suffix'
                //   no-suffix tube (2612190016) -> the WHOLE family: bare
                //       rows PLUS every taught variant-barcode row, rule
                //       'base+variants'
                //   unmapped suffix (-X) -> stripped, served like the bare
                //       base, rule 'suffix-unmapped-base'
                var sel = selectServeRows(rowsHere, bcInfo);
                var servedRows = [];
                var gateSkipped = [];
                if (sel.rows.length > 0) {
                    // download gate: a worklist code that resolves to NO
                    // MACHINE_CONFIG component, or to a computed-only row
                    // (channel null), is skipped with a warning - the
                    // instrument never receives a test name it has no
                    // application for (that would come back as M-R reason 5).
                    for (var gr = 0; gr < sel.rows.length; gr++) {
                        var gtc = String(sel.rows[gr].testCode == null ? ''
                                    : sel.rows[gr].testCode).trim().toUpperCase();
                        var gComp = componentForTestCode(gtc);
                        if (gComp == null) { gateSkipped.push(gtc + ' (unknown code)'); continue; }
                        if (gComp.channel === null) { gateSkipped.push(gtc + ' (computed-only)'); continue; }
                        servedRows.push(sel.rows[gr]);
                    }
                    if (gateSkipped.length > 0) {
                        logger.warn('[DimensionEXL] QRY ' + bcQuery
                            + ': worklist code(s) ' + gateSkipped.join(', ')
                            + ' not downloadable (no MACHINE_CONFIG application / '
                            + 'computed-only) - skipped with the rest pushed');
                    }
                }

                if (sel.rows.length === 0 || servedRows.length === 0) {
                    logger.info('[DimensionEXL] QRY ' + bcQuery + ': nothing pushed '
                        + '(rule=' + sel.rule + '; device_model=' + CFG.DEVICE_MODEL
                        + ') - the plugin answers N, analyzer keeps manual entry');
                    channelMap.put('queryServed', 0);
                    channelMap.put('registryPushed', 'false');
                    channelMap.put('serveRule', sel.rule);
                } else {
                    // ---- build + push the registry order ----
                    // Instrument fields (Table 1-12 limits): sample id 12,
                    // patient 27. Tests = the INSTRUMENT spellings of the
                    // served codes (component.code, uppercase, deduped).
                    var patientName = '';
                    var typeCode = CFG.DEFAULT_SAMPLE_TYPE_CODE;
                    var priorityCode = CFG.DEFAULT_PRIORITY_CODE;
                    var instrumentTests = [];
                    var instrumentTestUpper = [];
                    for (var r = 0; r < servedRows.length; r++) {
                        var row = servedRows[r];
                        if (patientName.length === 0) {
                            patientName = String(row.patientName == null ? '' : row.patientName);
                            if (patientName.length > CFG.MAX_PATIENT_LENGTH) {
                                patientName = patientName.substring(0, CFG.MAX_PATIENT_LENGTH);
                            }
                            typeCode = sampleTypeCodeOf(row.sampleType);
                            priorityCode = priorityCodeOf(row.priority);
                        }
                        var tcRaw = String(row.testCode == null ? '' : row.testCode).trim();
                        var comp0 = componentForTestCode(tcRaw.toUpperCase());
                        var instName = comp0 != null
                            ? String(comp0.code).toUpperCase()
                            : tcRaw.toUpperCase();
                        if (instName.length > 0 && instrumentTestUpper.indexOf(instName) < 0) {
                            instrumentTestUpper.push(instName);
                            instrumentTests.push(instName);
                        }
                    }

                    if (instrumentTests.length === 0) {
                        logger.warn('[DimensionEXL] QRY ' + bcQuery + ': rows found '
                            + 'but no instrument-mapped test left after the gate - '
                            + 'no registry push');
                        channelMap.put('queryServed', 0);
                        channelMap.put('registryPushed', 'false');
                        channelMap.put('serveRule', sel.rule);
                    } else {
                        // the registry keys the order by the SAMPLE ID the
                        // instrument reports back on M-A and the R frame -
                        // the FULL tube barcode (base + suffix) so the result
                        // files under the exact tube. Length guard: the
                        // Sample # field is 12 chars - longer barcodes are
                        // truncated with a loud warning (M-R reason 5 risk).
                        var sampleId = bcInfo.full;
                        if (sampleId.length > CFG.MAX_SAMPLE_ID_LENGTH) {
                            logger.warn('[DimensionEXL] QRY ' + bcQuery + ': sample id '
                                + sampleId.length + ' chars exceeds the PN D00396 '
                                + 'Sample # limit of ' + CFG.MAX_SAMPLE_ID_LENGTH
                                + ' - truncating to ' + sampleId.substring(0, CFG.MAX_SAMPLE_ID_LENGTH));
                            sampleId = sampleId.substring(0, CFG.MAX_SAMPLE_ID_LENGTH);
                        }
                        var order = Reg.pushOrder(String(CFG.REGISTRY_KEY), sampleId,
                            patientName, typeCode, priorityCode, instrumentTests.join(','));

                        channelMap.put('queryServed', instrumentTests.length);
                        channelMap.put('registryPushed', 'true');
                        channelMap.put('serveRule', sel.rule);
                        channelMap.put('servedTests', instrumentTests.join(','));
                        channelMap.put('servedPatient', patientName);
                        channelMap.put('servedTypeCode', typeCode);
                        channelMap.put('servedPriorityCode', priorityCode);
                        channelMap.put('servedSampleId', sampleId);
                        logger.info('[DimensionEXL] QRY ' + bcQuery + ': pushed order '
                            + sampleId + ' tests [' + instrumentTests.join(',')
                            + '] rule=' + sel.rule + '; prio=' + priorityCode
                            + ' type=' + typeCode + ' patient=' + patientName
                            + ' -> registry key ' + CFG.REGISTRY_KEY
                            + ' (the plugin serves it on the instrument\'s next poll)');
                    }
                }
            }
        }
    } catch (dbErr) {
        // anti-hang: no registry push on DB failure - the plugin answers N
        channelMap.put('queryServed', 0);
        channelMap.put('registryPushed', 'false');
        logger.error('[DimensionEXL] DB error reading worklists for the query, '
            + 'no order pushed (plugin answers N): '
            + (dbErr.message ? dbErr.message : dbErr));
    } finally {
        if (dbConn != null) { try { dbConn.close(); } catch (closeErr) { } }
    }

    } // serveOrders
}

// ------------------- 2. DOWNLOAD_ACK: confirm / reject the registry order
if (String(channelMap.get('hasDownloadAck')) === 'true') {

    var ack = JSON.parse(String(channelMap.get('downloadAckJson')));
    var key = String(CFG.REGISTRY_KEY);

    if (ack.status === 'AA') {
        // instrument ACCEPTED the download (M-A, Table 1-16) - confirm the
        // in-flight registry order and flip the served rows to 'processing'
        // (awaiting the result; the Writer completes them).
        try { Reg.confirmLastDownload(key); } catch (regErr) {
            logger.warn('[DimensionEXL] registry confirm failed (order may have '
                + 'been pushed by the feeder): ' + (regErr.message ? regErr.message : regErr));
        }
        channelMap.put('downloadAccepted', ack.sampleId);
        var dbConn2 = null;
        try {
            var _drv2 = java.lang.Class.forName(String(CFG.DB_DRIVER)).getDeclaredConstructor().newInstance();
            var _props2 = new java.util.Properties();
            _props2.setProperty('user', String(CFG.DB_USER));
            _props2.setProperty('password', String(CFG.DB_PASS));
            dbConn2 = _drv2.connect(String(CFG.DB_URL), _props2);
            if (dbConn2 == null) {
                throw 'JDBC driver ' + CFG.DB_DRIVER + ' rejected URL ' + CFG.DB_URL;
            }
            var psUpd = dbConn2.prepareStatement(
                'UPDATE lis_cache.lis_worklists SET status = ?'
                + ' WHERE device_model = ? AND barcode IN (?, ?)'
                + " AND status IN ('pending','processing')");
            psUpd.setString(1, 'processing');
            psUpd.setString(2, String(CFG.DEVICE_MODEL));
            var bcA = parseTubeBarcode(validBarcode(ack.sampleId));
            psUpd.setString(3, bcA.full);
            psUpd.setString(4, bcA.base);
            var nUpd = psUpd.executeUpdate();
            psUpd.close();
            logger.info('[DimensionEXL] M-A accepted ' + ack.sampleId
                + ' - registry confirmed, ' + nUpd + ' worklist row(s) -> processing');
        } catch (dbErr2) {
            logger.error('[DimensionEXL] M-A DB update failed (registry state is '
                + 'already correct, rows stay pending): '
                + (dbErr2.message ? dbErr2.message : dbErr2));
        } finally {
            if (dbConn2 != null) { try { dbConn2.close(); } catch (closeErr2) { } }
        }
    } else if (ack.status === 'AE') {
        // instrument REJECTED the download (M-R, Table 1-17) - the registry
        // order goes back to the queue (retry on a later poll after the LIS
        // fixes the order); the worklist rows stay pending.
        var why = (ack.errText.length > 0 ? ack.errText
                  : (ack.reason.length > 0 ? 'Reason ' + ack.reason : 'unknown'));
        try { Reg.rejectLastDownload(key, ack.reason); } catch (regErr2) {
            logger.warn('[DimensionEXL] registry reject failed: '
                + (regErr2.message ? regErr2.message : regErr2));
        }
        channelMap.put('downloadRejected', ack.sampleId);
        channelMap.put('downloadRejectReason', ack.reason);
        logger.warn('[DimensionEXL] M-R rejected ' + ack.sampleId + ' (' + why
            + ') - order requeued for retry; worklist rows stay pending; '
            + 'typical cause: a test name the instrument has no application '
            + 'for - fix the LIS order (uppercase instrument mnemonics)');
    } else {
        logger.info('[DimensionEXL] ACK^D01 with MSA-1 ' + ack.status
            + ' - logged only');
    }
}
