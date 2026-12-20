#!/usr/bin/env bash
# Re-measure recordings kept on the test host (audit.sh with KEEP=1) with this checkout's analyze.py.
#   bash app/tests/audit/reanalyze.sh <host run dir, e.g. /tmp/djpro-audit-...> [local out dir]
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
R=$1; out=${2:-/tmp/claude-1000/s/231332898058/scratchpad/audit/$(basename "$R")}
H=${AUDIT_HOST:-thinkcenteradmin@100.84.185.87}
mkdir -p "$out"
tar -C "$here" -czf - tap.js run_audit.py analyze.py | ssh -o BatchMode=yes "$H" "mkdir -p $R/audit2 && tar -xzf - -C $R/audit2"
ssh -o BatchMode=yes "$H" "docker run --rm -v $R/audit2:/audit:ro -v $R/out:/out djpro-audit-runner python /audit/run_audit.py --analyze-only --out /out --label \"\$(cat $R/out/label 2>/dev/null || basename $R)\""
scp -q "$H:$R/out/report.md" "$H:$R/out/report.json" "$out/"
echo "report: $out/report.md"
