#!/usr/bin/env bash
# streamtest: a real set in headless Firefox over a slowed link (test only).
#
#   bash app/tests/streamtest/streamtest.sh <player container> <port> <profile> [seconds] [label]
#   profile: lan | <mbit>,<rtt ms>,<jitter ms>   e.g. 8,80,10   (tc netem on the player container's egress:
#            every byte the player sends waits rtt +- jitter and goes out at most at mbit; packets queue at most
#            ~120 ms, as a home link's)
#   env: H (ssh target, required), PLAYER_ADDR (required), SHARES (docker cpu-shares of the Firefox container: 8192 = a quiet client on a busy host), CONTROL=1 (an oscillator only: the host's noise), SECURE=1 (open the player at 127.0.0.1 through a forward in the container: AudioWorklets;
#        default: plain http to the host address, as the listener's Firefox does: no secure context, buffer decks)
# Firefox runs in a throwaway container djpro-stream-ff-* (2 CPUs, image djpro-lagscope-ff: playwright Firefox +
# a pulseaudio null sink at 48 kHz). The netem rule is removed afterwards. Report: summary.json printed.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
player=$1; port=$2; prof=$3; secs=${4:-600}; label=${5:-$prof}
H="${H:?set H to the ssh target (user@host) of a Docker host; there is no default}"
PLAYER_ADDR="${PLAYER_ADDR:?set PLAYER_ADDR to the address the player listens on}"
id="djpro-stream-ff-$(date +%H%M%S)-$$"
R=/tmp/$id
out=${OUT:-${TMPDIR:-/tmp}/dj-tests/streamtest/$label-$(date +%H%M%S)}
mkdir -p "$out"
ssh -o BatchMode=yes "$H" "mkdir -p $R/st $R/out"
tar -C "$here" -czf - ffstream.py probe.js fwd.py | ssh -o BatchMode=yes "$H" "tar -xzf - -C $R/st"
shape="true"
if [ "$prof" != lan ]; then
  IFS=, read -r mbit rtt jit <<< "$prof"
  # limit: packets of 1500 B that fit in ~120 ms at the rate (at least 20)
  lim=$(( mbit * 1000000 / 8 / 1500 * 120 / 1000 )); [ $lim -lt 20 ] && lim=20
  shape="tc qdisc replace dev eth0 root netem delay ${rtt}ms ${jit}ms rate ${mbit}mbit limit $lim"
fi
base=http://$PLAYER_ADDR:$port
fwd=""
if [ "${SECURE:-0}" = 1 ]; then
  base=http://127.0.0.1:18111
  fwd="python3 /st/fwd.py $PLAYER_ADDR $port & sleep 1;"
fi
rc=0
ssh -o BatchMode=yes "$H" "bash -s" <<REMOTE || rc=1
set -euo pipefail
unshape() { docker run --rm --network container:$player --cap-add NET_ADMIN alpine:3 sh -c 'apk add -q iproute2-tc >/dev/null 2>&1; tc qdisc del dev eth0 root 2>/dev/null; true' >/dev/null 2>&1 || true; docker rm -f $id >/dev/null 2>&1 || true; }
trap 'unshape; kill \$samp 2>/dev/null' EXIT
( while true; do echo "\$(date +%s.%N) \$(cut -d' ' -f1 /proc/loadavg) \$(head -1 /proc/stat)"; sleep 1; done ) > $R/out/host.txt & samp=\$!
docker run --rm --network container:$player --cap-add NET_ADMIN alpine:3 sh -c 'apk add -q iproute2-tc >/dev/null 2>&1; tc qdisc del dev eth0 root 2>/dev/null; $shape; tc qdisc show dev eth0'
timeout $((secs + 300)) docker run --rm --name $id --cpus 2 --cpu-shares ${SHARES:-1024} --shm-size 512m -v $R/st:/st:ro -v $R/out:/out --entrypoint sh djpro-lagscope-ff -c \
  "pulseaudio -D --exit-idle-time=-1 2>/dev/null; sleep 1; pactl load-module module-null-sink sink_name=null rate=48000 >/dev/null && pactl set-default-sink null; $fwd python3 /st/ffstream.py --base $base --seconds $secs --label $label --out /out ${CONTROL:+--control}"
REMOTE
scp -q "$H:$R/out/summary.json" "$H:$R/out/raw.json" "$H:$R/out/host.txt" "$out/" 2>/dev/null || true
ssh -o BatchMode=yes "$H" "docker run --rm -v /tmp:/t alpine:3 rm -rf /t/$id" || true
echo "report: $out/summary.json"
exit $rc
