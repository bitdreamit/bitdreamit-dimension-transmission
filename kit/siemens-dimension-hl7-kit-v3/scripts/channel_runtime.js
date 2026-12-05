'use strict';
/*
 * channel_runtime.js - run the DimensionEXL-wl-tcp-menual-v1 channel
 * JavaScript offline (port of the ErbaXL v15 / MaglumiX8 v5 runtime).
 *
 * Reproduces the Mirth 4.5.2 execution model closely enough for tests:
 *   - STEP 1 + STEP 2 + STEP 3 run in ONE shared function scope (Mirth runs
 *     the transformer steps in a single scope per message), with channelMap /
 *     globalChannelMap / logger / connectorMessage / Packages shims,
 *   - the lis_cache Writer runs in its OWN scope (Mirth destinations have
 *     their own scope) and reads everything through the channel map,
 *   - java.* JDBC is faked with an in-memory lis_cache implementing exactly
 *     the statements the channel uses (2 selects, 1 status update, 1
 *     replay-check select, 1 insert, 1 lock update),
 *   - Packages.com.bitdreamit...DimensionOrderRegistry is faked and every
 *     call is recorded (pushOrder / pushDelete / confirmLastDownload /
 *     rejectLastDownload / requeueOrder / queueSize).
 */
const fs = require("fs");
const path = require("path");

const SRC_DIR = path.join(__dirname, "..", "channel-src");
const DEMO = require("./demo_db.js");

function loadSource(name) {
  return fs.readFileSync(path.join(SRC_DIR, name), "utf8");
}

/* ------------------------------------------------------------------ fake DB */
function makeDb() {
  return {
    worklists: DEMO.WORKLISTS.map((r) => Object.assign({}, r)),
    results: DEMO.RESULTS.map((r) => Object.assign({}, r)),
    inserts: [],
    updates: [],
    committed: false,
    rolledBack: false,
    autoCommit: true,
    registry: {
      pushed: [],       // { key, sampleId, patient, type, priority, tests }
      deleted: [],
      confirmed: 0,
      rejected: [],     // { key, reason }
    },
  };
}

function statusOk(row) {
  return row.status === "pending" || row.status === "processing";
}

class FakeResultSet {
  constructor(rows) { this.rows = rows; this.i = 0; }
  next() { return this.i < this.rows.length ? (this.i++, true) : false; }
  get(col) { const v = this.rows[this.i - 1][col]; return v == null ? null : String(v); }
  getString(col) { return this.get(col); }
  getObject(col) { return this.get(col); }
  close() {}
}

class FakePreparedStatement {
  constructor(db, sql) { this.db = db; this.sql = sql.replace(/\s+/g, " ").trim(); this.params = []; }
  setString(i, v) { this.params[i - 1] = v; }
  setInt(i, v) { this.params[i - 1] = v; }
  executeQuery() { return new FakeResultSet(this.select()); }
  executeUpdate() { return this.update(); }
  close() {}

  select() {
    const s = this.sql, p = this.params;
    if (s.startsWith("SELECT barcode, patient_id, patient_name, sample_type")) {
      // STEP 2 serve select: WHERE barcode IN (...) AND status IN (...)
      // [AND device_model = ?] ORDER BY created_at ASC
      const hasDev = s.includes("AND device_model = ?");
      const dev = hasDev ? p[p.length - 1] : null;
      const cands = hasDev ? p.slice(0, -1) : p;
      const rows = this.db.worklists.filter((r) =>
        cands.includes(r.barcode) && statusOk(r)
        && (!hasDev || r.device_model === dev));
      return rows.map((r) => ({
        barcode: r.barcode, patient_id: r.patient_id, patient_name: r.patient_name,
        sample_type: r.sample_type, priority: r.priority, test_code: r.test_code,
      }));
    }
    if (s.startsWith("SELECT id, test_code FROM lis_cache.lis_worklists")) {
      // Writer link select: WHERE device_model = ? AND barcode IN (...) AND status IN (...)
      const dev = p[0], cands = p.slice(1);
      const rows = this.db.worklists.filter(
        (r) => r.device_model === dev && cands.includes(r.barcode) && statusOk(r));
      return rows.map((r) => ({ id: r.id, test_code: r.test_code }));
    }
    if (s.startsWith("SELECT id FROM lis_cache.lis_results WHERE run_id")) {
      const rows = this.db.results.filter((r) => r.run_id === p[0]).slice(0, 1);
      return rows.map((r) => ({ id: r.id }));
    }
    throw new Error("fake JDBC: unsupported SELECT: " + s);
  }

