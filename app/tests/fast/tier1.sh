#!/usr/bin/env bash
# Tier 1 (~10 min): every mix of a few tier 0 plans, rendered offline by the real engine (render.py, offline.js)
# in throwaway containers on the test host (at most 2 at once, 1 CPU and 1.5 GB each), judged by lagscope's analysis.
#   bash app/tests/fast/tier1.sh [tier0.json] [--sets goloco,trance,hiphop] [--max-mixes N (default 12 per set, 0 = all)] [--only KEY,...]
#        [--pairs-from report.json ...]   (validation: the pairs of real-time lagscope reports, local paths)
#   env: FAST_HOST (required), EXTRA_HOST, IMAGE_APP, MUSIC_YT and MUSIC_LOCAL (the player's two music folders on the host), OUT, SHARDS (render containers, default 2, max 2, 1 CPU and 1.5 GB each: the host runs live services), EXTRA_SHARDS (extra shards on the second host, default 0,
#        max 3: the bundle goes there through this PC, measured 0.25 MB/s on 2026-12-23: only for a few mixes),
#        STEP_QUANTA (render quanta per step, default 6), KEEP=1 (keep the host dir), KEEP_RAW=1 (keep taps.npz/tracks.npz per mix, with KEEP=1), IGNORE_COOLDOWN=1
# Kick templates are cached between runs in /tmp/djpro-fast/cache on the host (keyed by track, beats and code).
# Without a tier0.json it runs tier 0 first (the frozen db copy, see tier0.sh).
# Exit: 0 every rendered mix passes, 1 a mix fails, 2 a mix could not be measured, 3 setup failed.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); app=$(cd "$here/../.." && pwd)
H="${FAST_HOST:?set FAST_HOST to the ssh target (user@host) of a Docker host; there is no default}"
IMG=${IMAGE_APP:-cletusmccoy/auto-downloader:latest}      # the image the planner runs in
G=${EXTRA_HOST:-}                  # a second Docker host, only with EXTRA_SHARDS
id="djpro-fast1-$(date +%m%d%H%M%S)-$$"
R=/tmp/$id
out=${OUT:-${TMPDIR:-/tmp}/dj-tests/fast/$id}
mkdir -p "$out"
t_all=$(date +%s)
min=$(date +%M)
if [ "${IGNORE_COOLDOWN:-0}" != 1 ] && [ "$min" -ge 50 ]; then echo "minute :$min: the test host cools down between :50 and :00" >&2; exit 2; fi
t0json=""
if [ $# -gt 0 ] && [[ $1 == *.json ]] && [[ $1 != report.json ]] && [ -f "$1" ] && grep -q '"sets"' "$1"; then t0json=$1; shift; fi
sets="goloco,trance,hiphop"; maxm=12; only=""; reports=()
while [ $# -gt 0 ]; do case $1 in
  --sets) sets=$2; shift 2;; --max-mixes) maxm=$2; shift 2;; --only) only=$2; shift 2;;
  --pairs-from) shift; while [ $# -gt 0 ] && [[ $1 != --* ]]; do reports+=("$1"); shift; done;;
  *) echo "unknown arg $1" >&2; exit 3;; esac; done
