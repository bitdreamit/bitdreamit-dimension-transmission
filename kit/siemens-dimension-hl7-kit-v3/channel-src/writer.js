// ==========================================================================
// DimensionEXL-hl7 - DESTINATION: lis_cache DB Writer (MariaDB default / PG)
// (v5.0 - GENERIC SUFFIX round: no logic change - the payload-embedded
//  barcode_candidates may now include the taught variant barcodes of a
//  no-suffix tube and the payload rows may be v5 fan-out rows, so the
//  per-test lock below naturally completes the family worklist rows the
//  bare tube's result files under; v4 writer mechanics kept whole)
// ==========================================================================
// JavaScript Writer destination. Executes the local-cache writes for a
// RESULT message (mode RESULTS / QC_RESULTS; QUERY messages are answered by
// the source connector's custom response and write nothing here):
//
//   0. payloads: channelMap 'outputList' (multi-specimen messages) or
//      'output' (single payload). Every payload carries its own barcode
//      + candidates (STEP 3 embeds them).
//   1. link  : SELECT the pending/processing lis_worklists rows for
//              (device_model, barcode candidates) - ONLY the rows whose
//              test_code equals a RESULTED code are completed (per-test
//              lock, ErbaXL audit H1 parity).
//   2. queue : INSERT lis_cache.lis_results with result_data = the payload
//              (per-row test_id + component_id - v4 targets pattern;
//              no top-level mapping; rows carry flag /
//              status / numeric / completed_at / ref_range / recheck),
//              synced_at = NULL, status 'completed', retry budget 5 ->
//              lis_sync_push picks it up within 15 s.
//              v1 IDEMPOTENCY (runs deeper than the ErbaXL H3 because the
//              analyzer RE-SENDS on a comm retry): run_id =
//              'DimensionEXL-<MSH-10>[-gN]' - MSH-10 is the analyzer's own
//              message control id, so the same wire message replayed into
//              Mirth lands on the SAME run_id and the INSERT is skipped.
//   3. lock  : UPDATE lis_cache.lis_worklists SET status = 'completed',
//              latest_result_id = ... + result_count + completed_at for
//              the MATCHED ids only. Rows of the sample whose tests were
//              not resulted stay pending (logged).
//
// QC / unknown-barcode results are STILL stored (worklist_id NULL; Laravel
// heals the linkage via parkUnmatched / ingestResult - nothing is lost).
//
// v1 durability: INSERT + lock run in ONE transaction (setAutoCommit false /
// commit / rollback). The destination queue is ENABLED (retryCount 0 = retry
// while queued) so a transient DB blip retries instead of erroring. MyISAM
// note: no transactions there - see the ErbaXL bundle's OPTIONAL
// upgrade-lis-cache-v11-optional.sql (same tables).
//
// SQL dialect: MARIADB (default) uses plain ? placeholders; POSTGRESQL uses
// CAST(? AS uuid) for id columns and CAST(? AS jsonb) for the payload.
// ==========================================================================

var mode = String(channelMap.get('mode') == null ? '' : channelMap.get('mode'));
var payloadJson = channelMap.get('output');
var payloadListJson = channelMap.get('outputList');

var payloads = [];
if (payloadListJson != null && String(payloadListJson).length > 0) {
    try {
        var _pl = JSON.parse(String(payloadListJson));
        if (_pl && typeof _pl.length === 'number' && _pl.length > 0) { payloads = _pl; }
    } catch (plErr) { /* fall through to the single payload */ }
}
if (payloads.length === 0 && payloadJson != null && String(payloadJson).length > 0) {
    try {
        var _p1 = JSON.parse(String(payloadJson));
        if (_p1) { payloads = [_p1]; }
    } catch (pjErr) { payloads = []; }
}

if (payloads.length === 0) {
    return 'lis_cache Writer: nothing to store (mode=' + mode + ')';
}

var deviceModel = String(channelMap.get('deviceModel') == null ? '' : channelMap.get('deviceModel'));
var machineId = String(channelMap.get('machine_id') == null ? '' : channelMap.get('machine_id'));
var rawMessage = String(channelMap.get('rawMessage') == null ? '' : channelMap.get('rawMessage'));
var mshCtrlId = String(channelMap.get('mshCtrlId') == null ? '' : channelMap.get('mshCtrlId'));
var isPg = String(channelMap.get('cfgDbFlavor')) === 'POSTGRESQL';

