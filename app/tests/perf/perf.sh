#!/usr/bin/env bash
# The Resident DJ's "how good is it, and what does it cost" run: one command.
#
#   bash app/tests/perf/perf.sh [full|quick|perform|perform-quick]   (quick = a short dry run of every phase kind;
#        perform = B9's run: 6 styles x 8 transitions + the rated 7 + a stripped 2-deck baseline)
#   env (required, no defaults): PERF_HOST (ssh target user@host; AUDIT_HOST is used when unset),
#        BASE (player url seen from the host, e.g. http://<host address>:8099),
#   env (optional):
#        THROTTLE=1 (analysis containers djpro-full-* to 0.2 CPU during the run, back to 1 after),
#        KICKTIME_DIR (a local app/ holding scripts/dj/kicktime.py: the grid agent's template detector;
#        default ~/platform-work/autoDownloader-dj-grid/app when it exists), OUT (local report dir),
#        PHASES (only these phase names, space separated), IGNORE_COOLDOWN=1,
#        PLAYER (the player's container name for its request log and CPU, default djviz-test), BASE_REF (perform mode),
#        EXTRA_PHASE ("name|args;..." run first), BUILD (label of the player's build in builds.txt)
#
# Phases (full): quality = the 7 mixes the listener rated (replayed exactly) + 4 fresh sets planned by the
# current planner; load = 20-transition sets (Skip) with visuals off / Auto / Studio / the decks view,
# and the listener's own path (plain http: buffer decks) with visuals and decks view. While it runs, the host
# is sampled every 5 s (docker stats of every container, load, CPU, memory); afterwards the player's
# request log is counted. perf_report.py turns it all into perf-report.md (a plain table for the listener and
# the details). Everything heavy runs in containers on the host; the PC only drives.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
ls_sh="$here/../lagscope/lagscope.sh"
mode=${1:-full}
H=${PERF_HOST:-${AUDIT_HOST:-}}
if [ -z "$H" ] || [ -z "${BASE:-}" ]; then
  echo "usage: PERF_HOST=<user@test-host> BASE=<player url seen from the host> bash $0 [full|quick|perform|perform-quick]" >&2
  echo "  PERF_HOST (or AUDIT_HOST) and BASE are required, there are no defaults" >&2; exit 2
fi
export LAGSCOPE_HOST=$H
id="djpro-perf-$(date +%m%d%H%M%S)"
R=/tmp/$id
out=${OUT:-${TMPDIR:-/tmp}/djpro-perf/$id}
mkdir -p "$out"
kt=${KICKTIME_DIR:-$HOME/platform-work/autoDownloader-dj-grid/app}
P7=1860-1915,1915-1783,1783-1910,1910-1940,1940-1331,1282-1344,1344-1756

# name | lagscope args (plan texts with _ for spaces: lagscope turns them back)
if [ "$mode" = perform ]; then
  # B9 (dj-perform-contract.md 6): fresh sets per style with every perform step, the rated 7, and the same
  # techno set with the perform parts stripped (2 decks, no FX) for the browser cost ratio. Decks view on in both
  # techno phases so the ratio compares the engine, not the view. Perform phases play through (--no-skip: effects
  # and layers sit in the track bodies Skip jumps over) and stop between mixes at :45 (analysis done before :50) for the cool-down; the rest
  # of their 8 transitions runs after the hour as <name>-2 (a fresh set from the same words).
  # BASE_REF (a player on 5ca0153) adds the regression gate: 8 techno + 8 house transitions with Skip there and here.
  PF="--secure --no-skip --end-by-minute 45 --timeout 3300"
  phases=(
    "b-strip-techno|--plan techno_warehouse_1_hour --transitions 4 $PF --decks-view --strip-perform"
    "q-techno|--plan techno_warehouse_1_hour --transitions 8 $PF --decks-view"
    "q-hardtechno|--plan hard_techno_1_hour --transitions 8 $PF"
    "q-hardcore|--plan hardcore_rave_1_hour --transitions 8 $PF"
    "q-hiphop|--plan hip_hop_party_1_hour --transitions 8 $PF"
    "q-deephouse|--plan deep_house_dinner_1_hour --transitions 8 $PF"
    "q-pop|--plan pop_party_1_hour --transitions 8 $PF"
    "q-rated|--replay /data/plan-rainer.json --notes /data/notes.json --pairs $P7 --secure"
  )
  if [ -n "${BASE_REF:-}" ]; then
    phases+=("r-ref-techno|--plan techno_warehouse_1_hour --transitions 8 --secure"
             "r-ref-house|--plan house_party_1_hour --transitions 8 --secure"
             "b-skip-techno|--plan techno_warehouse_1_hour --transitions 8 --secure --strip-perform"
             "b-skip-house|--plan house_party_1_hour --transitions 8 --secure --strip-perform")
  fi
