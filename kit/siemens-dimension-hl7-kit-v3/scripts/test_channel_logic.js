#!/usr/bin/env node
/*
 * test_channel_logic.js (v1) - executes the DimensionEXL-wl-tcp-menual-v1
 * channel scripts in a stubbed Mirth environment (port of the MaglumiX8 v5
 * harness onto the Dimension shapes):
 *   - logger / channelMap / globalChannelMap stubs
 *   - a tiny fake JDBC driver (lis_cache worklists + results in memory)
 *   - java.* stubs for Class.forName (the Dhaka-local timestamp falls back
 *     to its UTC+6 branch outside Mirth)
 *   - a fake Packages.com.bitdreamit...DimensionOrderRegistry recording
 *     every pushOrder / pushDelete / confirmLastDownload /
 *     rejectLastDownload call
 *
 * Transport contract under test (the plugin owns the wire - NO HL7 custom
 * response anywhere; the wire is PN D00396 frames answered by the plugin):
 *   QRY^A19     -> worklist rows read + pushed into DimensionOrderRegistry
 *                  (the plugin serves the D frame on the next poll)
 *   ACK^D01 AA  -> registry confirmed, served rows -> 'processing'
 *   ACK^D01 AE  -> registry rejected (requeued), rows stay 'pending'
 *   ORU^R01     -> payload rows queued by the lis_cache DB Writer
 *
 * GENERIC SUFFIX round under test (ErbaXL v15 / Pentra 400 v6 / MaglumiX8
 * v5 parity on the Dimension wire) - section H:
 *   - FAMILY_VARIANTS learned from the components (no family hardcode);
 *   - a NO-SUFFIX tube pushes the bare rows PLUS every taught
 *     variant-barcode row (rule base+variants);
 *   - a mapped-suffix tube isolates its variant (siblings never, rule
 *     exact / base+suffix);
 *   - an unmapped suffix (-X) is stripped - pushed like the bare base;
 *   - a bare family code on a no-suffix tube FANS OUT to every variant
 *     component (own code + unit conversion + targets, no passthrough
 *     duplicate) and the writer completes the family worklist rows;
 *   - a bare code on a SUFFIXED tube is remapped to the variant the tube
 *     names;
 *   - the download gate skips unknown / computed-only worklist codes;
 *   - a PATCHED BUN family isolates + fans out like GLU with NO code edit
 *     (the suffix pattern is data-driven);
 *   - MIXED-CASE lesson kept: family lookups uppercase BEFORE bareCodeOf.
 *
 * v4 TARGETS pattern kept under test:
 *   - one payload row PER MACHINE_CONFIG target, scalar test_id +
 *     component_id per row;
 *   - one reported code fans out to every target of every component with
 *     that code;
 *   - targets with test_id null are skipped loudly (config TODO);
 *   - components with NO targets (BUN class) leave their code
 *     unconsumed -> passthrough rows with test_id/component_id null;
 *   - codes the config does not know pass through with null ids - zero
 *     data loss, and the honesty policy NAMES them in the log;
 *
 * Also verifies: QC CALIBRATION storage under the <test>^<lot>^CAL
 * composite, the writer (INSERT + per-test lock + MSH-10 run_id replay
 * dedupe), and the rev-15 deploy isolation (case 8).
 */
const fs = require("fs");
const path = require("path");
const rt = require("./channel_runtime.js");

// --- minimal XML extraction (no deps): pull <script> blocks in order ---
const xmlPath = process.env.CHANNEL_XML ||
    path.join(__dirname, "..", "channel", "DimensionEXL-wl-tcp-menual-v2.xml");