// deterministic run_id root - MSH-10 first (wire-level idempotency), the
// Mirth message id as fallback (old replays without a control id)
var runIdRoot = (mshCtrlId.length > 0) ? mshCtrlId : '0';
if (runIdRoot === '0') {
    try { runIdRoot = String(connectorMessage.getMessageId()); }
    catch (cmErr) { runIdRoot = String(Date.now()); }
}

function bareOf(c) {
    var v = String(c == null ? '' : c).toUpperCase();
    var dash = v.indexOf('-');
    return (dash > 0) ? v.substring(0, dash) : v;
}

var dbConn = null;
var committed = false;
try {
    var _drv = java.lang.Class.forName(String(channelMap.get('cfgDbDriver'))).getDeclaredConstructor().newInstance();
    var _props = new java.util.Properties();
    _props.setProperty('user', String(channelMap.get('cfgDbUser')));
    _props.setProperty('password', String(channelMap.get('cfgDbPass')));
    dbConn = _drv.connect(String(channelMap.get('cfgDbUrl')), _props);
    if (dbConn == null) {
        throw 'JDBC driver ' + channelMap.get('cfgDbDriver') + ' rejected URL ' + channelMap.get('cfgDbUrl');
    }

    try { dbConn.setAutoCommit(false); } catch (acErr) { /* keep autocommit */ }

    var totalStored = 0, totalLocked = 0, totalSkipped = 0;
    var storeSummary = [];

    for (var pi = 0; pi < payloads.length; pi++) {
        var payload = payloads[pi];
        var pBarcode = String(payload.barcode == null ? '' : payload.barcode);

        var candidates = [pBarcode];
        if (payload.barcode_candidates && typeof payload.barcode_candidates.length === 'number'
                && payload.barcode_candidates.length > 0) {
            candidates = [];
            for (var c1 = 0; c1 < payload.barcode_candidates.length; c1++) {
                var cv = String(payload.barcode_candidates[c1] == null ? '' : payload.barcode_candidates[c1]);
                if (cv.length > 0 && candidates.indexOf(cv) < 0) { candidates.push(cv); }
            }
        }

        var ph = [];
        for (var phI = 0; phI < candidates.length; phI++) { ph.push('?'); }

        // 1. link (per-test lock): fetch ALL pending/processing rows under
        //    the candidates, keep the ones whose test_code matches a
        //    RESULTED code (direct match; MAGLUMI has no bare/variant
        //    families, but bareOf keeps the ErbaXL behavior for custom
        //    hyphenated codes like TG-Ab)
        var want = {};
        for (var wr = 0; wr < payload.results.length; wr++) {
            var rcode = String(payload.results[wr].code == null ? '' : payload.results[wr].code).toUpperCase();
            want[rcode] = 1;
            want[bareOf(rcode)] = 1;
        }
        var ps1 = dbConn.prepareStatement('SELECT id, test_code FROM lis_cache.lis_worklists'
            + ' WHERE device_model = ? AND barcode IN (' + ph.join(',') + ')'
            + " AND status IN ('pending','processing') ORDER BY created_at");
        ps1.setString(1, deviceModel);
        for (var li = 0; li < candidates.length; li++) { ps1.setString(li + 2, candidates[li]); }
        var rs1 = ps1.executeQuery();
        var matchedIds = [];
        var pendingCount = 0;
        while (rs1.next()) {
            pendingCount++;
            var wid = String(rs1.getObject('id'));
            var wtc = String(rs1.getString('test_code') == null ? '' : rs1.getString('test_code')).toUpperCase();
            if (want[wtc] === 1) { matchedIds.push(wid); }
        }
        rs1.close();
        ps1.close();
        var worklistId = matchedIds.length > 0 ? matchedIds[0] : null;

        // 2. queue the result for lis_sync_push - ALWAYS, even when no
        //    worklist matched (QC / random recheck / unlinked tube).
        //    Idempotent by run_id: a replayed message skips the INSERT.
        var runId = 'DimensionEXL-' + runIdRoot + (payloads.length > 1 ? '-g' + (pi + 1) : '');
        var resultId = null;
        var psChk = dbConn.prepareStatement('SELECT id FROM lis_cache.lis_results WHERE run_id = ? LIMIT 1');
        psChk.setString(1, runId);
        var rsChk = psChk.executeQuery();
        if (rsChk.next()) { resultId = String(rsChk.getObject('id')); }
        rsChk.close();
        psChk.close();

        var inserted = true;
        if (resultId != null) {
            inserted = false;
            totalSkipped++;
            logger.info('[DimensionEXL] replay: lis_results row for run_id ' + runId
                + ' already exists (id ' + resultId + ') - INSERT skipped (idempotent)');
        } else {
            resultId = UUIDGenerator.getUUID();
            var codes = [];
            for (var cr = 0; cr < payload.results.length; cr++) {
                if (codes.indexOf(String(payload.results[cr].code)) < 0) { codes.push(String(payload.results[cr].code)); }
            }
            var codesJoined = codes.join(',');
            var insertSql;
            if (isPg) {
                insertSql = 'INSERT INTO lis_cache.lis_results'
                    + ' (id, worklist_id, machine_id, device_model, barcode, test_code, run_id,'
                    + '  result_data, raw_message, status, retry_count, max_retries)'
                    + " VALUES (CAST(? AS uuid), CAST(? AS uuid), ?, ?, ?, ?, ?, CAST(? AS jsonb), ?, 'completed', ?, ?)";
            } else {
                insertSql = 'INSERT INTO lis_cache.lis_results'
                    + ' (id, worklist_id, machine_id, device_model, barcode, test_code, run_id,'
                    + '  result_data, raw_message, status, retry_count, max_retries)'
                    + " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed', ?, ?)";
            }
            var ps2 = dbConn.prepareStatement(insertSql);
            ps2.setString(1, resultId);
            ps2.setString(2, worklistId);
            ps2.setString(3, machineId);
            ps2.setString(4, deviceModel);
            ps2.setString(5, pBarcode);
            ps2.setString(6, (codesJoined.length > 0 ? codesJoined.substring(0, 50) : null));
            ps2.setString(7, runId);
            ps2.setString(8, JSON.stringify(payload));
            ps2.setString(9, rawMessage);
            ps2.setInt(10, 0);
            ps2.setInt(11, 5);
            ps2.executeUpdate();
            ps2.close();
            totalStored++;
        }

        // 3. local lock (per-test): complete ONLY the matched rows
        var updated = 0;
        if (matchedIds.length > 0) {
            var phIds = [];
            for (var mi = 0; mi < matchedIds.length; mi++) { phIds.push(isPg ? 'CAST(? AS uuid)' : '?'); }
            var ps3 = dbConn.prepareStatement('UPDATE lis_cache.lis_worklists'
                + " SET status = 'completed', latest_result_id = "
                + (isPg ? 'CAST(? AS uuid)' : '?')
                + ', result_count = result_count + 1, completed_at = NOW(), updated_at = NOW()'
                + ' WHERE id IN (' + phIds.join(',') + ')');
            ps3.setString(1, resultId);
            for (var mi2 = 0; mi2 < matchedIds.length; mi2++) { ps3.setString(mi2 + 2, matchedIds[mi2]); }
            updated = ps3.executeUpdate();
            ps3.close();
            if (pendingCount > matchedIds.length) {
                logger.warn('[DimensionEXL] sample ' + pBarcode + ': '
                    + (pendingCount - matchedIds.length) + ' pending worklist row(s) NOT completed'
                    + ' - their tests were not in this result (per-test lock);'
                    + ' they stay pending and servable');
            }
        } else {
            logger.info('[DimensionEXL] no matching pending worklist row for ' + pBarcode
                + ' (candidates: ' + candidates.join(',') + ') - stored as QC / '
                + 'unlinked result (worklist_id NULL); Laravel heals the linkage');
        }
        totalLocked += updated;
        storeSummary.push(pBarcode + (inserted ? '' : ' (replay)'));
    }

    dbConn.commit();
    committed = true;

    logger.info('[DimensionEXL] lis_cache(' + (isPg ? 'POSTGRESQL' : 'MARIADB') + '): stored '
        + totalStored + ' result payload(s)' + (totalSkipped > 0 ? ', ' + totalSkipped + ' replay-skip(s)' : '')
        + ' for ' + storeSummary.join(', ') + ' (worklist rows completed: ' + totalLocked + ')');

    return 'lis_cache Writer: stored ' + totalStored + ' result payload(s) ['
        + storeSummary.join(', ') + '], worklist rows completed: ' + totalLocked
        + (totalSkipped > 0 ? ', ' + totalSkipped + ' replay-skip(s) (idempotent run_id)' : '');

} catch (dbErr) {
    if (dbConn != null && !committed) {
        try { dbConn.rollback(); } catch (rbErr) { }
    }
    logger.error('[DimensionEXL] lis_cache write failed for ' + (payloads.length > 0 ? String(payloads[0].barcode) : '?')
        + ': ' + (dbErr.message ? dbErr.message : dbErr));
    throw dbErr;
} finally {
    if (dbConn != null) {
        try { dbConn.setAutoCommit(true); } catch (acErr2) { }
        try { dbConn.close(); } catch (closeErr2) { }
    }
}