#!/usr/bin/env bash
# Tier 2 (~15 min real time per link profile): a headless browser plays the first ~15 minutes of a set on this
# worktree's own player (PLAYER_SCRIPT, port 8118) over a throttled link like the listener's remote
# Tailscale path (shaper.py: shared bottleneck, RTT, jitter), recorded by lagscope. Reports the view's 'starve' and
# 'gap' events (tier2_events.py) and lagscope's acceptance of the mixes in that window.
#   bash app/tests/fast/tier2.sh [profile ...]      profile = mbit:rtt_ms:jitter_ms, default "10:60:15 4:80:20"
#   env: PLAN (default "techno set 1h go loco"), MINUTES (default 15), BROWSER (firefox, the listener's; chromium),
#        LAGSCOPE_DIR (a lagscope with --browser firefox; default this worktree's),
#        PLAYER_NAME (default fast2: data copy /tmp/djpro-fast2/data), OUT, NO_PLAYER=1 (the player runs already),
#        KEEP_PLAYER=1, IGNORE_COOLDOWN=1
# Never between :50 and :00: a profile starts only before :35 (else it waits for the hour) and stops by :48.
# Exit: 0 no starve/gap event and every mix passes, 1 otherwise, 3 setup failed.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); app=$(cd "$here/../.." && pwd); wt=$(cd "$app/.." && pwd)
H="${FAST_HOST:?set FAST_HOST to the ssh target (user@host) of a Docker host; there is no default}"
id="djpro-fast2-$(date +%m%d%H%M%S)-$$"
out=${OUT:-${TMPDIR:-/tmp}/dj-tests/fast/$id}
mkdir -p "$out"
profiles=("$@"); [ ${#profiles[@]} -gt 0 ] || profiles=("10:60:15" "4:80:20")
name=${PLAYER_NAME:-fast2}; port=8118; pport=18118
ls_dir=${LAGSCOPE_DIR:-}
if [ -z "$ls_dir" ]; then
  ls_dir="$app/tests/lagscope"
fi
browser=${BROWSER:-firefox}; [ -f "$ls_dir/Dockerfile.firefox" ] || browser=chromium
echo "tier 2: player djpro-$name-player :$port, lagscope from $ls_dir ($browser), profiles ${profiles[*]}"
if [ "${NO_PLAYER:-0}" != 1 ]; then
  code=$(bash "${PLAYER_SCRIPT:?a script <worktree> <name> <port> that starts the player on the host and prints its HTTP code, or NO_PLAYER=1}" "$wt" "$name" "$port")
  [ "$code" = 200 ] || { echo "player did not come up (HTTP $code)" >&2; exit 3; }
fi
stop_all() {
  ssh -o BatchMode=yes "$H" "docker rm -f $id-shaper >/dev/null 2>&1; true" || true
  [ "${KEEP_PLAYER:-0}" = 1 ] || [ "${NO_PLAYER:-0}" = 1 ] || ssh -o BatchMode=yes "$H" "docker rm -f djpro-$name-player >/dev/null 2>&1; true" || true
}
trap stop_all EXIT
ssh -o BatchMode=yes "$H" "mkdir -p /tmp/$id"
scp -q "$here/shaper.py" "$here/tier2_events.py" "$H:/tmp/$id/"
rc=0
echo "| profile | play s | starve (ms) | gap (max ms) | mixes pass | stalls | starved sound | master gaps | stream Mbit/s | fails |" > "$out/tier2.md"
echo "|---|---|---|---|---|---|---|---|---|---|" >> "$out/tier2.md"
for prof in "${profiles[@]}"; do
  IFS=: read -r mbit rtt jit <<< "$prof"
  while [ "${IGNORE_COOLDOWN:-0}" != 1 ] && [ $((10#$(date +%M))) -ge 35 ]; do echo "  minute $(date +%M): a 15-minute run would reach the :50 cool-down, waiting for the hour"; sleep 60; done
  label="t2-${mbit}mbit-${rtt}ms"
  echo "== $label: $mbit Mbit/s, $rtt ms RTT, jitter $jit ms"
  ssh -o BatchMode=yes "$H" "docker rm -f $id-shaper >/dev/null 2>&1; docker run -d --name $id-shaper --network host --cpus 0.5 -v /tmp/$id:/w python:3.12-slim \
    python /w/shaper.py --listen 127.0.0.1:$pport --to 127.0.0.1:$port --mbit $mbit --rtt $rtt --jitter $jit --log /w/$label-link.json >/dev/null; sleep 2"
  t0=$(date +%s)
  BASE=http://127.0.0.1:$pport KEEP=1 BROWSER=$browser OUT="$out/$label" KICKTIME_DIR="$app" LAGSCOPE_TIMEOUT=1800 \
    bash "$ls_dir/lagscope.sh" --plan "${PLAN:-techno set 1h go loco}" --no-skip --transitions 40 --timeout $(( ${MINUTES:-15} * 60 )) \
    --secure --end-by-minute 48 --label "$label" > "$out/$label.log" 2>&1 || echo "  lagscope exit $? (see $out/$label.log)"
  echo "   $label took $(( $(date +%s) - t0 )) s"
  rawdir=$(sed -n 's/^raw recordings kept on the host in //p' "$out/$label.log" | tail -1)
  if [ -n "$rawdir" ]; then
    ssh -o BatchMode=yes "$H" "docker run --rm -v $rawdir:/r:ro -v /tmp/$id:/w:ro python:3.12-slim python /w/tier2_events.py /r --label $label" > "$out/$label-events.json" || true
    scp -q "$H:/tmp/$id/$label-link.json" "$out/" 2>/dev/null || true
    ssh -o BatchMode=yes "$H" "docker run --rm -v /tmp:/t alpine rm -rf /t/$(basename "$(dirname "$rawdir")")"
  fi
  python3 - "$out/$label-events.json" "$label" >> "$out/tier2.md" <<'PY' || rc=1
import json, sys
try:
    r = json.load(open(sys.argv[1]))
except Exception:
    print(f"| {sys.argv[2]} | no recording | | | | | | | | |"); sys.exit(1)
mb = (r.get("mbit_s") or {}).get("median")
print(f"| {r['label']} | {r['play_s']} | {r['starve']} ({r['starve_ms']}) | {r['gap']} ({r['gap_ms_max']}) | {r['mixes_pass']}/{r['mixes']} | "
      f"{r['stalls']} | {r['starved_sound']} | {r['master_gaps']} | {mb} | {'; '.join(r['fails'])[:300]} |")
sys.exit(0 if r["starve"] == 0 and r["gap"] == 0 and r["mixes_pass"] == r["mixes"] and r["mixes"] > 0 else 1)
PY
done
cat "$out/tier2.md"
echo "tier 2 report: $out/tier2.md (exit $rc)"
exit $rc
