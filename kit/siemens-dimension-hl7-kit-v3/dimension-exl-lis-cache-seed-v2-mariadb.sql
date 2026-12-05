/* ============================================================================
   dimension-exl-lis-cache-seed-v2-mariadb.sql   (V2 - 2026-12-05)
   ============================================================================
   Siemens Dimension EXL lis_cache - DEMO SEED v2 ("A to Z" scenario edition,
   TARGETS pattern + GENERIC SUFFIX families)

   Target      : MariaDB 11.x (project default; PG variant = ...-postgres.sql)
   Schema      : lis_cache   Tables: lis_worklists, lis_results, lis_sync_state
   Channel     : DimensionEXL-wl-tcp-menual-v2 (Mirth 4.5.2, bitdreamit-dimension
                 v2.2.0 transmission mode 'Siemens Dimension', TCP 6661)
   DDL source  : the SAME production pattern the ErbaXL / MaglumiX8 seeds ship
                 - this seed loads into the SAME lis_cache DB, next to them.

   Coexistence contract (SAME DB, DIFFERENT MARKERS):
     - every DIMENSION demo ROW ID carries the 6d1a0000 marker (ErbaXL uses
       5eed0000, MaglumiX8 uses 6eed0000), tenant_id likewise;
     - every DELETE below is scoped to the 6d1a0000 marker, OR
       device_model = 'DimensionEXL', OR this seed's EXPLICIT demo barcode
       list. Loading or unloading the other seeds never touches these rows
       and vice versa;
     - all three analyzers can be demoed on ONE server at the same time.

   BARCODE PATTERN (PN D00396 Sample # field = 12 chars max):
     8-digit base (261219XX) so base + suffix (26121916-1H) always fits.
     The suffix families are the GENERIC SUFFIX round: a NO-SUFFIX tube
     (26121916) pushes/serves the WHOLE family (bare rows + every taught
     variant-barcode row), a mapped-suffix tube (26121917-1H) isolates its
     variant, an unmapped suffix (-X) is stripped (variant-blind).

   CONTENTS: 21 worklist rows over 14 barcodes, 2 demo lis_results rows
   (1 awaiting push, 1 synced), lis_sync_state row for DimensionEXL.

   IDEMPOTENT: Section 1 deletes all 6d1a0000-marker rows + the explicit
   demo barcode list (including rows your own test runs created for them),
   then the seed is re-inserted. Re-run any time to restore a clean demo.

   HOW TO RUN (Windows - use one of these):
     load_seed.bat             <- finds mariadb.exe / mysql.exe
     python load_seed.py       <- pure-Python loader (pymysql)
   ============================================================================ */

SET NAMES utf8mb4;

/* ---- 0. SCHEMA (production pattern; no-op when the tables exist) ---------
   Identical DDL to the ErbaXL / MaglumiX8 seeds - same shared lis_cache
   schema. */
