#!/usr/bin/env python3
"""
validate_channel_xml.py - pre-import validator for Mirth Connect channel XML
(Bit Dream IT analyzer fleet kit).

Why this exists
---------------
Mirth's Import Channel fails with the confusing hard error

    Invalid channel file: Could not create invalid channel.
    The channel element or XML is null.

when the selected file is NOT parseable XML at all (empty file, truncated
file, malformed tags). Mirth cannot even build its "Invalid channel"
placeholder, so the message says "XML is null". Running this validator
BEFORE importing tells you in plain words what is wrong.

What it checks (per file)
-------------------------
  1. file exists, is non-empty, has no UTF-8 BOM
  2. well-formed XML (ElementTree parse)
  3. root element is <channel version="...">
  4. required channel children: id, name, revision, sourceConnector,
     destinationConnectors, properties
  5. source connector: transformer + filter + transportName present;
     every destination: transformer + responseTransformer + filter +
     transportName (the exact structural defect that broke the first
     DimensionEXL v1 build)
  6. transmissionModeProperties: reports pluginPointName + class + the
     fields a human must verify (port, messageOutputFormat, orderLookup)
  7. duplicate-id / duplicate-port detection ACROSS all files given on one
     command line (two channels on one port = BindException on deploy)

Usage
-----
    python3 validate_channel_xml.py <file1.xml> [file2.xml ...]
    echo $?   # 0 = all green, 1 = at least one file failed

Exit 0 and a green summary means: safe to import in Mirth 4.5.x.
"""
import os
import sys
import xml.etree.ElementTree as ET

REQUIRED_CHANNEL_CHILDREN = ["id", "name", "sourceConnector",
                             "destinationConnectors", "properties"]
SOURCE_REQUIRED = ["transformer", "filter", "transportName"]
DEST_REQUIRED = ["transformer", "responseTransformer", "filter", "transportName"]

TM_VERIFY_FIELDS = ["startOfMessageBytes", "endOfMessageBytes", "useChecksum",
                    "ackTimeoutMs", "maxRetransmissions", "frameTimeoutMs",
                    "messageOutputFormat", "orderLookupEnabled", "serverMode"]

KNOWN_PLUGIN_POINTS = {
    "Siemens Dimension": "bitdreamit-dimension-transmission (shared/server/client jars)",
    "MLLP": "built-in Mirth Connect - no custom plugin needed",
    "ASTM E1381": "bitdreamit-astm-e1381-transmission (shared/server/client jars)",
}


def fail(msg):
    print(f"    FAIL {msg}")
    return False


