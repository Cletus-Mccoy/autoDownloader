#!/usr/bin/env bash
# dropscope: plays a set on the RUNNING test player in Firefox and counts real output drops (see dropscope.py).
#   bash app/tests/lagscope/dropscope.sh --minutes 15 --visuals auto --decks-view
#   env: DS_HOST (ssh target), BASE (player url as the container sees it), CPUS (default 2),
#        NETEM ("50ms 20ms": tc netem delay on the container's own interface; bridge network, NET_ADMIN),
#        ASSETS (a local dir of dj/*.js served instead of the player's: test a fix without touching it),
#        OUT (local report dir)
# Needs the image djpro-lagscope-ff (lagscope's Firefox runner) on the host. One throwaway container,
# removed at the end with its /tmp dir; the player and its DB are not touched (its learning posts are blocked).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
H="${DS_HOST:?set DS_HOST to the ssh target (user@host) of a Docker host; there is no default}"
BASE="${BASE:?set BASE to the url of the player as the container sees it}"
id="djpro-dropscope-$(date +%m%d%H%M%S)"
R=/tmp/$id
out=${OUT:-/tmp/dropscope/$id}
mkdir -p "$out"
ssh -o BatchMode=yes "$H" "mkdir -p $R/ds $R/out $R/assets"
tar -C "$here" -czf - dropscope.py | ssh -o BatchMode=yes "$H" "tar -xzf - -C $R/ds"
if [ -n "${ASSETS:-}" ]; then tar -C "$ASSETS" -czf - . | ssh -o BatchMode=yes "$H" "tar -xzf - -C $R/assets"; fi
args=$(printf '%q ' "$@")
rc=0
ssh -o BatchMode=yes "$H" "bash -s" <<REMOTE || rc=1
set -euo pipefail
trap 'docker rm -f $id >/dev/null 2>&1 || true' EXIT
cat > $R/ds/run.sh <<'EOS'
set -e
if [ -n "\$NETEM" ]; then
  (apt-get update -qq && apt-get install -y -qq --no-install-recommends iproute2) >/dev/null 2>&1
  tc qdisc add dev eth0 root netem delay \$NETEM distribution normal
  tc qdisc show dev eth0
fi
pulseaudio -D --exit-idle-time=-1 2>/dev/null
sleep 1
pactl load-module module-null-sink sink_name=null rate=48000 >/dev/null && pactl set-default-sink null
exec python /ds/dropscope.py "\$@"
EOS
timeout ${DS_TIMEOUT:-3000} docker run --rm --name $id --cpus ${CPUS:-2} --shm-size 512m --cap-add NET_ADMIN -e NETEM="${NETEM:-}" \
  -v $R/ds:/ds:ro -v $R/out:/out -v $R/assets:/assets:ro --entrypoint sh \
  djpro-lagscope-ff /ds/run.sh --base $BASE --out /out ${ASSETS:+--assets /assets} $args
REMOTE
scp -q "$H:$R/out/report.json" "$out/" 2>/dev/null || true
if [ "${KEEP:-0}" = 1 ]; then echo "raw kept on the host in $R/out"
else ssh -o BatchMode=yes "$H" "docker run --rm -v /tmp:/t alpine rm -rf /t/$id"; fi
echo "report: $out/report.json"
exit $rc