if [ -z "$t0json" ] && [ ${#reports[@]} -eq 0 ]; then
  OUT="$out/tier0" bash "$here/tier0.sh" --only "$sets" || [ $? -eq 1 ] || exit 3
  t0json="$out/tier0/tier0.json"
fi
ssh -o BatchMode=yes "$H" "mkdir -p $R/app/tests $R/bundle $R/out $R/in /tmp/djpro-fast/cache && [ -d /tmp/djpro-fast/data/dj ]" || { echo "no db copy: run tier0.sh first" >&2; exit 3; }
tar -C "$app" -czf - templates/dj scripts tests/lagscope tests/audit tests/fast | ssh -o BatchMode=yes "$H" "tar -xzf - -C $R/app"
bargs="--max-mixes $maxm"
[ -n "$t0json" ] && { scp -q "$t0json" "$H:$R/in/tier0.json"; bargs="$bargs --tier0 /in/tier0.json --sets $sets"; }
if [ ${#reports[@]} -gt 0 ]; then
  rl=""; k=0; for r in "${reports[@]}"; do k=$((k + 1)); ssh -o BatchMode=yes "$H" "mkdir -p $R/in/r$k"; scp -q "$r" "$H:$R/in/r$k/report.json"; rl="$rl /in/r$k/report.json"; done
  bargs="$bargs --pairs-from $rl"
fi
echo "== bundle ($bargs)"
t_b=$(date +%s)
ssh -o BatchMode=yes "$H" "docker run --rm --name $id-bundle --cpus 1 -v $R/app:/app:ro -v $R/in:/in:ro -v /tmp/djpro-fast/data:/data:ro \
  -v ${MUSIC_YT:?the downloads folder on the host}:/roots/downloads:ro -v ${MUSIC_LOCAL:?the local music folder on the host}:/roots/local-library:ro -v $R/bundle:/w $IMG \
  python /app/tests/fast/bundle.py --data /data --out /w $bargs" | tee "$out/bundle.txt" || exit 3
echo "   bundle took $(( $(date +%s) - t_b )) s"
n=${SHARDS:-2}; [ "$n" -gt 2 ] && n=2    # the test host runs live services: 2 renders, 1 CPU and 1.5 GB each
g=${EXTRA_SHARDS:-0}; [ "$g" -gt 3 ] && g=3
tot=$((n + g))
oargs="--step-quanta ${STEP_QUANTA:-6}"; [ "${IGNORE_COOLDOWN:-0}" = 1 ] || oargs="$oargs --end-by-minute 49"; [ -n "$only" ] && oargs="$oargs --only $only"; [ "${KEEP_RAW:-0}" = 1 ] && oargs="$oargs --keep-raw"
cleanup() { ssh -o BatchMode=yes "$H" "for i in 0 1 2; do docker rm -f $id-r\$i >/dev/null 2>&1; done; true" || true; }
trap cleanup EXIT
t_r=$(date +%s)
pids=()
for i in $(seq 0 $((n - 1))); do
  ssh -o BatchMode=yes "$H" "docker run --rm --name $id-r$i --cpus 1 --memory ${RENDER_MEM:-3g} --shm-size 1g -e PYTHONDONTWRITEBYTECODE=1 -v $R/app:/app:ro -v $R/bundle:/bundle:ro \
    -v $R/out:/out -v /tmp/djpro-fast/cache:/cache djpro-audit-runner nice -n 5 python /app/tests/fast/render.py --bundle /bundle --app /app --out /out --cache /cache --shard $i/$tot $oargs" \
    > "$out/render-$i.log" 2>&1 &
  pids+=($!)
done
if [ "$g" -gt 0 ]; then
  # the second host cannot reach the NAS: the bundle and the app go there through this PC; its slots as the CI there
  ssh -o BatchMode=yes "$G" "mkdir -p /tmp/djpro-ci/$id/out"
  ssh -o BatchMode=yes "$H" "tar -C $R -cf - app bundle" | ssh -o BatchMode=yes "$G" "tar -xf - -C /tmp/djpro-ci/$id"
  for j in $(seq 0 $((g - 1))); do i=$((n + j))
    ssh -o BatchMode=yes "$G" "
slot=''; while [ -z \"\$slot\" ]; do for s in 1 2 3; do exec {fd}>/tmp/djpro-ci/slot\$s.lock; if flock -n \$fd; then slot=\$s; break; fi; exec {fd}>&-; done; [ -n \"\$slot\" ] || sleep 15; done
docker run --rm --cpus=4 --memory=4g --name $id-g$j -v /tmp/djpro-ci/$id/app:/app:ro -v /tmp/djpro-ci/$id/bundle:/bundle:ro -v /tmp/djpro-ci/$id/out:/out \
  -v djpro-ci-pipcache:/root/.cache/pip -v djpro-ci-pw:/root/.cache/ms-playwright -e PYTHONDONTWRITEBYTECODE=1 python:3.12-slim \
  nice -n 10 sh -c 'pip install -q --root-user-action=ignore numpy scipy playwright >/dev/null && (apt-get update -qq >/dev/null; python -m playwright install --with-deps chromium >/dev/null 2>&1) && python /app/tests/fast/render.py --bundle /bundle --app /app --out /out --shard $i/$tot $oargs'" \
      > "$out/render-g$j.log" 2>&1 &
    pids+=($!)
  done
fi
for p in "${pids[@]}"; do wait "$p" || true; done
echo "   renders took $(( $(date +%s) - t_r )) s"
if [ "$g" -gt 0 ]; then
  ssh -o BatchMode=yes "$G" "tar -C /tmp/djpro-ci/$id/out -cf - ." | ssh -o BatchMode=yes "$H" "tar -xf - -C $R/out"
  ssh -o BatchMode=yes "$G" "rm -rf /tmp/djpro-ci/$id 2>/dev/null || docker run --rm -v /tmp/djpro-ci:/t alpine rm -rf /t/$id"
fi
wall=$(( $(date +%s) - t_all ))
rc=0
ssh -o BatchMode=yes "$H" "docker run --rm --name $id-merge -v $R/app:/app:ro -v $R/out:/out djpro-audit-runner python /app/tests/fast/render.py --merge /out --out /out --wall $wall > /dev/null" || rc=$?
scp -q "$H:$R/out/tier1.json" "$H:$R/out/tier1.md" "$out/" 2>/dev/null || true
ssh -o BatchMode=yes "$H" "cd $R/out && tar -czf - pairs" > "$out/pairs.tgz" 2>/dev/null || true
[ "${KEEP:-0}" = 1 ] || ssh -o BatchMode=yes "$H" "docker run --rm -v /tmp:/t alpine rm -rf /t/$id"   # the bundle and decoded tracks live in RAM (/tmp is tmpfs)
cat "$out/tier1.md" 2>/dev/null | head -80
echo "tier 1 report: $out/tier1.md ($wall s, exit $rc)"
exit $rc