const xml = fs.readFileSync(xmlPath, "utf8");
function unesc(s) {
  return s.replace(/&lt;/g, "<").replace(/&gt;/g, ">")
          .replace(/&apos;/g, "'").replace(/&quot;/g, '"')
          .replace(/&amp;/g, "&");
}
function script_after(anchor) {
  const i = xml.indexOf(anchor);
  if (i < 0) throw new Error("anchor not found: " + anchor);
  const j = xml.indexOf("<script>", i);
  const k = xml.indexOf("</script>", j);
  return unesc(xml.slice(j + 8, k));
}
const STEP1 = script_after("<name>STEP 1 - CFG + Machine Config + HL7 Parse + Detect Mode</name>");
const STEP2 = script_after("<name>STEP 2 - QRY");
const STEP3 = script_after("<name>STEP 3 - ORU^R01");
const DEST1_STEP = script_after("<name>Prepare mirror message</name>");
const DEST1_FILTER = script_after("<name>Only when mirror configured");
const WRITER = script_after("<name>lis_cache DB Writer</name>");
const WRITER_FILTER = script_after("<name>Only for result messages</name>");
const scripts = [STEP1, STEP2, STEP3, DEST1_STEP, DEST1_FILTER, WRITER, WRITER_FILTER];

// channel-scope scripts (deploy/undeploy are separate XML elements, not
// <script> blocks - Mirth executes them ONCE per deploy/undeploy, in their
// own scope, never per message)
function element_after(tag) {
  const i = xml.indexOf("<" + tag + ">");
  if (i < 0) throw new Error("element not found: <" + tag + ">");
  const j = i + tag.length + 2;
  const k = xml.indexOf("</" + tag + ">", j);
  return unesc(xml.slice(j, k));
}
const DEPLOY = element_after("deployScript");
const UNDEPLOY = element_after("undeployScript");

// ---------------------------------------------------------------- checks
let pass = 0, fail = 0;
function ok(cond, label) {
  if (cond) { pass++; console.log("  [PASS] " + label); }
  else { fail++; console.log("  [FAIL] " + label); }
}
function eq(actual, expected, label) {
  const a = JSON.stringify(actual), e = JSON.stringify(expected);
  if (a === e) { pass++; console.log("  [PASS] " + label); }
  else { fail++; console.log("  [FAIL] " + label + "\n         expected: " + e + "\n         actual:   " + a); }
}
function logsAll(logs, needle) {
  return logs.some((l) => l.indexOf(needle) >= 0);
}

// =================================================== syntax check (9 files)
console.log("case 0: syntax - 7 message-scope scripts + deploy + undeploy");
for (const [i, s] of [...scripts, DEPLOY, UNDEPLOY].entries()) {
  let good = true, msg = "";
  try { new Function(s); } catch (e) { good = false; msg = e.message; }
  ok(good, "script " + i + " parses" + (good ? "" : " (" + msg + ")"));
}

// =================================================== case 1: QUERY serve
console.log("case 1: QUERY - exact tube, two variant-less codes pushed");
{
  const res = rt.run(rt.queryMsg("2612190015"));
  eq(res.mode, "QUERY", "mode=QUERY");
  eq(res.registry.pushed.length, 1, "one order pushed");
  const p = res.registry.pushed[0];
  eq(p.sampleId, "2612190015", "sample id = full tube barcode");
  eq(p.patient, "DEMO,DIM15", "patient name from the worklist");
  eq(p.type, "1", "sample type serum -> '1' (Table 1-12)");
  eq(p.priority, "0", "priority routine -> '0'");
  eq(p.tests, ["ALTI", "CRE2"], "instrument test spellings pushed (gate-mapped)");
  eq(res.channelMap.get("serveRule"), "exact", "serve rule = exact");
  ok(res.channelMap.get("registryPushed") === "true", "registryPushed=true");
  const statuses = res.db.worklists.filter((w) => w.barcode === "2612190015").map((w) => w.status);
  eq(statuses, ["pending", "pending"], "rows NOT completed at push time (writer completes them)");
}