elif [ "$mode" = perform-quick ]; then
  phases=(
    "b-strip-techno|--plan techno_warehouse_1_hour --transitions 2 --secure --no-skip --end-by-minute 45 --decks-view --strip-perform"
    "q-techno|--plan techno_warehouse_1_hour --transitions 3 --secure --no-skip --end-by-minute 45 --decks-view"
  )
elif [ "$mode" = quick ]; then
  phases=(
    "q-rated|--replay /data/plan-rainer.json --notes /data/notes.json --pairs 1910-1940 --secure"
    "q-fresh-techno|--plan techno_warehouse_1_hour --transitions 2 --secure"
    "l-auto-decks|--plan hard_techno_1_hour --transitions 3 --secure --visuals-mode auto --decks-view"
    "l-rainer-path|--plan techno_warehouse_1_hour --transitions 2 --visuals-mode auto"
  )
else
  phases=(
    "q-rated|--replay /data/plan-rainer.json --notes /data/notes.json --pairs $P7 --secure"
    "q-fresh-techno|--plan techno_warehouse_1_hour --transitions 8 --secure"
    "q-fresh-hardtechno|--plan hard_techno_1_hour --transitions 8 --secure"
    "q-fresh-hiphop|--plan hip_hop_party_1_hour --transitions 8 --secure"
    "q-fresh-deephouse|--plan deep_house_dinner_1_hour --transitions 8 --secure"
    "l-visuals-off|--plan techno_warehouse_1_hour --transitions 20 --secure"
    "l-visuals-auto|--plan techno_warehouse_1_hour --transitions 20 --secure --visuals-mode auto"
    "l-visuals-studio|--plan techno_warehouse_1_hour --transitions 20 --secure --visuals-mode studio"
    "l-decks-view|--plan techno_warehouse_1_hour --transitions 20 --secure --decks-view"
    "l-rainer-path|--plan techno_warehouse_1_hour --transitions 12 --visuals-mode auto --decks-view"
  )
fi

echo "perf $id ($mode), ${#phases[@]} phases, report in $out"
ssh -o BatchMode=yes "$H" "mkdir -p $R/kicktime"
kt_env=""
if [ -f "$kt/scripts/dj/kicktime.py" ]; then
  tar -C "$kt" -czf - scripts/dj | ssh -o BatchMode=yes "$H" "tar -xzf - -C $R/kicktime" && kt_env="$R/kicktime"
  echo "kick offsets: kicktime template detector from $kt"
else
  echo "kick offsets: lagscope's onset detector (no kicktime.py found)"
fi
scp -q "$here/perf_report.py" "$H:$R/"

restore() {
  ssh -o BatchMode=yes "$H" "[ -f $R/sampler.pid ] && kill \$(cat $R/sampler.pid) 2>/dev/null; true" || true
  if [ "${THROTTLE:-0}" = 1 ]; then
    ssh -o BatchMode=yes "$H" 'for c in djpro-full-0 djpro-full-1 djpro-full-2; do docker update --cpus 1 $c >/dev/null 2>&1 || true; done' || true
    echo "analysis containers back to 1 CPU"
  fi
}
trap 'set +e; restore' EXIT
if [ "${THROTTLE:-0}" = 1 ]; then
  ssh -o BatchMode=yes "$H" 'for c in djpro-full-0 djpro-full-1 djpro-full-2; do docker update --cpus 0.2 $c >/dev/null 2>&1 || true; done'
  echo "analysis containers at 0.2 CPU for the run"
fi

# the host sampler: every 5 s every container's docker stats, load, CPU and memory (perf_sampler.sh, no packages)
scp -q "$here/perf_sampler.sh" "$H:$R/"
ssh -o BatchMode=yes "$H" "nohup bash $R/perf_sampler.sh $R/host.txt >/dev/null 2>&1 & echo \$! > $R/sampler.pid"
start_iso=$(ssh -o BatchMode=yes "$H" 'date -u +%Y-%m-%dT%H:%M:%S')

