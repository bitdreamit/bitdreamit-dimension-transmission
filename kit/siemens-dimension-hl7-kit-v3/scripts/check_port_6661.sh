#!/bin/sh
# ---------------------------------------------------------------------------
# check_port_6661.sh - WHO owns the DimensionEXL HL7 port on THIS machine?
# Companion of docs/TROUBLESHOOT-port-6661-BindException.md
# Run on the MIRTH SERVER (Linux). Optional arg: sh check_port_6661.sh 3608
# ---------------------------------------------------------------------------

PORT=${1:-6661}

echo "=== LISTENING sockets on TCP $PORT ==="
if command -v ss >/dev/null 2>&1; then
    ss -ltnp 2>/dev/null | grep -E ":$PORT\b" || echo "(nothing listening)"
elif command -v lsof >/dev/null 2>&1; then
    lsof -nP -iTCP:"$PORT" -sTCP:LISTEN || echo "(nothing listening)"
else
    netstat -ltnp 2>/dev/null | grep -E ":$PORT\b" || echo "(nothing listening)"
fi

echo
echo "How to read it:"
echo "  java    = Mirth holds the port - a channel inside Mirth owns it."
echo "            Undeploy+delete the OLD/duplicate DimensionEXL channel, keep ONE."
echo "  python  = dimension_mock_channel.py still running (it defaults to port 6661)."
echo "            Stop it - it must never run next to the deployed channel."
echo "  other   = another app owns the port - stop it or move the channel port."