// ============================== case 2: QUERY no-suffix tube = whole family
console.log("case 2: QUERY - no-suffix tube pushes bare rows PLUS taught variant-barcode rows");
{
  const res = rt.run(rt.queryMsg("2612190016"));
  eq(res.channelMap.get("serveRule"), "base+variants", "serve rule = base+variants");
  eq(res.registry.pushed.length, 1, "one order pushed");
  const p = res.registry.pushed[0];
  // ALTI (bare tube row) + GLU-F/R/1H/2H variant rows -> instrument names:
  // ALTI + GLU (all four variants map to the same instrument code, deduped)
  eq(p.tests, ["ALTI", "GLU"], "instrument tests deduped to [ALTI, GLU]");
  ok(logsAll(res.logs, "rule=base+variants"), "rule logged");
}

// ============================ case 3: QUERY mapped-suffix tube isolates
console.log("case 3: QUERY - mapped -1H tube isolates its variant (sibling variants never)");
{
  const res = rt.run(rt.queryMsg("2612190017-1H"));
  eq(res.channelMap.get("serveRule"), "base+suffix", "serve rule = base+suffix");
  const p = res.registry.pushed[0];
  // base-storage rows under 2612190017: GLU-F, GLU-R, GLU-1H, ALTI.
  // -1H names GLU-1H (+ the bare GLU wildcard) -> only GLU-1H serves of the
  // family; ALTI is the other-family row and travels.
  eq(p.tests, ["GLU", "ALTI"], "GLU-1H + other-family ALTI pushed, siblings never");
  ok(!logsAll(res.logs, "GLU-F')"), "no GLU-F row served");
}

// ============================================ case 4: QUERY unmapped suffix
console.log("case 4: QUERY - unmapped -X suffix is stripped (variant-blind tube)");
{
  // Maglumi v5 parity (FIX-NOTES 1): the no-suffix branch wins FIRST - an
  // unmapped-suffix tube is variant-blind and served exactly like its bare
  // base; the 'suffix-unmapped-base' rule stays as structural parity in
  // the cascade but is not reached when the tube has no taught suffix.
  const res = rt.run(rt.queryMsg("2612190019-X"));
  eq(res.channelMap.get("serveRule"), "exact", "serve rule = exact (no-suffix branch wins, variant-blind)");
  const p = res.registry.pushed[0];
  eq(p.tests, ["CRE2"], "bare base rows served with normal codes");
}

// ================================================== case 5: QUERY no-match
console.log("case 5: QUERY - no worklist rows -> NO registry push (plugin answers N)");
{
  const res = rt.run(rt.queryMsg("2612199999"));
  eq(res.registry.pushed.length, 0, "no order pushed");
  ok(res.channelMap.get("registryPushed") === "false", "registryPushed=false");
  ok(logsAll(res.logs, "no pending"), "no-match logged");
}

// ============================================== case 6: DOWNLOAD_ACK AA / AE
console.log("case 6: ACK^D01 - MSA|AA confirms + rows processing; MSA|AE requeues");
{
  const shared = rt.makeDb();
  // push an order first (registry state), then confirm it
  rt.run(rt.queryMsg("2612190015"), { sharedDb: shared });
  const resA = rt.run(rt.ackMsg("AA", "2612190015"), { sharedDb: shared });
  eq(resA.mode, "DOWNLOAD_ACK", "mode=DOWNLOAD_ACK (AA)");
  eq(resA.registry.confirmed, 1, "registry confirmLastDownload called");
  eq(resA.channelMap.get("downloadAccepted"), "2612190015", "downloadAccepted channelMap");
  const statuses = shared.worklists.filter((w) => w.barcode === "2612190015").map((w) => w.status);
  eq(statuses, ["processing", "processing"], "served rows -> processing");

  rt.run(rt.queryMsg("2612190012"), { sharedDb: shared });
  const resE = rt.run(rt.ackMsg("AE", "2612190012", "5"), { sharedDb: shared });
  eq(resE.registry.rejected.length, 1, "registry rejectLastDownload called");
  eq(resE.channelMap.get("downloadRejected"), "2612190012", "downloadRejected channelMap");
  eq(resE.channelMap.get("downloadRejectReason"), "5", "reject reason travels");
  const st2 = shared.worklists.filter((w) => w.barcode === "2612190012").map((w) => w.status);
  eq(st2, ["pending", "pending"], "rejected rows stay pending");
  ok(logsAll(resE.logs, "requeued"), "requeue + cause logged");
}

