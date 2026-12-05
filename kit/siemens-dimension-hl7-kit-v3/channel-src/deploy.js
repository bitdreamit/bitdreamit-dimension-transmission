// ==========================================================================
// DimensionEXL-hl7 - DEPLOY (v2.0, rev 1 - MAGLUMI PATTERN rebuild)
// ==========================================================================
// Mirth runs this script in its OWN scope at deploy time: the source
// transformer's per-message variables (the config objects in STEP 1) DO
// NOT exist here. Every value below is inlined by the builder from the
// shipped STEP 1 config - after editing STEP 1 this text is NOT refreshed
// by a re-import; regenerate the channel XML
// (scripts/build_channel_xml_v2.py).
logger.info('[DimensionEXL] deployed DimensionEXL-wl-tcp-menual-v2 (rev 1)'
    + ' - MAGLUMI PATTERN rebuild: body = MaglumiX8-wl-tcp-menual-v5 skeleton,'
    + ' wire dialect = Siemens PN D00396 via the bitdreamit-dimension v2.2.0'
    + ' transmission mode (TCP Listener 6661; direct TCP or RS232 through a USR'
    + ' serial-to-TCP converter); the PLUGIN owns the wire: DLC ACK/NAK + auto'
    + ' Result Acceptance M-A + auto Poll Response, and converts R->ORU^R01,'
    + ' C->ORU^R01 (CALIBRATION), I->QRY^A19, M->ACK^D01'
    + ' (messageOutputFormat=HL7_V2, source inbound HL7V2);'
    + ' NO HL7 custom response (responseVariable None) - the plugin ACKed at'
    + ' the DLC layer;'
    + ' QRY^A19 pushes served worklist rows into DimensionOrderRegistry (key'
    + ' default) - the plugin answers the instrument\'s next poll with the D'
    + ' frame; ACK^D01 MSA|AA confirms the registry order and flips the rows to'
    + ' processing, MSA|AE requeues (M-R reason logged loudly);'
    + ' GENERIC SUFFIX round: families learned from the config, no-suffix tube'
    + ' = whole family (order base+variants, result fan-out), mapped suffix'
    + ' isolates, download gate skips unknown/computed-only codes;'
    + ' TARGETS pattern kept: one payload row per target {test_id, component_id};'
    + ' shipped config: machine_id 01a23811-0000-7000-8000-d1a00000e001,'
    + ' 8 component(s), serve_orders true, manual_barcode_expand true'
    + ' (parity switch, no-op in the Dimension flow);'
    + ' mirror destination: OFF unless MIRROR_HOST / MIRROR_PORT are set in'
    + ' STEP 1 (shipped default: OFF, placeholder 127.0.0.1:6663);'
    + ' lis_cache DB flavor: transformer STEP 1 block (DB_FLAVOR);'
    + ' all values above are build-time literals - the deploy script'
    + ' cannot read transformer scope.');
return;
