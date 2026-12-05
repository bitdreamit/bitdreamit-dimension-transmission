'use strict';
/*
 * demo_db.js - the in-memory lis_cache for the Dimension kit harness.
 *
 * Same schema the seed SQL ships (dimension-exl-lis-cache-seed-v1-*.sql):
 * lis_cache.lis_worklists + lis_cache.lis_results. The SHIPPED seed rows
 * are the plain demo panel; the GENERIC SUFFIX fixtures (the GLU family
 * under variant barcodes, the base-storage rows, the patched BUN family)
 * live ONLY here in the harness demo DB - same policy as the MaglumiX8 v5
 * and Pentra 400 v6 kits.
 *
 * device_model 'DimensionEXL', id marker 6d1a0000 (dimension kit v1).
 */
const WORKLISTS = [
  // plain demo panel (the shipped seed scenarios)
  { barcode: "2612190010", patient_id: "P1010", patient_name: "DEMO,DIM01", sample_type: "serum", priority: "routine", test_code: "ALTI", status: "pending" },
  { barcode: "2612190011", patient_id: "P1011", patient_name: "DEMO,DIM02", sample_type: "serum", priority: "routine", test_code: "CRE2", status: "pending" },
  { barcode: "2612190012", patient_id: "P1012", patient_name: "DEMO,DIM03", sample_type: "plasma", priority: "urgent", test_code: "ALTI", status: "pending" },
  { barcode: "2612190012", patient_id: "P1012", patient_name: "DEMO,DIM03", sample_type: "plasma", priority: "urgent", test_code: "CRE2", status: "pending" },
  // exact tube with two variant-less codes (serve case)
  { barcode: "2612190015", patient_id: "P1015", patient_name: "DEMO,DIM15", sample_type: "serum", priority: "routine", test_code: "ALTI", status: "pending" },
  { barcode: "2612190015", patient_id: "P1015", patient_name: "DEMO,DIM15", sample_type: "serum", priority: "routine", test_code: "CRE2", status: "pending" },
  // GLU family under VARIANT barcodes (no-suffix tube serves the WHOLE
  // family, rule base+variants) + an other-family row under the bare tube
  { barcode: "2612190016", patient_id: "P1016", patient_name: "DEMO,FAM16", sample_type: "serum", priority: "routine", test_code: "ALTI", status: "pending" },
  { barcode: "2612190016-F", patient_id: "P1016", patient_name: "DEMO,FAM16", sample_type: "serum", priority: "routine", test_code: "GLU-F", status: "pending" },
  { barcode: "2612190016-R", patient_id: "P1016", patient_name: "DEMO,FAM16", sample_type: "serum", priority: "routine", test_code: "GLU-R", status: "pending" },
  { barcode: "2612190016-1H", patient_id: "P1016", patient_name: "DEMO,FAM16", sample_type: "serum", priority: "routine", test_code: "GLU-1H", status: "pending" },
  { barcode: "2612190016-2H", patient_id: "P1016", patient_name: "DEMO,FAM16", sample_type: "serum", priority: "routine", test_code: "GLU-2H", status: "pending" },
  // base-storage rows (rows under the BARE barcode while the tube may
  // arrive suffixed - rule base+suffix sibling isolation)
  { barcode: "2612190017", patient_id: "P1017", patient_name: "DEMO,FAM17", sample_type: "serum", priority: "routine", test_code: "GLU-F", status: "pending" },
  { barcode: "2612190017", patient_id: "P1017", patient_name: "DEMO,FAM17", sample_type: "serum", priority: "routine", test_code: "GLU-R", status: "pending" },
  { barcode: "2612190017", patient_id: "P1017", patient_name: "DEMO,FAM17", sample_type: "serum", priority: "routine", test_code: "GLU-1H", status: "pending" },
  { barcode: "2612190017", patient_id: "P1017", patient_name: "DEMO,FAM17", sample_type: "serum", priority: "routine", test_code: "ALTI", status: "pending" },
  // variant-less family + unmapped-suffix tube
  { barcode: "2612190019", patient_id: "P1019", patient_name: "DEMO,FAM19", sample_type: "serum", priority: "routine", test_code: "CRE2", status: "pending" },
  // SECOND family (BUN) whose variant components are taught ONLY by the
  // harness patch - the unpatched run must push the bare row only (the
  // variant codes fail the download gate)
  { barcode: "2612190018", patient_id: "P1018", patient_name: "DEMO,FAM18", sample_type: "serum", priority: "routine", test_code: "BUN", status: "pending" },
  { barcode: "2612190018-12H", patient_id: "P1018", patient_name: "DEMO,FAM18", sample_type: "serum", priority: "routine", test_code: "BUN-12H", status: "pending" },
  { barcode: "2612190018-24H", patient_id: "P1018", patient_name: "DEMO,FAM18", sample_type: "serum", priority: "routine", test_code: "BUN-24H", status: "pending" },
  // download-gate fixtures: a computed-only code and an unknown code
  { barcode: "2612190020", patient_id: "P1020", patient_name: "DEMO,GATE20", sample_type: "serum", priority: "routine", test_code: "LDLC", status: "pending" },
  { barcode: "2612190020", patient_id: "P1020", patient_name: "DEMO,GATE20", sample_type: "serum", priority: "routine", test_code: "NOSUCH", status: "pending" },
  { barcode: "2612190020", patient_id: "P1020", patient_name: "DEMO,GATE20", sample_type: "serum", priority: "routine", test_code: "ALTI", status: "pending" },
].map((r, i) => Object.assign({}, r, {
  id: "6d1a0000-0000-4000-8000-" + String(1000 + i).padStart(12, "0"),
  device_model: "DimensionEXL",
  result_count: 0,
  completed_at: null,
  latest_result_id: null,
}));

const RESULTS = []; // { id, worklist_id, machine_id, device_model, barcode, test_code, run_id, result_data, raw_message, status, retry_count, max_retries }

module.exports = { WORKLISTS, RESULTS, DEVICE_MODEL: "DimensionEXL" };