// =========================================== case 7: RESULTS patient panel
console.log("case 7: ORU^R01 patient panel - targets rows + per-test lock + replay dedupe");
{
  const shared = rt.makeDb();
  const res = rt.run(rt.resultsMsg("2612190015", [
    { code: "ALTI", value: "72", unit: "U/L" },
    { code: "CRE2", value: "0.59", unit: "mg/dL" },
  ]), { sharedDb: shared });
  eq(res.mode, "RESULTS", "mode=RESULTS");
  const payload = JSON.parse(res.channelMap.get("output"));
  eq(payload.barcode, "2612190015", "payload barcode = OBR-4.1");
  eq(payload.barcode_base, "2612190015", "barcode_base parsed");
  eq(payload.device_model, "DimensionEXL", "device_model");
  eq(payload.results.length, 2, "two rows (one per target)");
  eq([payload.results[0].code, payload.results[0].value, payload.results[0].unit], ["ALTI", "72.00", "U/L"], "ALTI row (round 2 -> 72.00)");
  eq([payload.results[1].code, payload.results[1].value, payload.results[1].unit], ["CRE2", "0.59", "mg/dL"], "CRE2 row");
  ok(payload.results[0].test_id != null && payload.results[0].component_id != null, "ALTI row carries both ids");
  eq(payload.specimen.sample_type, "Serum", "specimen sample type from NTE");
  eq(payload.specimen.priority, "Routine", "specimen priority from NTE");
  eq(payload.specimen.qc, false, "not QC");
  ok(payload.comments == null, "no error comments (key omitted when empty)");
  eq(payload.patient.name, "Doe,John", "patient from PID-3");
  // writer ran (hasResults) - INSERT + lock
  eq(shared.results.length, 1, "one lis_results row queued");
  ok(shared.results[0].run_id.startsWith("DimensionEXL-DIM"), "run_id = DimensionEXL-<MSH-10>");
  const locked = shared.worklists.filter((w) => w.barcode === "2612190015");
  eq(locked.map((w) => w.status), ["completed", "completed"], "both worklist rows completed (per-test lock)");
  // replay the SAME wire message -> run_id dedupe
  const res2 = rt.run(rt.resultsMsg("2612190015", [
    { code: "ALTI", value: "72", unit: "U/L" },
    { code: "CRE2", value: "0.59", unit: "mg/dL" },
  ]), { sharedDb: shared, messageId: "5002" });
  eq(shared.results.length, 1, "replay: INSERT skipped (idempotent run_id)");
  ok(logsAll(res2.writerLogs, "replay"), "replay logged by the writer");
}

// ============================================ case 8: error rows -> comments
console.log("case 8: ORU^R01 STAT + error rows -> comments array");
{
  const res = rt.run(rt.resultsMsg("2612190012", [
    { code: "CRE2", value: "0.59", unit: "mg/dL", error: "3" },
  ], { sampleType: "Plasma", priority: "STAT" }));
  const payload = JSON.parse(res.channelMap.get("output"));
  eq(payload.specimen.sample_type, "Plasma", "plasma specimen");
  eq(payload.specimen.priority, "STAT", "STAT specimen");
  ok(Array.isArray(payload.comments) && payload.comments.length === 1
     && payload.comments[0].indexOf("Error 3") === 0, "error row captured as comment");
}