# EXTRA_PHASE="name|args[;name|args...]": more phases first (a resumed run, reruns on a new build)
extra=()
if [ -n "${EXTRA_PHASE:-}" ]; then IFS=';' read -r -a extra <<< "$EXTRA_PHASE"; phases=("${extra[@]}" "${phases[@]}"); fi
is_extra() { local e; for e in "${extra[@]}"; do [[ $1 == "$e" ]] && return 0; done; return 1; }
i=0
while [ $i -lt ${#phases[@]} ]; do
  ph=${phases[$i]}; i=$((i + 1))
  name=${ph%%|*}; args=${ph#*|}
  if [ -n "${PHASES:-}" ] && [[ " $PHASES " != *" ${name%-2} "* ]] && ! is_extra "$ph"; then continue; fi
  # the hourly cool-down: wait for the hour to turn rather than start a phase in :50-:59
  while [ "${IGNORE_COOLDOWN:-0}" != 1 ] && [ "$(date +%M)" -ge 50 ]; do echo "  cool-down, waiting for the hour"; sleep 60; done
  # a phase that stops itself at :45 starts only before :39 (room for planning plus a mix or two)
  if [[ $mode == perform && $args == *--end-by-minute* ]]; then
    while [ "${IGNORE_COOLDOWN:-0}" != 1 ] && [ $((10#$(date +%M))) -ge 39 ]; do
      echo "  $name waits for the hour (too close to the :45 stop)"; sleep 60; done
  fi
  # a phase that cannot stop itself (replays, Skip sets: about 20 min) starts only before :28 in perform mode
  if [[ $mode == perform && $args != *--end-by-minute* ]]; then
    while [ "${IGNORE_COOLDOWN:-0}" != 1 ] && [ $((10#$(date +%M))) -ge 28 ]; do
      echo "  $name needs ~20 min before the cool-down, waiting for the hour"; sleep 60; done
  fi
  echo "== $name: $args"
  t0=$(date +%s)
  base=$BASE; [[ $name == r-ref-* ]] && base=$BASE_REF
  br=chromium; [[ $name == f-* ]] && br=firefox      # f-<name>: the same phase in Firefox (the listener's browser)
  BROWSER=$br BASE="$base" OUT="$out/$name" DATA_DIR=/tmp/djpro-lagscope-cal KICKTIME_HOST_DIR="$kt_env" IGNORE_COOLDOWN=1 LAGSCOPE_TIMEOUT=3600 \
    bash "$ls_sh" $args --label "$name" > "$out/$name.log" 2>&1 || echo "  $name: lagscope exit $? (see $out/$name.log)"
  # stopped for the cool-down: the rest of its transitions after the hour, as <name>-2
  want=$(sed -n 's/.*--transitions \([0-9]*\).*/\1/p' <<< "$args")
  got=$(python3 -c "import json,sys; print(len(json.load(open(sys.argv[1]))['transitions']))" "$out/$name/report.json" 2>/dev/null || echo 0)
  if [[ $args == *--end-by-minute* ]] && [ -n "$want" ] && [ "$got" -lt "$want" ] && [[ $name != *-2 ]] && [ "$got" -gt 0 ]; then
    phases=("${phases[@]:0:$i}" "$name-2|${args/--transitions $want/--transitions $((want - got))}" "${phases[@]:$i}")
    echo "  $name: $got of $want transitions before the cool-down, the rest after the hour as $name-2"
  fi
  echo "$name $t0 $(date +%s)" >> "$out/phases.txt"
  echo "$name ${BUILD:-?}" >> "$out/builds.txt"      # BUILD: the player's build, for the report rows
  grep -h "^\*\*Acceptance\|^Performance\|^Effects armed" "$out/$name/report.md" 2>/dev/null | cut -c1-300 || true
done

ssh -o BatchMode=yes "$H" "kill \$(cat $R/sampler.pid) 2>/dev/null; docker logs --since $start_iso ${PLAYER:-djviz-test} 2>&1 | awk '\$6 ~ /(GET|POST)\$/ {m=\"GET\"; if (\$6 ~ /POST\$/) m=\"POST\"; print \$1, m, \$7}' > $R/requests.txt || true"
for d in "$out"/*/; do n=$(basename "$d"); [ -f "$d/report.json" ] && scp -q "$d/report.json" "$H:$R/$n.json"; done
scp -q "$out/phases.txt" "$H:$R/"; [ -f "$out/builds.txt" ] && scp -q "$out/builds.txt" "$H:$R/"
ssh -o BatchMode=yes "$H" "cd $R && python3 perf_report.py --dir $R --mode $mode --player ${PLAYER:-djviz-test} > perf-report.md"
scp -q "$H:$R/perf-report.md" "$H:$R/host.txt" "$H:$R/requests.txt" "$out/"
ssh -o BatchMode=yes "$H" "docker run --rm -v /tmp:/t alpine rm -rf /t/$id"
echo "report: $out/perf-report.md"