CREATE DATABASE IF NOT EXISTS lis_cache
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `lis_cache`.`lis_results` (
  `id` char(36) NOT NULL,
  `worklist_id` char(36) DEFAULT NULL,
  `machine_id` varchar(64) NOT NULL,
  `device_model` varchar(100) NOT NULL,
  `barcode` varchar(100) NOT NULL,
  `test_code` varchar(50) DEFAULT NULL,
  `run_id` varchar(64) DEFAULT NULL,
  `result_data` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL CHECK (json_valid(`result_data`)),
  `raw_message` longtext DEFAULT NULL,
  `status` varchar(20) NOT NULL DEFAULT 'completed',
  `retry_count` int(11) NOT NULL DEFAULT 0,
  `max_retries` int(11) NOT NULL DEFAULT 5,
  `synced_at` datetime DEFAULT NULL,
  `sync_response` longtext DEFAULT NULL,
  `sync_error` longtext DEFAULT NULL,
  `created_at` datetime NOT NULL DEFAULT current_timestamp(),
  `updated_at` datetime NOT NULL DEFAULT current_timestamp() ON UPDATE current_timestamp(),
  PRIMARY KEY (`id`),
  KEY `idx_lisres_synced` (`synced_at`,`retry_count`),
  KEY `idx_lisres_barcode` (`barcode`),
  KEY `idx_lisres_created` (`created_at`)
) ENGINE=MyISAM DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `lis_cache`.`lis_sync_state` (
  `device_model` varchar(100) NOT NULL,
  `last_pull_at` timestamp NULL DEFAULT NULL,
  `last_push_at` timestamp NULL DEFAULT NULL,
  `last_pull_count` int(11) NOT NULL DEFAULT 0,
  `last_push_count` int(11) NOT NULL DEFAULT 0,
  `last_pull_error` text DEFAULT NULL,
  `last_push_error` text DEFAULT NULL,
  `updated_at` timestamp NOT NULL DEFAULT current_timestamp(),
  PRIMARY KEY (`device_model`)
) ENGINE=MyISAM DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `lis_cache`.`lis_worklists` (
  `id` uuid NOT NULL,
  `tenant_id` uuid DEFAULT NULL,
  `device_model` varchar(100) NOT NULL,
  `machine_id` uuid DEFAULT NULL,
  `machine_mapping_id` uuid DEFAULT NULL,
  `barcode` varchar(100) NOT NULL,
  `receipt_barcode` varchar(50) DEFAULT NULL,
  `suffix` varchar(50) DEFAULT NULL,
  `lab_receipt_id` uuid DEFAULT NULL,
  `lab_test_id` uuid DEFAULT NULL,
  `test_sample_id` uuid DEFAULT NULL,
  `test_sample_item_id` uuid DEFAULT NULL,
  `test_id` uuid DEFAULT NULL,
  `patient_id` varchar(64) DEFAULT NULL,
  `patient_name` varchar(255) DEFAULT NULL,
  `patient_age` int(11) DEFAULT NULL,
  `patient_gender` varchar(10) DEFAULT NULL,
  `test_code` varchar(50) NOT NULL,
  `test_name` varchar(255) DEFAULT NULL,
  `sample_type` varchar(50) DEFAULT NULL,
  `tube_type` varchar(100) DEFAULT NULL,
  `timing` varchar(20) DEFAULT NULL,
  `priority` varchar(20) NOT NULL DEFAULT 'routine',
  `status` varchar(20) NOT NULL DEFAULT 'pending',
  `cancelled_reason` varchar(255) DEFAULT NULL,
  `collection_date` timestamp NULL DEFAULT NULL,
  `latest_result_id` uuid DEFAULT NULL,
  `result_count` int(11) NOT NULL DEFAULT 0,
  `source` varchar(20) NOT NULL DEFAULT 'laravel',
  `locked_by` varchar(100) DEFAULT NULL,
  `locked_at` timestamp NULL DEFAULT NULL,
  `started_at` timestamp NULL DEFAULT NULL,
  `completed_at` timestamp NULL DEFAULT NULL,
  `pushed_at` timestamp NULL DEFAULT NULL,
  `last_synced_at` timestamp NOT NULL DEFAULT current_timestamp(),
  `created_at` timestamp NOT NULL DEFAULT current_timestamp(),
  `updated_at` timestamp NOT NULL DEFAULT current_timestamp() ON UPDATE current_timestamp(),
  PRIMARY KEY (`id`),
  KEY `idx_liswl_device_barcode_status` (`device_model`,`barcode`,`status`),
  KEY `idx_liswl_status` (`status`),
  KEY `idx_liswl_test_sample_item` (`test_sample_item_id`),
  KEY `idx_liswl_last_synced` (`last_synced_at`),
  KEY `idx_liswl_barcode` (`barcode`)
) ENGINE=MyISAM DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


/* ---- 1. RESET demo rows (idempotent re-run, C1-SAFE, ErbaXL/Maglumi-safe) -
   Deletes (a) every row whose id carries the 6d1a0000 DIMENSION demo marker,
   (b) every row under device_model = 'DimensionEXL', (c) every row under the
   EXPLICIT demo barcode list below (including rows your own test runs
   created for them). NO blind LIKE wipes. */