// ============================== case 9 (H): GENERIC SUFFIX result round
console.log("case H1: no-suffix fan-out - bare GLU on the bare tube files under EVERY variant");
{
  const res = rt.run(rt.resultsMsg("2612190016", [{ code: "GLU", value: "94.6", unit: "mg/dL" }]));
  const payload = JSON.parse(res.channelMap.get("output"));
  const codes = payload.results.map((r) => r.code);
  // GLU-F(mg/dL), GLU-R(mg/dL), GLU-F(mmol/L converted), GLU-1H - GLU-2H
  // skipped loudly (test_id null paste TODO)
  eq(codes, ["GLU-F", "GLU-R", "GLU-F", "GLU-1H", "GLU-2H"], "fan-out rows carry the variant spellings (GLU-2H first target is valid)");
  const mmol = payload.results.find((r) => r.unit === "mmol/L");
  ok(mmol != null && mmol.value === "5.25", "mmol/L variant converted 94.6*0.05551 -> 5.25");
  ok(!codes.includes("GLU"), "bare GLU consumed - no passthrough duplicate");
  eq(payload.results.filter((r) => r.code === "GLU-F").length, 2, "both GLU-F targets emitted (mg/dL + mmol/L)");
  ok(logsAll(res.logs, "no-suffix fan-out"), "fan-out audit logged");
  ok(logsAll(res.logs, "test_id not pasted yet"), "GLU-2H null-test target skipped loudly");
  eq(payload.barcode_candidates.indexOf("2612190016-1H") >= 0, true, "candidates embed the taught variant barcodes");
  // the writer completes the family worklist rows from the bare tube's result
  const famRows = ["2612190016-F", "2612190016-R", "2612190016-1H", "2612190016-2H"];
  const statuses = res.db.worklists.filter((w) => famRows.includes(w.barcode)).map((w) => w.status);
  eq(statuses, ["completed", "completed", "completed", "completed"], "all four family rows completed (per-test lock via candidates)");
}

console.log("case H2: remap - bare GLU on a -1H tube files under GLU-1H only");
{
  const res = rt.run(rt.resultsMsg("2612190017-1H", [{ code: "GLU", value: "120", unit: "mg/dL" }]));
  const payload = JSON.parse(res.channelMap.get("output"));
  const codes = payload.results.map((r) => r.code);
  ok(codes.includes("GLU-1H"), "bare code remapped to the variant the tube names");
  eq(codes.filter((c) => c.indexOf("GLU") === 0).length, 1, "exactly ONE GLU* row (siblings never)");
  ok(logsAll(res.logs, "remap: GLU -> GLU-1H"), "remap audit logged");
}

console.log("case H3: QC CALIBRATION - stored under the <test>^<lot>^CAL composite");
{
  const res = rt.run(rt.qcMsg("GLU", "65318", "mg/dL"));
  eq(res.mode, "QC_RESULTS", "mode=QC_RESULTS");
  const payload = JSON.parse(res.channelMap.get("output"));
  eq(payload.barcode, "GLU^65318^CAL", "QC composite barcode");
  eq(payload.specimen.qc, true, "QC flag");
  ok(payload.results.some((r) => r.code === "LOT" && r.value === "65318"), "LOT passthrough row kept");
  ok(logsAll(res.logs, "QC composite barcode"), "QC composite logged");
}

console.log("case H4: honesty - unknown codes pass through with null ids and are NAMED");
{
  const res = rt.run(rt.resultsMsg("2612190019", [
    { code: "CRE2", value: "0.59", unit: "mg/dL" },
    { code: "XYZ1", value: "12", unit: "U/L" },
  ]));
  const payload = JSON.parse(res.channelMap.get("output"));
  const xyz = payload.results.find((r) => r.code === "XYZ1");
  ok(xyz != null && xyz.test_id === null && xyz.component_id === null, "unknown code passthrough with null ids");
  ok(logsAll(res.logs, "XYZ1"), "honesty policy NAMES the unmapped code");
}

