#!/usr/bin/env bash
# lagscope: plays a real set on a RUNNING player (default the test player on
# the test host) in headless Chromium, presses Skip to get transitions, and
# reports what a listener hears: kick offset per beat, drift, stalls, gaps,
# clicks, long tasks, stream request timing. See lagscope.py.
#
#   bash app/tests/lagscope/lagscope.sh [lagscope.py args...]
#   e.g. bash app/tests/lagscope/lagscope.sh --transitions 8
#        bash app/tests/lagscope/lagscope.sh --transitions 4 --throttle 20,30 --label tailscale-like
#   env (required, no defaults): LAGSCOPE_HOST (ssh target user@host; AUDIT_HOST is used when unset),
#        BASE (player url as seen from the host, e.g. http://<host address>:8099),
#   env (optional):
#        OUT (local report dir), KEEP=1 (keep raw recordings on the host), BROWSER=firefox (image djpro-lagscope-ff),
#        KICKTIME_DIR (local app/ with scripts/dj/kicktime.py, copied along) or KICKTIME_HOST_DIR (host dir holding scripts/dj/kicktime.py: kick offsets by the template detector),
#        DATA_DIR (a directory on the host, mounted read-only at /data: replay plans, listener notes)
#   replay a stored plan exactly (the acceptance test on known-bad mixes):
#        DATA_DIR=/tmp/djpro-lagscope-cal bash lagscope.sh --replay /data/plan-rainer.json --notes /data/notes.json \
#             --pairs 1860-1915,1915-1783 --no-visuals
# Runs in a throwaway container (djpro-lagscope-*, 2 CPUs, image djpro-audit-runner from the audit
# harness) on the host; the learning posts of the page are blocked, the player is not touched.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
H=${LAGSCOPE_HOST:-${AUDIT_HOST:-}}
if [ -z "$H" ] || [ -z "${BASE:-}" ]; then
  echo "usage: LAGSCOPE_HOST=<user@test-host> BASE=<player url seen from the host> bash $0 [lagscope.py args...]" >&2
  echo "  LAGSCOPE_HOST (or AUDIT_HOST) and BASE are required, there are no defaults" >&2; exit 2
fi
id="djpro-lagscope-$(date +%m%d%H%M%S)"
R=/tmp/$id
out=${OUT:-${TMPDIR:-/tmp}/djpro-lagscope/$id}
mkdir -p "$out"
min=$(date +%M)
if [ "${IGNORE_COOLDOWN:-0}" != 1 ] && [ "$min" -ge 50 ]; then
  echo "minute :$min: the test host cools down between :50 and :00, start again after the hour" >&2; exit 2
fi
ssh -o BatchMode=yes "$H" "mkdir -p $R/lagscope $R/audit $R/out"
if [ -n "${KICKTIME_DIR:-}" ] && [ -z "${KICKTIME_HOST_DIR:-}" ]; then   # a local app/ holding scripts/dj/kicktime.py: copy it along
  ssh -o BatchMode=yes "$H" "mkdir -p $R/kicktime"
  tar -C "$KICKTIME_DIR" -czf - scripts/dj | ssh -o BatchMode=yes "$H" "tar -xzf - -C $R/kicktime"
  KICKTIME_HOST_DIR=$R/kicktime
fi
tar -C "$here" -czf - lagscope.py probe.js deckkicks.py perform_measures.py Dockerfile.firefox | ssh -o BatchMode=yes "$H" "tar -xzf - -C $R/lagscope"
tar -C "$here/../audit" -czf - analyze.py Dockerfile | ssh -o BatchMode=yes "$H" "tar -xzf - -C $R/audit"
args=$(printf '%q ' "$@")
rc=0
ssh -o BatchMode=yes "$H" "bash -s" <<REMOTE || rc=1
set -euo pipefail
trap 'docker rm -f $id >/dev/null 2>&1 || true' EXIT
sum=\$(sha1sum $R/audit/Dockerfile | cut -c1-12)
if [ "\$(docker image inspect -f '{{index .Config.Labels "audit.sum"}}' djpro-audit-runner 2>/dev/null || true)" != "\$sum" ]; then
  nice docker build -q --label audit.sum="\$sum" -t djpro-audit-runner $R/audit >/dev/null
fi
img=djpro-audit-runner
if [ "${BROWSER:-chromium}" = firefox ]; then      # Firefox: its own image on top of the runner
  img=djpro-lagscope-ff
  fsum=\$( (echo \$sum; sha1sum $R/lagscope/Dockerfile.firefox) | sha1sum | cut -c1-12)
  if [ "\$(docker image inspect -f '{{index .Config.Labels "ff.sum"}}' \$img 2>/dev/null || true)" != "\$fsum" ]; then
    nice docker build -q --label ff.sum="\$fsum" -t \$img -f $R/lagscope/Dockerfile.firefox $R/lagscope >/dev/null
  fi
fi
timeout ${LAGSCOPE_TIMEOUT:-2400} docker run --rm --name $id --network host --cpus 2 --shm-size 512m \
  -v $R/lagscope:/lagscope:ro -v $R/audit:/audit:ro -v $R/out:/out ${DATA_DIR:+-v $DATA_DIR:/data:ro} ${KICKTIME_HOST_DIR:+-v $KICKTIME_HOST_DIR:/kicktime:ro} \
  \$img python /lagscope/lagscope.py --base $BASE --out /out ${KICKTIME_HOST_DIR:+--kicktime /kicktime} --browser ${BROWSER:-chromium} $args
REMOTE
scp -q "$H:$R/out/report.md" "$H:$R/out/report.json" "$out/" 2>/dev/null || true
if [ "${KEEP:-0}" = 1 ]; then echo "raw recordings kept on the host in $R/out"
else ssh -o BatchMode=yes "$H" "docker run --rm -v /tmp:/t alpine rm -rf /t/$id"; fi
echo "report: $out/report.md"
exit $rc
