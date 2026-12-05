#!/usr/bin/env python3
"""
extract_channel_src_v2.py - regenerate channel-src/*.js from the BUILT
channel XML (guaranteed in sync with what Mirth imports).
"""
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

KIT_ROOT = Path(__file__).resolve().parent.parent
OUT = KIT_ROOT / "channel-src"

MAP = [
    ("deploy", None), ("undeploy", None),
    ("step1", "<name>STEP 1 - CFG + Machine Config + HL7 Parse + Detect Mode</name>"),
    ("step2", "<name>STEP 2 - QRY"),
    ("step3", "<name>STEP 3 - ORU"),
    ("dest1_mirror_step", "<name>Prepare mirror message</name>"),
    ("dest1_mirror_filter", "<name>Only when mirror configured"),
    ("writer", "<name>lis_cache DB Writer</name>"),
    ("dest2_writer_filter", "<name>Only for result messages</name>"),
]


def esc_text(el):
    return el.text or ""


def main(xml_path):
    root = ET.parse(xml_path).getroot()
    OUT.mkdir(parents=True, exist_ok=True)

    scripts = {}          # anchor -> text
    for el in root.iter("script"):
        pass  # order-based extraction is brittle; use anchors below

    def script_after(anchor):
        # walk the RAW xml string for the anchor then the next <script>
        raw = xml_path.read_text(encoding="utf-8")
        i = raw.index(anchor)
        j = raw.index("<script>", i) + len("<script>")
        k = raw.index("</script>", j)
        return raw[j:k]  # still XML-escaped

    def unesc(s):
        return (s.replace("&lt;", "<").replace("&gt;", ">")
                 .replace("&apos;", "'").replace("&quot;", '"')
                 .replace("&amp;", "&"))

    raw = xml_path.read_text(encoding="utf-8")
    for name, anchor in MAP:
        if anchor is None:
            tag = name + "Script"
            i = raw.index("<" + tag + ">") + len(tag) + 2
            k = raw.index("</" + tag + ">", i)
            text = unesc(raw[i:k])
        else:
            text = unesc(script_after(anchor))
        p = OUT / f"{name}.js"
        p.write_text(text, encoding="utf-8")
        print(f"  {p.name}  len={len(text)}")
    print(f"channel-src regenerated from {xml_path.name}")


if __name__ == "__main__":
    xml = Path(sys.argv[1]) if len(sys.argv) > 1 else \
        KIT_ROOT / "channel" / "DimensionEXL-wl-tcp-menual-v2.xml"
    main(xml)