  update() {
    const s = this.sql, p = this.params;
    if (s.startsWith("INSERT INTO lis_cache.lis_results")) {
      const [id, worklistId, machineId, deviceModel, barcode, testCode, runId,
        resultData, rawMessage, retry, maxRetries] = p;
      if (this.db.results.some((r) => r.id === id)) { return 0; }
      this.db.results.push({
        id, worklist_id: worklistId, machine_id: machineId, device_model: deviceModel,
        barcode, test_code: testCode, run_id: runId, result_data: resultData,
        raw_message: rawMessage, status: "completed", retry_count: retry,
        max_retries: maxRetries, synced_at: null,
      });
      this.db.inserts.push({ id, worklist_id: worklistId, barcode, run_id: runId });
      return 1;
    }
    if (s.startsWith("UPDATE lis_cache.lis_worklists SET status = ?")) {
      // STEP 2 M-A confirm: SET status = ? WHERE device_model = ? AND
      // barcode IN (?, ?) AND status IN ('pending','processing')
      const [newStatus, dev, bcFull, bcBase] = p;
      let n = 0;
      for (const r of this.db.worklists) {
        if (r.device_model === dev && (r.barcode === bcFull || r.barcode === bcBase)
            && statusOk(r)) {
          r.status = newStatus;
          n++;
        }
      }
      this.db.updates.push({ kind: "ma-confirm", newStatus, bcFull, bcBase, n });
      return n;
    }
    if (s.startsWith("UPDATE lis_cache.lis_worklists")) {
      // Writer lock: SET status='completed', latest_result_id = ?, result_count+1 ...
      const resultId = p[0], ids = p.slice(1);
      let n = 0;
      for (const r of this.db.worklists) {
        if (ids.includes(r.id)) {
          r.status = "completed";
          r.latest_result_id = resultId;
          r.result_count = (r.result_count || 0) + 1;
          r.completed_at = "NOW()";
          n++;
        }
      }
      this.db.updates.push({ kind: "writer-lock", resultId, ids, n });
      return n;
    }
    throw new Error("fake JDBC: unsupported UPDATE/INSERT: " + s);
  }
}

function makeJava(db, failConnect) {
  const conn = {
    db,
    prepareStatement(sql) { return new FakePreparedStatement(db, sql); },
    setAutoCommit(v) { db.autoCommit = v; },
    commit() { db.committed = true; },
    rollback() { db.rolledBack = true; },
    close() {},
  };
  const driver = {
    connect(url) {
      if (failConnect) { throw new Error("fake JDBC: connect refused (" + url + ")"); }
      return conn;
    },
  };
  return {
    lang: { Class: { forName: () => ({ getDeclaredConstructor: () => ({ newInstance: () => driver }) }) } },
    util: { Properties: class { setProperty(k, v) { this[k] = v; } } },
    text: {},
  };
}

let uuidCounter = 1000;
const UUIDGenerator = {
  getUUID() {
    const n = String(uuidCounter++).padStart(12, "0");
    return "6d1a7e7e-0000-4000-8000-" + n;
  },
};

/* ------------------------------------------- fake DimensionOrderRegistry */
function makeRegistry(db) {
  const Reg = {
    pushOrder(key, sampleId, patient, type, priority, tests) {
      const rec = { key, sampleId, patient, type, priority, tests: String(tests).split(",") };
      db.registry.pushed.push(rec);
      return { sampleId, patient, type, priority, tests: rec.tests.slice() };
    },
    pushDelete(key, sampleId, patient, type, priority, tests) {
      db.registry.deleted.push({ key, sampleId, patient, type, priority, tests: String(tests).split(",") });
      return { sampleId };
    },
    confirmLastDownload(key) { db.registry.confirmed += 1; return { sampleId: "last" }; },
    rejectLastDownload(key, reason) { db.registry.rejected.push({ key, reason }); return { sampleId: "last" }; },
    requeueOrder(key, order) { return order; },
    queueSize(key) { return db.registry.pushed.length; },
  };
  return {
    com: {
      bitdreamit: {
        connect: {
          plugins: {
            transmission: {
              dimension: {
                server: { DimensionOrderRegistry: Reg },
              },
            },
          },
        },
      },
    },
  };
}

/* ------------------------------------------------------------------ shims */
function makeMapLike() {
  const store = new Map();
  return {
    get(k) { return store.has(k) ? store.get(k) : null; },
    put(k, v) { store.set(k, v); },
    _store: store,
  };
}

function makeLogger(sink) {
  return {
    info: (m) => sink.push("INFO " + m),
    warn: (m) => sink.push("WARN " + m),
    error: (m) => sink.push("ERROR " + m),
  };
}

/* ------------------------------------------------------------ the runtime */
/*
 * run(rawText, opts) -> {
 *   mode, channelMap, logs, writerLogs, writerReturn, db, registry
 * }
 * opts: { messageId, patchStep1(src)->src, failDb, sharedDb }
 */
