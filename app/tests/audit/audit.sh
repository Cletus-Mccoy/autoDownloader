#!/usr/bin/env bash
# Transition audit: plays planned transitions of a worktree's player through its
# real DJ engine in headless Chromium on the test host, measures them, and
# copies the report back. See README.md.
#
#   bash app/tests/audit/audit.sh <autoDownloader worktree> ["set description" ...] [n per plan]
#   env: PARALLEL (3), OUT (local report dir), PLAN_FILES (saved plan JSONs to replay, space separated),
#        KEEP=1 (keep the recordings on the host), AUDIT_HOST (required: ssh target user@host, no default), LABEL, SELFTEST=1 (add the self-test)
#   bash app/tests/audit/audit.sh <worktree> selftest      # only the made-up tracks with known errors
set -euo pipefail
: "${AUDIT_HOST:?usage: AUDIT_HOST=<user@test-host> bash $0 <worktree> [plans...] (AUDIT_HOST is required, there is no default)}"
here=$(cd "$(dirname "$0")" && pwd)
wt=$(cd "$1" && pwd); shift
plans=(); n=${N:-0}
st_flag=""; [ "${SELFTEST:-0}" = 1 ] && st_flag="--selftest"
for a in "$@"; do
  if [[ $a =~ ^[0-9]+$ ]]; then n=$a
  elif [ "$a" = selftest ]; then st_flag="--selftest"; PLAN_FILES=${PLAN_FILES:-none}
  else plans+=("$a"); fi
done
[ "${PLAN_FILES:-}" = none ] && PLAN_FILES=""
if [ ${#plans[@]} -eq 0 ] && [ -z "${PLAN_FILES:-}" ] && [ -z "$st_flag" ]; then
  plans=("afternoon coding lets go disco funky for 1h uptempo fun song" "techno warehouse 1 hour")
fi
H=$AUDIT_HOST
IMAGE_APP=${IMAGE_APP:-cletusmccoy/auto-downloader@sha256:13a964d61da2ad76b40914fdd41161901e38e7d2c8c50bd08ce89844e36acdee}
SRC_DATA=${SRC_DATA:-/tmp/djviz-test/data}           # read only: copied, never written
name=$(basename "$wt" | tr -c 'a-zA-Z0-9\n' '-' | cut -c1-30)
commit=$(git -C "$wt" rev-parse --short HEAD 2>/dev/null || echo nogit)
[ -n "$(git -C "$wt" status --porcelain -- app 2>/dev/null)" ] && commit="$commit+dirty"
id="djpro-audit-$name-$(date +%m%d%H%M%S)"
port=$((18100 + RANDOM % 800))
out=${OUT:-${TMPDIR:-/tmp}/djpro-audit/$id}
label=${LABEL:-"$name @ $commit"}
R=/tmp/$id
mkdir -p "$out"
printf '%s\n' "${plans[@]+"${plans[@]}"}" > "$out/plans.txt"

echo "audit $id: $label, port $port, ${#plans[@]} plan(s), n=$n"
ssh -o BatchMode=yes "$H" "mkdir -p $R/audit $R/out $R/data $R/plans"
tar -C "$wt" -czf - app | ssh -o BatchMode=yes "$H" "tar -xzf - -C $R"
tar -C "$here" -czf - Dockerfile tap.js run_audit.py analyze.py | ssh -o BatchMode=yes "$H" "tar -xzf - -C $R/audit"
scp -q "$out/plans.txt" "$H:$R/plans/plans.txt"
pf_args=""
for f in ${PLAN_FILES:-}; do scp -q "$f" "$H:$R/plans/$(basename "$f")"; pf_args="$pf_args --plan-file /plans/$(basename "$f")"; done

rc=0
args=$(printf '%q ' "$id" "$R" "$port" "$IMAGE_APP" "$SRC_DATA" "$n" "${PARALLEL:-3}" "$pf_args" "${KEEP:-0}" "$label" "$st_flag")
ssh -o BatchMode=yes "$H" "bash -s -- $args" <<'REMOTE' || rc=1
set -euo pipefail
id=$1 R=$2 port=$3 IMAGE_APP=$4 SRC=$5 n=$6 par=$7 pf_args=$8 keep=$9 label=${10} st_flag=${11}
cleanup() {
  docker rm -f "$id-app" "$id-run" >/dev/null 2>&1 || true
}
trap cleanup EXIT
# runner image, rebuilt when its Dockerfile changes
sum=$(sha1sum "$R/audit/Dockerfile" | cut -c1-12)
if [ "$(docker image inspect -f '{{index .Config.Labels "audit.sum"}}' djpro-audit-runner 2>/dev/null || true)" != "$sum" ]; then
  echo "building djpro-audit-runner ($sum)"
  nice docker build -q --label audit.sum="$sum" -t djpro-audit-runner "$R/audit" >/dev/null
fi
# a consistent copy of the library and DJ databases: copy the files (db, wal, shm) from the
# read-only source, then fold the WAL in and check the copy; plus the rest of data/
docker run --rm -v "$SRC":/src:ro -v "$R/data":/dst python:3.12-slim sh -ec '
  cd /src && for f in $(find . -type f ! -path "./logs/*"); do mkdir -p "/dst/$(dirname $f)"; cp -p "$f" "/dst/$f"; done
  python - <<PY
import sqlite3
for rel in ("library.db", "dj/dj.db"):
    c = sqlite3.connect(f"/dst/{rel}")
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    ok = c.execute("PRAGMA quick_check").fetchone()[0]
    print(rel, ok)
    c.close()
PY
  chmod -R a+rwX /dst'
mkdir -p "$R/app/data" "$R/app/downloads" "$R/app/local-library"
docker run -d --name "$id-app" -p 127.0.0.1:$port:8080 -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$R/app":/app:ro -v "$R/data":/app/data \
  -v /mnt/nas/music-youtube:/app/downloads:ro -v /mnt/nas/music:/app/local-library:ro \
  "$IMAGE_APP" python /app/app.py >/dev/null
for i in $(seq 1 60); do curl -fs -o /dev/null "http://127.0.0.1:$port/api/dj/status" && break; sleep 1; done
curl -fs "http://127.0.0.1:$port/api/dj/status"; echo
docker run --rm --name "$id-run" --network host -v "$R/audit":/audit:ro -v "$R/out":/out -v "$R/plans":/plans:ro \
  djpro-audit-runner python /audit/run_audit.py --base "http://127.0.0.1:$port" --out /out \
  --plan-list /plans/plans.txt $pf_args --n "$n" --parallel "$par" --label "$label" $st_flag
REMOTE
scp -q "$H:$R/out/report.md" "$H:$R/out/report.json" "$out/" 2>/dev/null || true
scp -q "$H:$R/out/plan-*.json" "$out/" 2>/dev/null || true
if [ "${KEEP:-0}" = 1 ]; then echo "recordings kept on the host in $R/out/rec"
else ssh -o BatchMode=yes "$H" "docker run --rm -v /tmp:/t alpine rm -rf /t/$id"; fi
echo "report: $out/report.md"
exit $rc
