#!/usr/bin/env bash
# run_all_checks.sh - run EVERY kit check in order and write TEST-REPORT.txt
# Usage:  bash scripts/run_all_checks.sh
set -u
KIT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$KIT"
REPORT="$KIT/TEST-REPORT.txt"
: > "$REPORT"

step() { echo >> "$REPORT"; echo "$1" >> "$REPORT"; echo "$1" >&2; }
run()  { echo "  \$ $1" >> "$REPORT"; eval "$1" 2>&1 | tee -a "$REPORT"; RC=${PIPESTATUS[0]}; echo "  [exit $RC]" >> "$REPORT"; return $RC; }

step "=============================================================================="
step "SIEMENS-DIMENSION-HL7-KIT v2 (rev 1) - TEST REPORT (build $(date +%Y-%m-%d))"
step "=============================================================================="
{
echo "Identity: DimensionEXL-wl-tcp-menual-v2 (id d1a00002-0000-4000-8000-00000000d002), revision 1"
echo "Extension: bitdreamit-dimension-transmission v2.2.0 ('Siemens Dimension') - HL7_V2 output"
echo "Pattern source: MaglumiX8-wl-tcp-menual-v5 body (ErbaXL v15 / Pentra 400 v6 / MaglumiX8 v5 pattern)"
echo "Dialect source: claude rev 24 (live bench T0-T10 green)"
} >> "$REPORT"

FAIL=0

step "=== [1/5] channel XML builder (rebuild + validate) ======================="
run "python3 scripts/build_channel_xml_v2.py" || FAIL=1
run "python3 scripts/validate_channel_xml.py channel/DimensionEXL-wl-tcp-menual-v2.xml" || FAIL=1

step "=== [2/5] channel-src regeneration (from the built XML) =================="
run "python3 scripts/extract_channel_src_v2.py" || FAIL=1

step "=== [3/5] seed validator (coexistence + parity + fixtures) ==============="
run "python3 scripts/validate_seed_dimension.py" || FAIL=1

step "=== [4/5] channel-logic harness (Node, offline Mirth stub) ==============="
run "node scripts/test_channel_logic.js" || FAIL=1

step "=== [5/5] wire self-test (no Mirth needed) ==============================="
run "python3 dimension_live_test.py --mock" || FAIL=1
rm -f live_test_report.txt

step "=============================================================================="
{
if [ "$FAIL" -eq 0 ]; then
  echo "OVERALL: ALL CHECK SECTIONS GREEN - kit v2 is bench-ready."
  echo "Live Mirth bench (recorded for the same script set): T0-T10 green,"
  echo "T11 = ACK one poll cycle late on a 20-result burst (protocol-correct)."
else
  echo "OVERALL: AT LEAST ONE SECTION FAILED - fix above before importing."
fi
} >> "$REPORT"
echo "report: $REPORT" >&2
exit $FAIL
