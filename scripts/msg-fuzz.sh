#!/bin/sh
# Hostile-client fuzzing of twigd's message handlers (target/tests/msg_fuzz.c).
#   scripts/msg-fuzz.sh [build dir] [rounds] [seed]
# Starts twigd from the build dir (use the ASan/UBSan build: make SAN=1
# OUT=build/linux-sim-san), sends seeded random messages, then requires:
# twigd still answers, exits cleanly on SIGTERM (sanitizers report through
# its exit status) and its ledger still verifies. linux-sim only.
set -eu
HERE="$(cd "$(dirname "$0")/.." && pwd)"
B="${1:-$HERE/target/build/linux-sim}"; ROUNDS="${2:-20000}"; SEED="${3:-7}"
OUT="$(mktemp -d)"
export TWIG_NAME="fuzz$$"
"$B/twigd" -n "$TWIG_NAME" -o "$OUT/events.jsonl" > "$OUT/twigd.log" 2>&1 &
D=$!
"$B/twigctl" wait 3000 > /dev/null
rc=0
"$B/msg_fuzz" "$ROUNDS" "$SEED" || rc=1
kill "$D" 2>/dev/null || true
wait "$D" || { echo "msg-fuzz: twigd exited with status $? (sanitizer report below)"; cat "$OUT/twigd.log"; rc=1; }
python3 - "$OUT/events.jsonl" "$HERE/host" <<'PY' || rc=1
import sys
sys.path.insert(0, sys.argv[2])
from twig import ledger
with open(sys.argv[1], encoding="utf-8") as f:
    r = ledger.verify(f.read().splitlines())
print({"ledger_ok": r["ok"], "events": r.get("events", r.get("n"))})
sys.exit(0 if r["ok"] else 1)
PY
rm -rf "$OUT"
exit $rc
