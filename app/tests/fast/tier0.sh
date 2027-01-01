#!/usr/bin/env bash
# Tier 0 (seconds, no audio): plan ~20 sets with this worktree's planner on a frozen copy of the
# test player's dbs and judge the plans (plan_check.py, thresholds in README.md).
#   bash app/tests/fast/tier0.sh [plan_check.py args, e.g. --only goloco,hiphop]
#   env: FAST_HOST (ssh target, required), SRC_DATA (a player's data folder on it), IMAGE_APP, OUT (local report dir), FRESH=1 (copy the dbs again from SRC_DATA:
#        sqlite backup, the source opened read-only, plus hooks/, timbre.json and endings.json; otherwise the frozen copy in /tmp/djpro-fast/data is reused,
#        so "before" and "after" numbers of different builds come from the same library),
#        VOCALS (a host path to a stems manifest.json, e.g. one with new vocal curves: the planner and the judge read it
#        in place of the copy's own; the copy itself is not changed)
# Exit: 0 all thresholds met, 1 a threshold breached, 2 a set could not be planned, 3 setup failed.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); app=$(cd "$here/../.." && pwd)
H="${FAST_HOST:?set FAST_HOST to the ssh target (user@host) of a Docker host; there is no default}"
IMG=${IMAGE_APP:-cletusmccoy/auto-downloader:latest}      # the image the planner runs in
SRC=${SRC_DATA:-/tmp/djviz-test/data}                   # a player's data folder on that host (library.db, dj/): read only
id="djpro-fast0-$(date +%m%d%H%M%S)-$$"
R=/tmp/$id
out=${OUT:-${TMPDIR:-/tmp}/dj-tests/fast/$id}
mkdir -p "$out"
ssh -o BatchMode=yes "$H" "mkdir -p $R/app/tests && [ -d /tmp/djpro-fast/data/dj ] && [ '${FRESH:-0}' != 1 ] || {
  rm -rf /tmp/djpro-fast/data.new && mkdir -p /tmp/djpro-fast/data.new/dj && cp -a $SRC/dj/hooks /tmp/djpro-fast/data.new/dj/ &&
  for f in timbre.json endings.json; do [ -f $SRC/dj/\$f ] && cp -a $SRC/dj/\$f /tmp/djpro-fast/data.new/dj/; done; true &&
  docker run --rm --name $id-cp --cpus 1 -v $SRC:/d:ro -v /tmp/djpro-fast/data.new:/w $IMG python -c '
import sqlite3
for name, uri in ((\"dj/dj.db\", \"file:/d/dj/dj.db?mode=ro\"), (\"library.db\", \"file:/d/library.db?immutable=1\")):
    s = sqlite3.connect(uri, uri=True); d = sqlite3.connect(\"/w/\" + name); s.backup(d); d.execute(\"PRAGMA journal_mode=DELETE\"); d.close(); s.close()
' && docker run --rm -v /tmp/djpro-fast:/f alpine sh -c 'chown -R $(id -u):$(id -g) /f/data.new' &&
  rm -rf /tmp/djpro-fast/data && mv /tmp/djpro-fast/data.new /tmp/djpro-fast/data && date -u > /tmp/djpro-fast/data/copied_at; }" || exit 3
data=/tmp/djpro-fast/data
if [ -n "${VOCALS:-}" ]; then      # a run's own view of the copy: hard links, with that manifest in place of the copy's
  ssh -o BatchMode=yes "$H" "cp -al /tmp/djpro-fast/data $R/data && rm $R/data/dj/hooks/manifest.json && cp $VOCALS $R/data/dj/hooks/manifest.json" || exit 3
  data=$R/data
fi
tar -C "$app" -czf - scripts tests/fast | ssh -o BatchMode=yes "$H" "tar -xzf - -C $R/app"
args=""; [ $# -gt 0 ] && args=$(printf '%q ' "$@")
rc=0
ssh -o BatchMode=yes "$H" "docker run --rm --name $id --cpus 2 -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONHASHSEED=0 -e DJ_POOL_CURRENT_ONLY=off ${DJ_SET_STYLE:+-e DJ_SET_STYLE=$DJ_SET_STYLE} ${DJ_TIMBRE_FILE:+-e DJ_TIMBRE_FILE=$DJ_TIMBRE_FILE} ${DJ_POOL_FRESH:+-e DJ_POOL_FRESH=$DJ_POOL_FRESH} \
  -v $R/app:/app:ro -v $data:/data:ro -v $R:/out $IMG \
  python /app/tests/fast/plan_check.py --data /data --out /out $args > $R/log.txt 2>&1" || rc=$?
scp -q "$H:$R/tier0.json" "$H:$R/tier0.md" "$H:$R/log.txt" "$out/" 2>/dev/null || true
ssh -o BatchMode=yes "$H" "docker run --rm -v /tmp:/t alpine rm -rf /t/$id"
cat "$out/tier0.md" 2>/dev/null || tail -30 "$out/log.txt"
echo "tier 0 report: $out/tier0.md (exit $rc)"
exit $rc
