#!/usr/bin/env python3
"""
build_channel_xml_v2.py - Siemens Dimension channel, MAGLUMI PATTERN rebuild.

Body  : MaglumiX8-wl-tcp-menual-v5.xml  (the proven fleet-pattern skeleton the
        user asked for: STEP 1 CFG+MACHINE_CONFIG+parse -> STEP 2 serve ->
        STEP 3 mapping -> lis_cache DB Writer -> TCP Sender optional mirror)
Dialect: Dimention_HL7_TCP-claude.xml   (the live-validated Dimension parts:
        DimensionTransmissionModeProperties block, registry-based STEP 2,
        ORU^R01 STEP 3, deploy/undeploy)

Output : channel/DimensionEXL-wl-tcp-menual-v2.xml
         id    d1a00002-0000-4000-8000-00000000d002  (v1 lineage: ...d001)
         rev   1,  listener 6661,  responseVariable None
         v3   : UUID-safe identity pass - shipped MACHINE_CONFIG / deploy ids
                are valid RFC UUIDs (MariaDB native `uuid` columns reject
                token-style ids with error 1292 - kit v2 loader regression)

The script does surgical, asserted string replacements - never a rewrite -
so the Maglumi pattern skeleton survives byte-for-byte outside the dialect
blocks. Run from the kit root:  python3 scripts/build_channel_xml_v2.py
"""
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

KIT_ROOT = Path(__file__).resolve().parent.parent
MAGLUMI_XML = Path("/home/z/my-project/scripts/kit_inspect/maglumi/"
                   "maglumi-x8-hl7-demo-v5/channel/MaglumiX8-wl-tcp-menual-v5.xml")
CLAUDE_XML = Path("/home/z/my-project/upload/Dimention_HL7_TCP-claude.xml")
OUT_PATH = KIT_ROOT / "channel" / "DimensionEXL-wl-tcp-menual-v2.xml"

NEW_ID = "d1a00002-0000-4000-8000-00000000d002"
NEW_NAME = "DimensionEXL-wl-tcp-menual-v2"
NEW_REVISION = "1"
NEW_PORT = "6661"
MIRROR_PLACEHOLDER_PORT = "6663"

