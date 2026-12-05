// ==========================================================================
// DimensionEXL-hl7 - DESTINATION 1: TCP Sender (optional mirror)
// ==========================================================================
// This destination is an OPTIONAL result mirror and is OFF by default:
// its filter rule ('Only when mirror configured') passes only when STEP 3
// set channelMap 'mirror.send' = true, which happens only for RESULT
// messages when the CFG block in STEP 1 has MIRROR_HOST non-empty AND
// MIRROR_PORT > 0.
//
// When enabled it forwards the re-serialized ER7 of every ORU^R01 result
// message (template ${message.encodedData}, HL7 v2.x outbound encoder
// framing) to the configured host:port - e.g. a watching LIS or an
// integration test sink. It NEVER touches lis_cache and NEVER produces
// the analyzer's reply: the Dimension wire has no HL7 reply concept (the
// plugin owns it - Result Acceptance M-A already went out at the DLC
// layer).
//
// Change BOTH the CFG.MIRROR_HOST / MIRROR_PORT switch in STEP 1 AND the
// remoteAddress / remotePort on this connector when you enable mirroring.
//
// Nothing to compute at transform time - the template carries the payload:
return; // transformer step - the ${message.encodedData} template is what is sent