DELETE FROM lis_cache.lis_results
 WHERE CAST(worklist_id AS CHAR) LIKE '6d1a0000%'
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
 WHERE CAST(id AS CHAR) LIKE '6d1a0000%'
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


/* ---- 2. lis_worklists: 21 demo rows over 14 barcodes -------------------
   Columns: id, tenant_id, machine_id, device_model, barcode, patient fields,
   test_code, test_name, test_id (the code's FIRST target test UUID -
   lis_sync_pull pattern), sample_type, priority, status, source.
   Instrument test spellings (ALTI / CRE2 / GLU / BUN) come from the
   MACHINE_CONFIG components - the download gate maps the LIS codes. */
INSERT INTO lis_cache.lis_worklists
  (id, tenant_id, machine_id, device_model, barcode, suffix,
   patient_id, patient_name, patient_age, patient_gender,
   test_code, test_name, test_id, sample_type, priority, status, source)
VALUES

  -- A: the T1 tube - query served (rule exact), result files per target
  ('6d1a0000-0000-4000-8000-000000000001', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121910', NULL, 'P1010', 'DEMO,DIM01', 34, 'F', 'ALTI', 'ALT (SGPT)', '01a23900-0000-7000-8000-d1a00a000101', 'serum', 'routine', 'pending', 'laravel'),
  -- B: single-test tube
  ('6d1a0000-0000-4000-8000-000000000002', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121911', NULL, 'P1011', 'DEMO,DIM02', 41, 'M', 'CRE2', 'Creatinine', '01a23900-0000-7000-8000-d1a00c000101', 'serum', 'routine', 'pending', 'laravel'),
  -- C: multi-test tube (2 tests pushed, plasma + STAT -> type 2 / prio 1)
  ('6d1a0000-0000-4000-8000-000000000003', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121912', NULL, 'P1012', 'DEMO,DIM03', 29, 'F', 'ALTI', 'ALT (SGPT)', '01a23900-0000-7000-8000-d1a00a000101', 'plasma', 'urgent', 'pending', 'laravel'),
  -- C: multi-test tube (2 tests pushed, plasma + STAT -> type 2 / prio 1)
  ('6d1a0000-0000-4000-8000-000000000004', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121912', NULL, 'P1012', 'DEMO,DIM03', 29, 'F', 'CRE2', 'Creatinine', '01a23900-0000-7000-8000-d1a00c000101', 'plasma', 'urgent', 'pending', 'laravel'),
  -- D: exact-tube serve case of the harness (ALTI+CRE2 -> [ALTI, CRE2])
  ('6d1a0000-0000-4000-8000-000000000005', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121915', NULL, 'P1015', 'DEMO,DIM15', 50, 'M', 'ALTI', 'ALT (SGPT)', '01a23900-0000-7000-8000-d1a00a000101', 'serum', 'routine', 'pending', 'laravel'),
  -- D: exact-tube serve case of the harness (ALTI+CRE2 -> [ALTI, CRE2])
  ('6d1a0000-0000-4000-8000-000000000006', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121915', NULL, 'P1015', 'DEMO,DIM15', 50, 'M', 'CRE2', 'Creatinine', '01a23900-0000-7000-8000-d1a00c000101', 'serum', 'routine', 'pending', 'laravel'),
  -- E: no-suffix family tube - pushes the bare row PLUS every taught variant-barcode row (rule base+variants)
  ('6d1a0000-0000-4000-8000-000000000007', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121916', NULL, 'P1016', 'DEMO,FAM16', 46, 'F', 'ALTI', 'ALT (SGPT)', '01a23900-0000-7000-8000-d1a00a000101', 'serum', 'routine', 'pending', 'laravel'),
  -- E: GLU family variant row (no-suffix tube 26121916 serves it)
  ('6d1a0000-0000-4000-8000-000000000008', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121916-F', NULL, 'P1016', 'DEMO,FAM16', 46, 'F', 'GLU-F', 'Glucose Fasting', '01a23900-0000-7000-8000-d1a00b000101', 'serum', 'routine', 'pending', 'laravel'),
  -- E: GLU family variant row
  ('6d1a0000-0000-4000-8000-000000000009', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121916-R', NULL, 'P1016', 'DEMO,FAM16', 46, 'F', 'GLU-R', 'Glucose Random', '01a23900-0000-7000-8000-d1a00b000101', 'serum', 'routine', 'pending', 'laravel'),
  -- E: GLU family variant row
  ('6d1a0000-0000-4000-8000-000000000010', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121916-1H', NULL, 'P1016', 'DEMO,FAM16', 46, 'F', 'GLU-1H', 'Glucose 1H', '01a23900-0000-7000-8000-d1a00b000101', 'serum', 'routine', 'pending', 'laravel'),
  -- E: GLU family variant row
  ('6d1a0000-0000-4000-8000-000000000011', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121916-2H', NULL, 'P1016', 'DEMO,FAM16', 46, 'F', 'GLU-2H', 'Glucose 2H', '01a23900-0000-7000-8000-d1a00b000101', 'serum', 'routine', 'pending', 'laravel'),
  -- F: base-storage rows - a mapped-suffix tube (26121917-1H) isolates GLU-1H + the other-family ALTI row, siblings never (rule base+suffix)
  ('6d1a0000-0000-4000-8000-000000000012', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121917', NULL, 'P1017', 'DEMO,FAM17', 52, 'M', 'GLU-F', 'Glucose Fasting', '01a23900-0000-7000-8000-d1a00b000101', 'serum', 'routine', 'pending', 'laravel'),
  -- F: base-storage rows
  ('6d1a0000-0000-4000-8000-000000000013', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121917', NULL, 'P1017', 'DEMO,FAM17', 52, 'M', 'GLU-R', 'Glucose Random', '01a23900-0000-7000-8000-d1a00b000101', 'serum', 'routine', 'pending', 'laravel'),
  -- F: base-storage rows
  ('6d1a0000-0000-4000-8000-000000000014', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121917', NULL, 'P1017', 'DEMO,FAM17', 52, 'M', 'GLU-1H', 'Glucose 1H', '01a23900-0000-7000-8000-d1a00b000101', 'serum', 'routine', 'pending', 'laravel'),
  -- F: base-storage rows (other family)
  ('6d1a0000-0000-4000-8000-000000000015', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121917', NULL, 'P1017', 'DEMO,FAM17', 52, 'M', 'ALTI', 'ALT (SGPT)', '01a23900-0000-7000-8000-d1a00a000101', 'serum', 'routine', 'pending', 'laravel'),
  -- G: paste-pending code (targets [] in the config) - result goes out as a passthrough row with null ids
  ('6d1a0000-0000-4000-8000-000000000016', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121918', NULL, 'P1018', 'DEMO,FAM18', 61, 'M', 'BUN', 'Urea (BUN)', NULL, 'serum', 'routine', 'pending', 'laravel'),
  -- H: variant-less family + the unmapped-suffix tube (26121919-X strips)
  ('6d1a0000-0000-4000-8000-000000000017', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121919', NULL, 'P1019', 'DEMO,FAM19', 45, 'F', 'CRE2', 'Creatinine', '01a23900-0000-7000-8000-d1a00c000101', 'serum', 'routine', 'pending', 'laravel'),
  -- I: computed-only code - the download gate SKIPS it (channel null)
  ('6d1a0000-0000-4000-8000-000000000018', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121920', NULL, 'P1020', 'DEMO,GATE20', 39, 'M', 'LDLC', 'LDL Cholesterol', NULL, 'serum', 'routine', 'pending', 'laravel'),
  -- I: unknown code - the download gate SKIPS it (named in the warning)
  ('6d1a0000-0000-4000-8000-000000000019', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121920', NULL, 'P1020', 'DEMO,GATE20', 39, 'M', 'NOSUCH', 'Invalid demo test', NULL, 'serum', 'routine', 'pending', 'laravel'),
  -- I: the only downloadable row of the gate tube
  ('6d1a0000-0000-4000-8000-00000000001a', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121920', NULL, 'P1020', 'DEMO,GATE20', 39, 'M', 'ALTI', 'ALT (SGPT)', '01a23900-0000-7000-8000-d1a00a000101', 'serum', 'routine', 'pending', 'laravel'),
  -- J: completed -> the query must NOT push again (plugin answers N)
  ('6d1a0000-0000-4000-8000-00000000001b', '6d1a0000-0000-4000-8000-900000000001', '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121921', NULL, 'P1021', 'DEMO,DONE', 57, 'F', 'ALTI', 'ALT (SGPT)', '01a23900-0000-7000-8000-d1a00a000101', 'serum', 'routine', 'completed', 'laravel')
;

/* ---- 3. lis_results: 2 demo rows (sync-state scenarios) ----------------
   result_data = the channel payload pattern (ONE row per MACHINE_CONFIG
   target, scalar test_id + component_id per row + the Dimension 'specimen'
   block). Row 1 = already synced; row 2 = awaiting lis_sync_push.

INSERT INTO lis_cache.lis_results
  (id, worklist_id, machine_id, device_model, barcode, test_code, run_id, result_data, raw_message, status, retry_count, max_retries, synced_at, sync_response, sync_error)
VALUES
  ('6d1a0000-0000-4000-8000-000000000001', NULL, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121921', 'ALTI', 'DimensionEXL-1',
   '{"machine_id": "01a23811-0000-7000-8000-d1a00000e001", "api_key": "01a23810-0000-7000-8000-d1a00000e002", "directional": "bidirectional", "sample_type": "serum", "barcode": "26121921", "barcode_base": "26121921", "barcode_suffix": "", "device_model": "DimensionEXL", "date": "2026-12-05 10:29:19", "results": [{"code": "ALTI", "name": "ALT (SGPT)", "value": "72.00", "unit": "U/L", "flag": "", "status": "F", "numeric": true, "completed_at": "2026-12-05 10:29:19", "ref_range": "", "recheck": "0", "test_id": "01a23900-0000-7000-8000-d1a00a000101", "component_id": "01a23900-0000-7000-8000-d1a00a000201"}], "specimen": {"sample_type": "Serum", "priority": "Routine", "analysis_time": "2026-12-05 10:29:19", "instrument": "Dimension", "qc": false, "qc_test": "", "qc_lot": ""}, "patient": {"id": "P1021", "name": "DEMO,DONE"}, "barcode_candidates": ["26121921"]}',
   NULL, 'completed', 0, 5, NOW(), NULL, NULL),
  ('6d1a0000-0000-4000-8000-000000000002', NULL, '01a23811-0000-7000-8000-d1a00000e001', 'DimensionEXL', '26121919', 'CRE2', 'DimensionEXL-2',
   '{"machine_id": "01a23811-0000-7000-8000-d1a00000e001", "api_key": "01a23810-0000-7000-8000-d1a00000e002", "directional": "bidirectional", "sample_type": "serum", "barcode": "26121919", "barcode_base": "26121919", "barcode_suffix": "", "device_model": "DimensionEXL", "date": "2026-12-05 10:31:44", "results": [{"code": "CRE2", "name": "Creatinine", "value": "0.59", "unit": "mg/dL", "flag": "", "status": "F", "numeric": true, "completed_at": "2026-12-05 10:31:44", "ref_range": "", "recheck": "0", "test_id": "01a23900-0000-7000-8000-d1a00c000101", "component_id": "01a23900-0000-7000-8000-d1a00c000201"}], "specimen": {"sample_type": "Serum", "priority": "Routine", "analysis_time": "2026-12-05 10:31:44", "instrument": "Dimension", "qc": false, "qc_test": "", "qc_lot": ""}, "patient": {"id": "P1019", "name": "DEMO,FAM19"}, "barcode_candidates": ["26121919"]}',
   NULL, 'completed', 0, 5, NULL, NULL, NULL)
;

/* ---- 4. lis_sync_state ------------------------------------------------- */
INSERT INTO lis_cache.lis_sync_state (device_model, last_pull_at, last_push_at)
VALUES ('DimensionEXL', NOW(), NOW())
ON DUPLICATE KEY UPDATE last_pull_at = NOW(), last_push_at = NOW();