NEW_DESCRIPTION = (
    "Siemens Dimension EXL with LM fully-auto chemistry analyzer - native PN D00396 "
    "host interface over the bitdreamit-dimension v2.2.0 transmission mode on TCP 6661 "
    "(direct TCP, or RS232 through a USR serial-to-TCP converter). LIS = server / "
    "instrument = client; the PLUGIN owns the wire: DLC ACK/NAK (Add-Mod-256 checksum, "
    "max 4 retransmissions, symmetric), auto Result Acceptance M-A, auto Poll Response "
    "(D from the DimensionOrderRegistry / N), auto ENQ-ACK, and the HL7 conversion "
    "(R-&gt;ORU^R01, C-&gt;ORU^R01 CALIBRATION, I-&gt;QRY^A19, M-&gt;ACK^D01) - this channel sees "
    "standard HL7 v2.5.1 ER7 (HL7V2 data types). v2 = MAGLUMI PATTERN rebuild "
    "(requirement: Siemens Dimension like Maglumi pattern, but transmission mode "
    "Dimension): the channel body is the MaglumiX8-wl-tcp-menual-v5 skeleton verbatim - "
    "STEP 1 CFG + MACHINE_CONFIG + HL7 parse + mode detection, STEP 2 serve cascade + "
    "order download, STEP 3 mapping engine + Laravel payload, &apos;lis_cache DB Writer&apos; "
    "(queue ON, idempotent run_id), &apos;TCP Sender (optional mirror)&apos; (filter OFF) - with "
    "ONLY the wire dialect swapped: source transmission mode MLLP -&gt; "
    "DimensionTransmissionModeProperties (pluginPointName &apos;Siemens Dimension&apos;, "
    "messageOutputFormat HL7_V2, source inbound HL7V2), responseVariable None (NO HL7 "
    "custom response: the plugin ACKed and accepted everything at the DLC layer), "
    "listener 3607 -&gt; 6661. Same lis_cache DB as the ErbaXL / MaglumiX8 channels - "
    "different device_model (&apos;DimensionEXL&apos;) and different demo barcodes, so all "
    "analyzers coexist in one schema. Machine-config generation (ErbaXL v15 / Pentra 400 "
    "v6 / MaglumiX8 v5 parity): GENERIC SUFFIX round - tube-suffix families learned from "
    "the MACHINE_CONFIG components (a NO-SUFFIX tube targets the WHOLE family on BOTH "
    "sides: order side pushes the bare rows PLUS every taught variant barcode, result "
    "side fans a bare family code out to every variant row, each carrying its OWN code, "
    "unit conversion and targets ({ test_id, component_id }); a mapped suffix isolates "
    "its variant; a bare code on a SUFFIXED tube is remapped to the variant the tube "
    "names - mislabel protection; adding a component { code:&apos;X&apos;, suffix:&apos;X-y&apos; } "
    "teaches the whole pattern with no code edit); TARGETS pattern: one payload row PER "
    "TARGET with BOTH ids so Laravel binds results with no lookup; download gate skips "
    "unknown/computed-only worklist codes; honesty policy names unmapped codes "
    "(zero data loss passthrough). STEP 2 is the Dimension bidirectional bridge: QRY^A19 "
    "(from the I frame, barcode in PID-3.1 / QRD-8) reads lis_cache.lis_worklists for the "
    "barcode candidates, applies the serve cascade + download gate and pushes the order "
    "INTO DimensionOrderRegistry (key default) - the plugin serves it on the "
    "instrument&apos;s next poll (1 s post-download cycle, p.1-24); ACK^D01 MSA|AA confirms "
    "the order and flips the served rows to processing, MSA|AE requeues with a loud "
    "reason log. STEP 3 maps ORU^R01 results (barcode = OBR-4.1, the Sample #; QC "
    "composites &lt;test&gt;^&lt;lot&gt;^CAL from OBR-4.2 CALIBRATION) through MACHINE_CONFIG and "
    "builds the SAME Laravel payload shape as the ErbaXL/MaglumiX8 channels plus the "
    "Dimension &apos;specimen&apos; block (sample type / priority / analysis time from the NTE "
    "trace rows and OBR-22). The lis_cache DB Writer queues rows idempotently by run_id "
    "&apos;DimensionEXL-&amp;lt;MSH-10&amp;gt;&apos; (wire-replay safe), completes the matched worklist "
    "rows per test and never calls Laravel directly. Offline-safe. Bundle: "
    "siemens-dimension-hl7-kit-v3 (LOGIC v2, scenarios v2, FIX-NOTES v1+v2, runner, "
    "simulator, mock channel, seed SQL, loaders, live test T0-T11, TCP + RS232-to-TCP "
    "guides, MAGLUMI-PATTERN-TO-DIMENSION map)."
)

NEW_DEPLOY = """// ==========================================================================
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
    + ' default) - the plugin answers the instrument\\'s next poll with the D'
    + ' frame; ACK^D01 MSA|AA confirms the registry order and flips the rows to'
    + ' processing, MSA|AE requeues (M-R reason logged loudly);'
    + ' GENERIC SUFFIX round: families learned from the config, no-suffix tube'
    + ' = whole family (order base+variants, result fan-out), mapped suffix'
    + ' isolates, download gate skips unknown/computed-only codes;'
    + ' TARGETS pattern kept: one payload row per target {test_id, component_id};'
    + ' shipped config: machine_id 01a23811-0000-7000-8000-d1a00000e001,'
    + ' __NCOMP__ component(s), serve_orders true, manual_barcode_expand true'
    + ' (parity switch, no-op in the Dimension flow);'
    + ' mirror destination: OFF unless MIRROR_HOST / MIRROR_PORT are set in'
    + ' STEP 1 (shipped default: OFF, placeholder 127.0.0.1:__MPORT__);'
    + ' lis_cache DB flavor: transformer STEP 1 block (DB_FLAVOR);'
    + ' all values above are build-time literals - the deploy script'
    + ' cannot read transformer scope.');
return;
"""