console.log("case H5: BUN passthrough (targets []) + patched BUN family fans out like GLU");
{
  // unpatched: BUN reported on the bare tube -> passthrough (no targets)
  const res1 = rt.run(rt.resultsMsg("2612190018", [{ code: "BUN", value: "28", unit: "mg/dL" }]));
  const p1 = JSON.parse(res1.channelMap.get("output"));
  const bun1 = p1.results.find((r) => r.code === "BUN");
  ok(bun1 != null && bun1.test_id === null, "BUN passthrough row (zero data loss)");
  ok(logsAll(res1.logs, "has NO targets"), "paste TODO logged");

  // patched: teach BUN-12H/-24H components with NO code edit
  const patch = (src) => src.replace(
    "        { name: 'Urea (BUN)', code: 'BUN', channel: 4, unit: 'mg/dL', ref_range: null, order: 1,\n"
    + "          targets: [],   // NEW TEST: paste test_id + component_id\n"
    + "          functions: [{ name: 'round', params: { decimal: 2 } }] }",
    "        { name: 'Urea 12H', code: 'BUN', suffix: 'BUN-12H', channel: 4, unit: 'mg/dL', ref_range: null, order: 1,\n"
    + "          targets: [{ test_id: '01a23900-0000-7000-8000-dimbun000101', component_id: '01a23900-0000-7000-8000-dimbun000201' }],\n"
    + "          functions: [{ name: 'round', params: { decimal: 2 } }] },\n"
    + "        { name: 'Urea 24H', code: 'BUN', suffix: 'BUN-24H', channel: 4, unit: 'mg/dL', ref_range: null, order: 1,\n"
    + "          targets: [{ test_id: '01a23900-0000-7000-8000-dimbun000102', component_id: '01a23900-0000-7000-8000-dimbun000202' }],\n"
    + "          functions: [{ name: 'round', params: { decimal: 2 } }] }");
  const res2 = rt.run(rt.resultsMsg("2612190018", [{ code: "BUN", value: "28", unit: "mg/dL" }]), { patchStep1: patch });
  const p2 = JSON.parse(res2.channelMap.get("output"));
  const bunCodes = p2.results.filter((r) => r.code.indexOf("BUN") === 0).map((r) => r.code);
  eq(bunCodes, ["BUN-12H", "BUN-24H"], "patched family fans out exactly like GLU (no code edit)");
  ok(logsAll(res2.logs, "no-suffix fan-out"), "fan-out audit fires for the patched family too");
}

console.log("case H6: download gate - unknown + computed-only worklist codes skipped");
{
  // patch a computed-only LDLC component (channel null) into the config -
  // the shipped Dimension config carries none, the engine supports them
  const patch = (src) => src.replace(
    "        { name: 'Urea (BUN)', code: 'BUN', channel: 4, unit: 'mg/dL', ref_range: null, order: 1,",
    "        { name: 'LDL Cholesterol', code: 'LDLC', channel: null, unit: 'mg/dL', ref_range: null, order: 9,\n"
    + "          targets: [],\n"
    + "          functions: [{ name: 'computed', params: { formula: 'LDLC_FRIEDEWALD' } }] },\n"
    + "        { name: 'Urea (BUN)', code: 'BUN', channel: 4, unit: 'mg/dL', ref_range: null, order: 1,");
  const res = rt.run(rt.queryMsg("2612190020"), { patchStep1: patch });
  const p = res.registry.pushed[0];
  eq(p.tests, ["ALTI"], "only the mapped ALTI row is pushed");
  eq(res.db.worklists.filter((w) => w.barcode === "2612190020" && w.status === "pending").length, 3,
     "gate does not touch row status");
  ok(logsAll(res.logs, "NOSUCH (unknown code)"), "unknown code named by the gate");
  ok(logsAll(res.logs, "LDLC (computed-only)"), "computed-only code named by the gate");
  ok(logsAll(res.logs, "not downloadable"), "gate warning logged");
}