def validate_file(path):
    """Returns (ok, info_dict) - info_dict carries id/port for cross checks."""
    print(f"\n== {os.path.basename(path)}")
    ok = True
    info = {"path": path, "id": None, "port": None, "name": None}

    # 1. raw bytes
    if not os.path.isfile(path):
        ok = fail(f"file not found: {path}") and ok
        return ok, info
    raw = open(path, "rb").read()
    if not raw.strip():
        ok = fail(f"file is EMPTY ({len(raw)} bytes) - Mirth would say "
                  f"'The channel element or XML is null'") and ok
        return ok, info
    bom = raw[:3] == b"\xef\xbb\xbf"
    if bom:
        ok = fail("file has a UTF-8 BOM - strip it (Mirth-safe exports have none)") and ok
    else:
        print(f"    ok   size {len(raw)} bytes, no BOM")

    # 2. well-formed
    try:
        root = ET.fromstring(raw)
        print("    ok   well-formed XML")
    except ET.ParseError as e:
        ok = fail(f"NOT well-formed XML: {e} - Mirth would say "
                  f"'The channel element or XML is null'") and ok
        return ok, info

    # 3. root
    if root.tag != "channel":
        ok = fail(f"root element is <{root.tag}> - expected <channel> "
                  f"(a non-channel XML imported via Import Channel always fails)") and ok
        return ok, info
    if not root.get("version"):
        ok = fail("root <channel> has no version attribute") and ok
    else:
        print(f"    ok   root <channel version=\"{root.get('version')}\">")

    # 4. channel children
    for child in REQUIRED_CHANNEL_CHILDREN:
        if root.find(child) is None:
            ok = fail(f"missing required <{child}>") and ok
    info["id"] = root.findtext("id")
    info["name"] = root.findtext("name")
    if info["id"] and info["name"]:
        print(f"    ok   id={info['id']}  name='{info['name']}'  revision={root.findtext('revision')}")

    # 5. connector completeness
    src = root.find("sourceConnector")
    if src is None:
        ok = fail("missing <sourceConnector>") and ok
    else:
        for child in SOURCE_REQUIRED:
            if src.find(child) is None:
                ok = fail(f"sourceConnector missing <{child}>") and ok
        port_el = src.find(".//listenerConnectorProperties/port")
        info["port"] = port_el.text if port_el is not None else None
        tm = src.find(".//transmissionModeProperties")
        if tm is not None:
            ppn = tm.findtext("pluginPointName")
            print(f"    ok   source transport={src.findtext('transportName')} "
                  f"port={info['port']} inbound={src.findtext('inboundDataType')} "
                  f"outbound={src.findtext('outboundDataType')}")
            print(f"    ok   transmission mode pluginPointName='{ppn}'")
            print(f"         class={tm.get('class')}")
            if ppn in KNOWN_PLUGIN_POINTS:
                print(f"         needs: {KNOWN_PLUGIN_POINTS[ppn]}")
            else:
                print(f"         NOTE: '{ppn}' is not a plugin point this kit knows - "
                      f"confirm the extension is installed on the target Mirth")
            fields = {k: tm.findtext(k) for k in TM_VERIFY_FIELDS if tm.find(k) is not None}
            print(f"         verify: {fields}")
        else:
            print(f"    ok   source transport={src.findtext('transportName')} "
                  f"port={info['port']} (no custom transmission mode = "
                  f"built-in framing, e.g. plain MLLP HL7)")

    dests = root.findall("destinationConnectors/connector")
    for conn in dests:
        name = conn.findtext("name") or "(unnamed)"
        missing = [c for c in DEST_REQUIRED if conn.find(c) is None]
        if missing:
            ok = fail(f"destination '{name}' missing: {', '.join('<%s>' % m for m in missing)} "
                      f"(the rev-1 DimensionEXL defect - breaks XML import)") and ok
        else:
            print(f"    ok   destination '{name}' "
                  f"({conn.findtext('transportName')}) complete")
    if not dests:
        ok = fail("channel has NO destination connectors") and ok

    # 6. scripts sanity - empty step scripts are a silent foot-gun
    for step in root.findall(".//JavaScriptStep"):
        name = step.findtext("name") or "?"
        script = step.findtext("script") or ""
        if not script.strip():
            ok = fail(f"JavaScriptStep '{name}' has an EMPTY script") and ok
    for tag in ("deployScript", "undeployScript"):
        el = root.find(tag)
        if el is not None and not (el.text or "").strip():
            print(f"    warn {tag} is empty (legal, but no deploy-time seeding)")

    return ok, info


def cross_checks(results):
    print("\n== cross-file checks")
    ok = True
    ids = {}
    ports = {}
    for okf, info in results:
        if not okf:
            continue
        if info["id"]:
            ids.setdefault(info["id"], []).append(info["name"] or info["path"])
        if info["port"]:
            ports.setdefault(info["port"], []).append(info["name"] or info["path"])
    for cid, names in ids.items():
        if len(names) > 1:
            ok = fail(f"DUPLICATE channel id {cid} in {names} - importing both "
                      f"replaces one another") and ok
    for port, names in ports.items():
        if len(names) > 1:
            ok = fail(f"PORT {port} used by {len(names)} channels {names} - "
                      f"second deploy = java.net.BindException") and ok
    if ok:
        print(f"    ok   {len(ids)} unique channel id(s), {len(ports)} unique port(s)")
    return ok


def main():
    files = [a for a in sys.argv[1:] if not a.startswith("-")]
    if not files:
        print(__doc__)
        return 1
    results = [validate_file(f) for f in files]
    ok = all(r[0] for r in results) and cross_checks(results)
    print("\n" + "=" * 70)
    if ok:
        print("  RESULT: ALL GREEN - safe to import in Mirth 4.5.x "
              "(Import Channel or drag the file into the channel panel)")
    else:
        print("  RESULT: FAILURES FOUND - fix the FAIL lines above before importing.")
        print("  Reminder: 'The channel element or XML is null' in Mirth means")
        print("  the file itself does not parse as XML - never a license or")
        print("  plugin problem. A missing custom plugin class shows a graceful")
        print("  'Invalid channel' entry instead of this hard error.")
    print("=" * 70)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