NEW_UNDEPLOY = """// This script executes once when the channel is undeployed.
// You only have access to the globalMap and globalChannelMap here to
// persist data. The DimensionOrderRegistry lives in the JVM and SURVIVES
// an undeploy (it is keyed in the global map scope of the plugin) - if you
// want a clean bench after undeploy, restart Mirth or re-deploy with the
// test deploy script that re-seeds demo orders (dimension_live_test.py
// --print-deploy-script).
return;
"""


def esc(text: str) -> str:
    """Escape plain text the way the Mirth exports do (XStream style)."""
    return (text.replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;")
                .replace('"', "&quot;")
                .replace("'", "&apos;"))


def assert_count(text: str, needle: str, expected: int, what: str):
    n = text.count(needle)
    if n != expected:
        raise SystemExit(f"FAIL pre-check [{what}]: found {n}x, expected {expected}x: {needle[:90]!r}")


def main():
    body = MAGLUMI_XML.read_text(encoding="utf-8")
    claude = CLAUDE_XML.read_text(encoding="utf-8")

    # ---- pull the validated Dimension dialect pieces from the claude file ----
    croot = ET.fromstring(claude)
    cscripts = [el.text or "" for el in croot.iter("script")]
    if len(cscripts) != 7:
        raise SystemExit(f"FAIL: claude script count {len(cscripts)} != 7")

    # raw transmission block (source connector) from the claude file, verbatim
    m = re.search(
        r'      <transmissionModeProperties class="com\.bitdreamit\.connect\.plugins\.'
        r'transmission\.dimension\.shared\.DimensionTransmissionModeProperties">.*?'
        r"</transmissionModeProperties>\n",
        claude, re.S)
    if not m:
        raise SystemExit("FAIL: Dimension transmission block not found in claude XML")
    dim_block = m.group(0)

    step2_name = next(el.text for el in croot.iter("name")
                      if (el.text or "").startswith("STEP 2 - QRY"))
    step3_name = next(el.text for el in croot.iter("name")
                      if (el.text or "").startswith("STEP 3 - ORU"))
    c_undeploy = (croot.find("undeployScript").text or "").strip()

    # ---- v2 head normalisation of the script bodies ------------------------
    def v2ize(s: str) -> str:
        s = s.replace("dimension-exl-hl7-kit-v1", "siemens-dimension-hl7-kit-v3")
        s = s.replace("(v1.0 - ", "(v2.0 - ")
        return s

    scripts_v2 = [v2ize(s) for s in cscripts]

    # deploy script: fresh v2 text, with build-time literals inlined
    step1 = scripts_v2[0]
    mc_region = step1[step1.index("MACHINE_CONFIG"):]
    n_comp = len(re.findall(r"\{ name: '[^']*', code: '", mc_region))
    deploy_v2 = NEW_DEPLOY.replace("__NCOMP__", str(n_comp)) \
                          .replace("__MPORT__", MIRROR_PLACEHOLDER_PORT)

    # ---- surgical replacements on the Maglumi body -------------------------
    t = body

    # 1. identity
    assert_count(t, "<id>2aa8d00f-e880-4c62-97bb-8c0357f80662</id>", 1, "maglumi id")
    t = t.replace("<id>2aa8d00f-e880-4c62-97bb-8c0357f80662</id>", f"<id>{NEW_ID}</id>")

    assert_count(t, "<name>MaglumiX8-wl-tcp-menual-v5</name>", 1, "maglumi name")
    t = t.replace("<name>MaglumiX8-wl-tcp-menual-v5</name>", f"<name>{NEW_NAME}</name>")

    assert_count(t, "<revision>15</revision>", 1, "maglumi revision")
    t = t.replace("<revision>15</revision>", f"<revision>{NEW_REVISION}</revision>")

    m = re.search(r"  <description>.*?</description>\n", t, re.S)
    if not m:
        raise SystemExit("FAIL: Maglumi description element not found")
    t = t[:m.start()] + f"  <description>{NEW_DESCRIPTION}</description>\n" + t[m.end():]

    # 2. listener port (source connector only - 3607 appears once as a <port>)
    assert_count(t, "<port>3607</port>", 1, "listener port 3607")
    t = t.replace("<port>3607</port>", f"<port>{NEW_PORT}</port>")

    # 3. responseVariable: Maglumi custom response -> None (plugin owns the wire)
    assert_count(t, "<responseVariable>Auto-generate (After source transformer)</responseVariable>",
                 1, "responseVariable")
    t = t.replace("<responseVariable>Auto-generate (After source transformer)</responseVariable>",
                  "<responseVariable>None</responseVariable>")

    # 4. transmission mode block (source connector instance = 6-space indent;
    #    the mirror destination's MLLP block is indented deeper and survives)
    mllp_src = (
        '      <transmissionModeProperties class="com.mirth.connect.plugins.mllpmode.MLLPModeProperties">\n'
        "        <pluginPointName>MLLP</pluginPointName>\n"
        "        <startOfMessageBytes>0B</startOfMessageBytes>\n"
        "        <endOfMessageBytes>1C0D</endOfMessageBytes>\n"
        "        <useMLLPv2>false</useMLLPv2>\n"
        "        <ackBytes>06</ackBytes>\n"
        "        <nackBytes>15</nackBytes>\n"
        "        <maxRetries>2</maxRetries>\n"
        "      </transmissionModeProperties>\n")
    assert_count(t, mllp_src, 1, "source MLLP block")
    t = t.replace(mllp_src, dim_block)

    # 5. mirror destination placeholder port (destination remotePort 3610)
    assert_count(t, "<remotePort>3610</remotePort>", 1, "mirror placeholder port")
    t = t.replace("<remotePort>3610</remotePort>",
                  f"<remotePort>{MIRROR_PLACEHOLDER_PORT}</remotePort>")

    # 6. STEP names
    assert_count(t, "<name>STEP 2 - TSREQ -&gt; OML^O33 Order Download (Bidirectional)</name>",
                 1, "maglumi STEP 2 name")
    t = t.replace("<name>STEP 2 - TSREQ -&gt; OML^O33 Order Download (Bidirectional)</name>",
                  f"<name>{esc(step2_name)}</name>")
    assert_count(t, "<name>STEP 3 - OUL^R22 Result Upload -&gt; Mapping Engine -&gt; Laravel Payload</name>",
                 1, "maglumi STEP 3 name")
    t = t.replace("<name>STEP 3 - OUL^R22 Result Upload -&gt; Mapping Engine -&gt; Laravel Payload</name>",
                  f"<name>{esc(step3_name)}</name>")

    # 7. the seven script bodies, in document order
    spans = list(re.finditer(r"<script>(.*?)</script>", t, re.S))
    if len(spans) != 7:
        raise SystemExit(f"FAIL: body script span count {len(spans)} != 7")
    out, idx = [], 0
    for i, sp in enumerate(spans):
        out.append(t[idx:sp.start()])
        out.append("<script>" + esc(scripts_v2[i]) + "</script>")
        idx = sp.end()
    out.append(t[idx:])
    t = "".join(out)

    # 8. deploy / undeploy
    m = re.search(r"  <deployScript>.*?</deployScript>\n", t, re.S)
    if not m:
        raise SystemExit("FAIL: deployScript element not found")
    t = t[:m.start()] + "  <deployScript>" + esc(deploy_v2) + "</deployScript>\n" + t[m.end():]

    m = re.search(r"  <undeployScript>.*?</undeployScript>\n", t, re.S)
    if not m:
        raise SystemExit("FAIL: undeployScript element not found")
    t = t[:m.start()] + "  <undeployScript>" + esc(c_undeploy) + "</undeployScript>\n" + t[m.end():]

    # 8.5 UUID-safe identity pass (kit v3 regression fix): the claude-dialect
    #    scripts carry token-style demo ids ('...-dimensionex01',
    #    '...-dimalt000101') which MariaDB's native `uuid` columns reject with
    #    error 1292 (lis_worklists.machine_id / test_id). Rewrite them to the
    #    valid RFC UUID identities shared with the v3 seed SQL so seed rows,
    #    payload JSON and MACHINE_CONFIG all agree. (d1a ~ "dim", e001 ~ EXL-01,
    #    a = ALT, c = CRE, b = blood glucose; tails 000101/000201/... kept.)
    ID_MAP = [
        ("01a23811-0000-7000-8000-dimensionex01",
         "01a23811-0000-7000-8000-d1a00000e001"),
        ("01a23810-0000-7000-8000-dimensionex02",
         "01a23810-0000-7000-8000-d1a00000e002"),
        ("dimalt", "d1a00a"),
        ("dimcre", "d1a00c"),
        ("dimglu", "d1a00b"),
    ]
    for _old, _new in ID_MAP:
        t = t.replace(_old, _new)

    # 9. exportData timestamp -> build time (timezone element kept)
    now_ms = str(int(time.time() * 1000))
    t = re.sub(r"<time>\d+</time>", f"<time>{now_ms}</time>", t, count=1)

    # ---- post-build assertions --------------------------------------------
    root = ET.fromstring(t)  # raises if not well-formed
    if root.tag != "channel" or root.get("version") != "4.5.2":
        raise SystemExit("FAIL: root element wrong")
    checks = {
        f"<id>{NEW_ID}</id>": 1,
        f"<name>{NEW_NAME}</name>": 1,
        f"<revision>{NEW_REVISION}</revision>": 1,
        f"<port>{NEW_PORT}</port>": 1,
        "<responseVariable>None</responseVariable>": 1,
        'pluginPointName>Siemens Dimension<': 1,
        "<messageOutputFormat>HL7_V2</messageOutputFormat>": 1,
        "<inboundDataType>HL7V2</inboundDataType>": 5,  # src + mirror t/rt + writer t/rt
        "<orderQueueKey>default</orderQueueKey>": 1,
        'class="com.mirth.connect.plugins.mllpmode.MLLPModeProperties"': 1,  # mirror MLLP survives
        "DimensionOrderRegistry": 10,  # STEP 2 + STEP 3 + deploy + undeploy references
        "01a23811-0000-7000-8000-d1a00000e001": 2,  # MACHINE_CONFIG + deploy literal (valid UUID)
        "01a23810-0000-7000-8000-d1a00000e002": 1,  # MACHINE_CONFIG api_key (valid UUID)
    }
    for needle, expected in checks.items():
        assert_count(t, needle, expected, f"post-build {needle[:60]!r}")

    forbidden = ["MaglumiX8-wl-tcp-menual", "<port>3607</port>",
                 "MLLPModeProperties\\\">\n        <pluginPointName>MLLP</pluginPointName>\\n        <startOfMessageBytes>0B"]
    # source MLLP must be gone; only the mirror (deeper indent) may remain
    if t.count('<transmissionModeProperties class="com.mirth.connect.plugins.mllpmode.MLLPModeProperties">') != 1:
        raise SystemExit("FAIL: mirror MLLP count != 1")
    if "<port>3607</port>" in t:
        raise SystemExit("FAIL: 3607 residue")
    if "TSREQ" in re.search(r"<name>STEP 2[^<]*</name>", t).group(0):
        raise SystemExit("FAIL: TSREQ residue in STEP 2 name")
    for banned in ["2aa8d00f-e880-4c62-97bb-8c0357f80662",
                   "dimensionex01", "dimensionex02",
                   "dimalt", "dimcre", "dimglu"]:
        if banned in t:
            raise SystemExit(f"FAIL: residue {banned}")

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(t, encoding="utf-8")
    print(f"built {OUT_PATH} ({len(t)} bytes)")
    print(f"  id={NEW_ID}  name={NEW_NAME}  rev={NEW_REVISION}  port={NEW_PORT}")
    print(f"  transmission=DimensionTransmissionModeProperties (Siemens Dimension, HL7_V2)")
    print(f"  responseVariable=None  mirror_placeholder={MIRROR_PLACEHOLDER_PORT}")
    print(f"  scripts swapped: 7 (claude dialect, v2 heads)  components={n_comp}")


if __name__ == "__main__":
    main()
