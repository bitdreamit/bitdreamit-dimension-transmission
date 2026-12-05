/* ============================================================================
   dimension-exl-lis-cache-seed-v2-postgres.sql   (V2 - 2026-12-05)
   ============================================================================
   PostgreSQL variant of the MariaDB seed - same rows, same barcodes, same
   marker (6d1a0000), PG DDL (uuid columns, jsonb payload). See the MariaDB
   header for the full coexistence + barcode-pattern contract.
   ============================================================================ */

/* ---- 0. SCHEMA (production pattern; no-op when the tables exist) ---------
   PostgreSQL variant of the shared lis_cache schema (same tables as the
   MariaDB default; uuid columns, jsonb payload). */
CREATE SCHEMA IF NOT EXISTS lis_cache;

CREATE TABLE IF NOT EXISTS lis_cache.lis_results (
  id uuid PRIMARY KEY,
  worklist_id uuid DEFAULT NULL,
  machine_id varchar(64) NOT NULL,
  device_model varchar(100) NOT NULL,
  barcode varchar(100) NOT NULL,
  test_code varchar(50) DEFAULT NULL,
  run_id varchar(64) DEFAULT NULL,
  result_data jsonb NOT NULL,
  raw_message text DEFAULT NULL,
  status varchar(20) NOT NULL DEFAULT 'completed',
  retry_count int NOT NULL DEFAULT 0,
  max_retries int NOT NULL DEFAULT 5,
  synced_at timestamp DEFAULT NULL,
  sync_response text DEFAULT NULL,
  sync_error text DEFAULT NULL,
  created_at timestamp NOT NULL DEFAULT now(),
  updated_at timestamp NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_lisres_synced ON lis_cache.lis_results (synced_at, retry_count);
CREATE INDEX IF NOT EXISTS idx_lisres_barcode ON lis_cache.lis_results (barcode);
CREATE INDEX IF NOT EXISTS idx_lisres_created ON lis_cache.lis_results (created_at);

CREATE TABLE IF NOT EXISTS lis_cache.lis_sync_state (
  device_model varchar(100) PRIMARY KEY,
  last_pull_at timestamp DEFAULT NULL,
  last_push_at timestamp DEFAULT NULL,
  last_pull_count int NOT NULL DEFAULT 0,
  last_push_count int NOT NULL DEFAULT 0,
  last_pull_error text DEFAULT NULL,
  last_push_error text DEFAULT NULL,
  updated_at timestamp NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS lis_cache.lis_worklists (
  id uuid PRIMARY KEY,
  tenant_id uuid DEFAULT NULL,
  device_model varchar(100) NOT NULL,
  machine_id uuid DEFAULT NULL,
  machine_mapping_id uuid DEFAULT NULL,
  barcode varchar(100) NOT NULL,
  receipt_barcode varchar(50) DEFAULT NULL,
  suffix varchar(50) DEFAULT NULL,
  lab_receipt_id uuid DEFAULT NULL,
  lab_test_id uuid DEFAULT NULL,
  test_sample_id uuid DEFAULT NULL,
  test_sample_item_id uuid DEFAULT NULL,
  test_id uuid DEFAULT NULL,
  patient_id varchar(64) DEFAULT NULL,
  patient_name varchar(255) DEFAULT NULL,
  patient_age int DEFAULT NULL,
  patient_gender varchar(10) DEFAULT NULL,
  test_code varchar(50) NOT NULL,
  test_name varchar(255) DEFAULT NULL,
  sample_type varchar(50) DEFAULT NULL,
  tube_type varchar(100) DEFAULT NULL,
  timing varchar(20) DEFAULT NULL,
  priority varchar(20) NOT NULL DEFAULT 'routine',
  status varchar(20) NOT NULL DEFAULT 'pending',
  cancelled_reason varchar(255) DEFAULT NULL,
  collection_date timestamp DEFAULT NULL,
  latest_result_id uuid DEFAULT NULL,
  result_count int NOT NULL DEFAULT 0,
  source varchar(20) NOT NULL DEFAULT 'laravel',
  locked_by varchar(100) DEFAULT NULL,
  locked_at timestamp DEFAULT NULL,
  started_at timestamp DEFAULT NULL,
  completed_at timestamp DEFAULT NULL,
  pushed_at timestamp DEFAULT NULL,
  last_synced_at timestamp NOT NULL DEFAULT now(),
  created_at timestamp NOT NULL DEFAULT now(),
  updated_at timestamp NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_liswl_device_barcode_status ON lis_cache.lis_worklists (device_model, barcode, status);
CREATE INDEX IF NOT EXISTS idx_liswl_status ON lis_cache.lis_worklists (status);
CREATE INDEX IF NOT EXISTS idx_liswl_last_synced ON lis_cache.lis_worklists (last_synced_at);
CREATE INDEX IF NOT EXISTS idx_liswl_barcode ON lis_cache.lis_worklists (barcode);


/* ---- 1. RESET demo rows (idempotent re-run, C1-SAFE) -------------------- */

DELETE FROM lis_cache.lis_results
 WHERE worklist_id::text LIKE '6d1a0000%'
    OR device_model = 'DimensionEXL'
    OR barcode IN (
    '26121910',
    '26121911',
    '26121912',
    '26121915',
    '26121916',
    '26121916-1H',
    '26121916-2H',
    '26121916-F',
    '26121916-R',
    '26121917',
    '26121918',
    '26121919',
    '26121920',
    '26121921');



DELETE FROM lis_cache.lis_worklists
 WHERE id::text LIKE '6d1a0000%'
    OR device_model = 'DimensionEXL'
    OR barcode IN (
    '26121910',
    '26121911',
    '26121912',
    '26121915',
    '26121916',
    '26121916-1H',
    '26121916-2H',
    '26121916-F',
    '26121916-R',
    '26121917',
    '26121918',
    '26121919',
    '26121920',
    '26121921');


/* ---- 2. lis_worklists --------------------------------------------------- */
INSERT INTO lis_cache.lis_worklists
  (id, tenant_id, machine_id, device_model, barcode, suffix,
   patient_id, patient_name, patient_age, patient_gender,
   test_code, test_name, test_id, sample_type, priority, status, source)
VALUES

  -- A: the T1 tube - query served (rule exact), result files per target
  ('6d1a0000-0000-4000-8000-000000000001'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121910', NULL, 'P1010', 'DEMO,DIM01', 34, 'F', 'ALTI', 'ALT (SGPT)', '01a23900-0000-7000-8000-d1a00a000101'::uuid, 'serum', 'routine', 'pending', 'laravel'),
  -- B: single-test tube
  ('6d1a0000-0000-4000-8000-000000000002'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121911', NULL, 'P1011', 'DEMO,DIM02', 41, 'M', 'CRE2', 'Creatinine', '01a23900-0000-7000-8000-d1a00c000101'::uuid, 'serum', 'routine', 'pending', 'laravel'),
  -- C: multi-test tube (2 tests pushed, plasma + STAT -> type 2 / prio 1)
  ('6d1a0000-0000-4000-8000-000000000003'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121912', NULL, 'P1012', 'DEMO,DIM03', 29, 'F', 'ALTI', 'ALT (SGPT)', '01a23900-0000-7000-8000-d1a00a000101'::uuid, 'plasma', 'urgent', 'pending', 'laravel'),
  -- C: multi-test tube (2 tests pushed, plasma + STAT -> type 2 / prio 1)
  ('6d1a0000-0000-4000-8000-000000000004'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121912', NULL, 'P1012', 'DEMO,DIM03', 29, 'F', 'CRE2', 'Creatinine', '01a23900-0000-7000-8000-d1a00c000101'::uuid, 'plasma', 'urgent', 'pending', 'laravel'),
  -- D: exact-tube serve case of the harness (ALTI+CRE2 -> [ALTI, CRE2])
  ('6d1a0000-0000-4000-8000-000000000005'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121915', NULL, 'P1015', 'DEMO,DIM15', 50, 'M', 'ALTI', 'ALT (SGPT)', '01a23900-0000-7000-8000-d1a00a000101'::uuid, 'serum', 'routine', 'pending', 'laravel'),
  -- D: exact-tube serve case of the harness (ALTI+CRE2 -> [ALTI, CRE2])
  ('6d1a0000-0000-4000-8000-000000000006'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121915', NULL, 'P1015', 'DEMO,DIM15', 50, 'M', 'CRE2', 'Creatinine', '01a23900-0000-7000-8000-d1a00c000101'::uuid, 'serum', 'routine', 'pending', 'laravel'),
  -- E: no-suffix family tube - pushes the bare row PLUS every taught variant-barcode row (rule base+variants)
  ('6d1a0000-0000-4000-8000-000000000007'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121916', NULL, 'P1016', 'DEMO,FAM16', 46, 'F', 'ALTI', 'ALT (SGPT)', '01a23900-0000-7000-8000-d1a00a000101'::uuid, 'serum', 'routine', 'pending', 'laravel'),
  -- E: GLU family variant row (no-suffix tube 26121916 serves it)
  ('6d1a0000-0000-4000-8000-000000000008'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121916-F', NULL, 'P1016', 'DEMO,FAM16', 46, 'F', 'GLU-F', 'Glucose Fasting', '01a23900-0000-7000-8000-d1a00b000101'::uuid, 'serum', 'routine', 'pending', 'laravel'),
  -- E: GLU family variant row
  ('6d1a0000-0000-4000-8000-000000000009'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121916-R', NULL, 'P1016', 'DEMO,FAM16', 46, 'F', 'GLU-R', 'Glucose Random', '01a23900-0000-7000-8000-d1a00b000101'::uuid, 'serum', 'routine', 'pending', 'laravel'),
  -- E: GLU family variant row
  ('6d1a0000-0000-4000-8000-000000000010'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121916-1H', NULL, 'P1016', 'DEMO,FAM16', 46, 'F', 'GLU-1H', 'Glucose 1H', '01a23900-0000-7000-8000-d1a00b000101'::uuid, 'serum', 'routine', 'pending', 'laravel'),
  -- E: GLU family variant row
  ('6d1a0000-0000-4000-8000-000000000011'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121916-2H', NULL, 'P1016', 'DEMO,FAM16', 46, 'F', 'GLU-2H', 'Glucose 2H', '01a23900-0000-7000-8000-d1a00b000101'::uuid, 'serum', 'routine', 'pending', 'laravel'),
  -- F: base-storage rows - a mapped-suffix tube (26121917-1H) isolates GLU-1H + the other-family ALTI row, siblings never (rule base+suffix)
  ('6d1a0000-0000-4000-8000-000000000012'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121917', NULL, 'P1017', 'DEMO,FAM17', 52, 'M', 'GLU-F', 'Glucose Fasting', '01a23900-0000-7000-8000-d1a00b000101'::uuid, 'serum', 'routine', 'pending', 'laravel'),
  -- F: base-storage rows
  ('6d1a0000-0000-4000-8000-000000000013'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121917', NULL, 'P1017', 'DEMO,FAM17', 52, 'M', 'GLU-R', 'Glucose Random', '01a23900-0000-7000-8000-d1a00b000101'::uuid, 'serum', 'routine', 'pending', 'laravel'),
  -- F: base-storage rows
  ('6d1a0000-0000-4000-8000-000000000014'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121917', NULL, 'P1017', 'DEMO,FAM17', 52, 'M', 'GLU-1H', 'Glucose 1H', '01a23900-0000-7000-8000-d1a00b000101'::uuid, 'serum', 'routine', 'pending', 'laravel'),
  -- F: base-storage rows (other family)
  ('6d1a0000-0000-4000-8000-000000000015'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121917', NULL, 'P1017', 'DEMO,FAM17', 52, 'M', 'ALTI', 'ALT (SGPT)', '01a23900-0000-7000-8000-d1a00a000101'::uuid, 'serum', 'routine', 'pending', 'laravel'),
  -- G: paste-pending code (targets [] in the config) - result goes out as a passthrough row with null ids
  ('6d1a0000-0000-4000-8000-000000000016'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121918', NULL, 'P1018', 'DEMO,FAM18', 61, 'M', 'BUN', 'Urea (BUN)', NULL, 'serum', 'routine', 'pending', 'laravel'),
  -- H: variant-less family + the unmapped-suffix tube (26121919-X strips)
  ('6d1a0000-0000-4000-8000-000000000017'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121919', NULL, 'P1019', 'DEMO,FAM19', 45, 'F', 'CRE2', 'Creatinine', '01a23900-0000-7000-8000-d1a00c000101'::uuid, 'serum', 'routine', 'pending', 'laravel'),
  -- I: computed-only code - the download gate SKIPS it (channel null)
  ('6d1a0000-0000-4000-8000-000000000018'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121920', NULL, 'P1020', 'DEMO,GATE20', 39, 'M', 'LDLC', 'LDL Cholesterol', NULL, 'serum', 'routine', 'pending', 'laravel'),
  -- I: unknown code - the download gate SKIPS it (named in the warning)
  ('6d1a0000-0000-4000-8000-000000000019'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121920', NULL, 'P1020', 'DEMO,GATE20', 39, 'M', 'NOSUCH', 'Invalid demo test', NULL, 'serum', 'routine', 'pending', 'laravel'),
  -- I: the only downloadable row of the gate tube
  ('6d1a0000-0000-4000-8000-00000000001a'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121920', NULL, 'P1020', 'DEMO,GATE20', 39, 'M', 'ALTI', 'ALT (SGPT)', '01a23900-0000-7000-8000-d1a00a000101'::uuid, 'serum', 'routine', 'pending', 'laravel'),
  -- J: completed -> the query must NOT push again (plugin answers N)
  ('6d1a0000-0000-4000-8000-00000000001b'::uuid, '6d1a0000-0000-4000-8000-900000000001'::uuid, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121921', NULL, 'P1021', 'DEMO,DONE', 57, 'F', 'ALTI', 'ALT (SGPT)', '01a23900-0000-7000-8000-d1a00a000101'::uuid, 'serum', 'routine', 'completed', 'laravel')
;

/* ---- 3. lis_results ----------------------------------------------------- */
INSERT INTO lis_cache.lis_results
  (id, worklist_id, machine_id, device_model, barcode, test_code, run_id,
   result_data, raw_message, status, retry_count, max_retries,
   synced_at, sync_response, sync_error)
VALUES

  ('6d1a0000-0000-4000-8000-000000000001'::uuid, NULL, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121921', 'ALTI', 'DimensionEXL-1',
   '{"machine_id": "01a23811-0000-7000-8000-d1a00000e001", "api_key": "01a23810-0000-7000-8000-d1a00000e002", "directional": "bidirectional", "sample_type": "serum", "barcode": "26121921", "barcode_base": "26121921", "barcode_suffix": "", "device_model": "DimensionEXL", "date": "2026-12-05 10:29:19", "results": [{"code": "ALTI", "name": "ALT (SGPT)", "value": "72.00", "unit": "U/L", "flag": "", "status": "F", "numeric": true, "completed_at": "2026-12-05 10:29:19", "ref_range": "", "recheck": "0", "test_id": "01a23900-0000-7000-8000-d1a00a000101", "component_id": "01a23900-0000-7000-8000-d1a00a000201"}], "specimen": {"sample_type": "Serum", "priority": "Routine", "analysis_time": "2026-12-05 10:29:19", "instrument": "Dimension", "qc": false, "qc_test": "", "qc_lot": ""}, "patient": {"id": "P1021", "name": "DEMO,DONE"}, "barcode_candidates": ["26121921"]}'::jsonb,
   NULL, 'completed', 0, 5, NOW(), NULL, NULL),
  ('6d1a0000-0000-4000-8000-000000000002'::uuid, NULL, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121919', 'CRE2', 'DimensionEXL-2',
   '{"machine_id": "01a23811-0000-7000-8000-d1a00000e001", "api_key": "01a23810-0000-7000-8000-d1a00000e002", "directional": "bidirectional", "sample_type": "serum", "barcode": "26121919", "barcode_base": "26121919", "barcode_suffix": "", "device_model": "DimensionEXL", "date": "2026-12-05 10:31:44", "results": [{"code": "CRE2", "name": "Creatinine", "value": "0.59", "unit": "mg/dL", "flag": "", "status": "F", "numeric": true, "completed_at": "2026-12-05 10:31:44", "ref_range": "", "recheck": "0", "test_id": "01a23900-0000-7000-8000-d1a00c000101", "component_id": "01a23900-0000-7000-8000-d1a00c000201"}], "specimen": {"sample_type": "Serum", "priority": "Routine", "analysis_time": "2026-12-05 10:31:44", "instrument": "Dimension", "qc": false, "qc_test": "", "qc_lot": ""}, "patient": {"id": "P1019", "name": "DEMO,FAM19"}, "barcode_candidates": ["26121919"]}'::jsonb,
   NULL, 'completed', 0, 5, NULL, NULL, NULL)
;

/* ---- 4. lis_sync_state -------------------------------------------------- */
INSERT INTO lis_cache.lis_sync_state (device_model, last_pull_at, last_push_at)
VALUES ('DimensionEXL', NOW(), NOW())
ON CONFLICT (device_model) DO UPDATE SET last_pull_at = NOW(), last_push_at = NOW();