function run(rawText, opts) {
  opts = opts || {};
  const db = opts.sharedDb || makeDb();   // sharedDb: keep state across runs (replay tests)
  const logs = [];
  const writerLogs = [];
  const channelMap = makeMapLike();
  const globalChannelMap = makeMapLike();
  const messageId = String(opts.messageId || "5001");

  const step1 = opts.patchStep1 ? opts.patchStep1(loadSource("step1.js")) : loadSource("step1.js");
  const transformerSrc = step1 + "\n\n;/*---- step2 ----*/\n" + loadSource("step2.js")
    + "\n\n;/*---- step3 ----*/\n" + loadSource("step3.js");

  const transformer = new Function(
    "channelMap", "globalChannelMap", "logger", "connectorMessage", "java", "Packages",
    transformerSrc);
  transformer(
    channelMap, globalChannelMap, makeLogger(logs),
    { getRawData: () => rawText },
    makeJava(db, !!opts.failDb),
    makeRegistry(db));

  let writerReturn = null;
  if (String(channelMap.get("hasResults")) === "true") {
    const writer = new Function(
      "channelMap", "logger", "connectorMessage", "java", "UUIDGenerator",
      loadSource("writer.js"));
    writerReturn = writer(
      channelMap, makeLogger(writerLogs),
      { getMessageId: () => messageId },
      makeJava(db, false),
      UUIDGenerator);
  }

  return {
    mode: channelMap.get("mode"),
    channelMap,
    logs,
    writerLogs,
    writerReturn,
    db,
    registry: db.registry,
  };
}

/* Build a raw HL7 ER7 message text (segments joined with CR) from parts. */
function msgOf(parts) {
  return parts.join("\r");
}

/* ------------------------- Dimension message builders (plugin shapes) --- */

function mshOf(msgType, ctrlId, ts) {
  const t = ts || "20251111";
  return "MSH|^~\\&|DimensionEXL|Dimension|LIS|LIS|" + t + "||" + msgType
    + "|" + ctrlId + "|P|2.5.1";
}

function obrOf(usid, ts) {
  // plugin shape: OBR|1|||<usid> + 17 empty fields (5..21) + OBR-22 = ts
  let s = "OBR|1|||" + usid;
  for (let i = 5; i <= 21; i++) { s += "|"; }
  s += "|" + (ts || "20251111102919");
  return s;
}

function obxOf(setId, type, code, subId, value, unit, date) {
  // plugin shape: OBX|setId|type|code^^LN:code|subId|value|unit|||||F|||date8
  return "OBX|" + setId + "|" + type + "|" + code + "^^LN:" + code + "|"
    + subId + "|" + value + "|" + (unit || "") + "|||||F|||" + (date || "20251111");
}

/* query message - the plugin's QRY^A19 (I frame conversion): barcode in
 * PID-3.1 AND QRD-8 */
function queryMsg(barcode, ts) {
  return msgOf([
    mshOf("QRY^A19", "DIMQ" + barcode + "1", ts || "20251111"),
    "PID|||" + barcode + "|||",
    "QRD|" + (ts || "20251111") + "093000|R|S|DIM" + barcode + "|I|||" + barcode,
  ]);
}

/* results message - the plugin's ORU^R01 (R frame conversion): barcode in
 * OBR-4.1, one OBX per test, NTE error rows + trace rows.
 * tests: [{ code, value, unit, error }]  (error optional) */
function resultsMsg(barcode, tests, extra) {
  const recs = [
    mshOf("ORU^R01", "DIM" + barcode + "1", "20251111"),
    "PID|||Doe,John|||",
    obrOf(barcode + "^DIMENSIONSAMPLE", (extra && extra.ts) || "20251111102919"),
  ];
  (tests || []).forEach((t, i) => {
    recs.push(obxOf(String(i + 1), /^[0-9.eE+-]+$/.test(String(t.value)) ? "NM" : "ST",
      t.code, String(i + 1), String(t.value), t.unit));
    if (t.error) {
      recs.push("NTE|||Error " + t.error + ": Assay Out Of Range/Diluted");
    }
  });
  recs.push("NTE|||SAMPLE_TYPE|" + ((extra && extra.sampleType) || "Serum"));
  recs.push("NTE|||PRIORITY|" + ((extra && extra.priority) || "Routine"));
  return recs.join("\r");
}

/* QC / calibration message - the plugin's CALIBRATION ORU^R01 (C frame) */
function qcMsg(test, lot, unit, extra) {
  const recs = [
    mshOf("ORU^R01", "DIMCAL" + test + "1", "20251111"),
    "PID||||||",
    obrOf(test + "^CALIBRATION", "20251111103000"),
    obxOf("1", "ST", "LOT", "1", lot, ""),
    obxOf("2", "ST", "UNITS", "2", unit, ""),
  ];
  if (extra && extra.calib) { recs.push(obxOf("3", "ST", "CALIBRATOR", "3", extra.calib, "")); }
  return recs.join("\r");
}

/* download acceptance message - the plugin's ACK^D01 (M frame) */
function ackMsg(status, sampleId, reason, errText) {
  const recs = [mshOf("ACK^D01", "DIMM1", "20251111")];
  if (status === "AE") {
    recs.push("MSA|AE|" + sampleId + "|" + (reason || "5"));
    if (errText !== false) {
      recs.push("ERR|||" + (errText || ("Reason " + (reason || "5") + ": Error in test request")));
    }
  } else {
    recs.push("MSA|AA|" + sampleId);
  }
  return recs.join("\r");
}

module.exports = {
  run, makeDb, msgOf, queryMsg, resultsMsg, qcMsg, ackMsg,
  mshOf, obrOf, obxOf,
};