console.log("case H7: serve_orders=false - queries never push (plugin answers N)");
{
  const patch = (src) => src.replace("serve_orders: true,", "serve_orders: false,");
  const res = rt.run(rt.queryMsg("2612190015"), { patchStep1: patch });
  eq(res.registry.pushed.length, 0, "no push when serve_orders=false");
  ok(logsAll(res.logs, "serve_orders=false"), "switch logged");
}

// =================================== case 10: deploy / undeploy isolation
console.log("case 10: DEPLOY/UNDEPLOY execute in an isolated deploy-like scope (rev-15 rule)");
{
  // the exact scope Mirth hands deploy scripts: logger + globalMap + globalChannelMap
  const fakeLogger = { info: () => {}, warn: () => {}, error: () => {} };
  const makeMapLike = () => ({ get: () => null, put: () => {} });
  let good = true, msg = "";
  try {
    const fn = new Function("logger", "globalMap", "globalChannelMap", DEPLOY);
    fn(fakeLogger, makeMapLike(), makeMapLike());
  } catch (e) { good = false; msg = e.message; }
  ok(good, "deploy script runs in the deploy-like scope" + (good ? "" : " (" + msg + ")"));
  good = true;
  try {
    const fn = new Function("logger", "globalMap", "globalChannelMap", UNDEPLOY);
    fn(fakeLogger, makeMapLike(), makeMapLike());
  } catch (e) { good = false; msg = e.message; }
  ok(good, "undeploy script runs in the deploy-like scope" + (good ? "" : " (" + msg + ")"));

  // negative test: a replay of the rev-14 failure mode (deploy text naming
  // MACHINE_CONFIG as code) MUST throw ReferenceError in that scope
  let threw = false;
  try {
    const fn = new Function("logger", "globalMap", "globalChannelMap",
      "logger.info('[X] ' + MACHINE_CONFIG.machine_id);");
    fn(fakeLogger, makeMapLike(), makeMapLike());
  } catch (e) { threw = e instanceof ReferenceError; }
  ok(threw, "negative test: transformer variables are undefined in deploy scope (ReferenceError)");

  // static lint: comments + string literals stripped -> no transformer identifiers
  function strip(js) {
    return js.replace(/\/\/[^\n]*/g, "").replace(/\/\*[\s\S]*?\*\//g, "")
             .replace(/'(?:[^'\\]|\\.)*'/g, "''").replace(/"(?:[^"\\]|\\.)*"/g, '""');
  }
  const code = strip(DEPLOY) + "\n" + strip(UNDEPLOY);
  const bad = ["MACHINE_CONFIG", "SERVE_ORDERS", "EXPAND_MANUAL_BARCODES", "CFG"].filter(
    (id) => new RegExp("\\b" + id + "\\b").test(code));
  eq(bad, [], "deploy/undeploy lint: no transformer-scope identifier survives");
  ok(DEPLOY.indexOf("d1a00001") < 0 && DEPLOY.indexOf("01a23811-0000-7000-8000-d1a00000e001") >= 0,
     "deploy text carries the build-time machine_id literal");
}

// =============================================== case 11: mirror stays OFF
console.log("case 11: mirror destination filter - OFF by default");
{
  const res = rt.run(rt.resultsMsg("2612190015", [{ code: "ALTI", value: "72", unit: "U/L" }]));
  eq(res.channelMap.get("mirror.send"), "false", "mirror.send=false with default CFG");
  ok(WRITER_FILTER.indexOf("RESULTS") >= 0, "writer filter gates on the result modes");
}

console.log("\n==============================================================================");
console.log("  " + (pass + fail) + " assertions: " + pass + " PASS, " + fail + " FAIL");
console.log("==============================================================================");
process.exit(fail > 0 ? 1 : 0);
