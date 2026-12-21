#!/usr/bin/env bash
# perf_sampler.sh <file> [tag]: every 5 s one host line (load, /proc/stat cpu, MemAvailable kB)
# and one line per container (docker stats). Stopped by perf.sh (pkill -f "perf_sampler.sh <dir>").
f=$1
while true; do
  ts=$(date +%s)
  echo "H $ts $(cut -d' ' -f1-3 /proc/loadavg) $(head -1 /proc/stat) MEMAVAIL $(awk '/MemAvailable/{print $2}' /proc/meminfo)" >> "$f"
  docker stats --no-stream --format "S $ts {{.Name}}|{{.CPUPerc}}|{{.MemUsage}}|{{.NetIO}}" >> "$f" 2>/dev/null
  sleep 5
done
