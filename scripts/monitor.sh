#!/usr/bin/env bash
# Resource usage on BarPi: host totals plus this project's containers.
#
#   scripts/monitor.sh                       one snapshot
#   scripts/monitor.sh --every 60 --for 3600 > data/metrics.csv
#                                            CSV samples (sustained load, not just idle)
#   scripts/monitor.sh --summary data/metrics.csv
#                                            min / mean / max per column
#
# CPU% is measured over a 2 s window from /proc/stat, so a single sample is not
# just the idle instant. Read-only: it changes nothing on the host.
set -euo pipefail

cpu_percent() {
  local a b
  read -r -a a < <(grep '^cpu ' /proc/stat)
  sleep 2
  read -r -a b < <(grep '^cpu ' /proc/stat)
  local idle=$(( (b[4] + b[5]) - (a[4] + a[5]) ))
  local total=0 i
  for i in 1 2 3 4 5 6 7 8; do total=$(( total + b[i] - a[i] )); done
  awk -v t="$total" -v i="$idle" 'BEGIN { printf "%.1f", t ? 100 * (t - i) / t : 0 }'
}

sample() {  # one CSV row
  local load mem_avail swap_used temp disk cpu
  cpu=$(cpu_percent)
  load=$(cut -d' ' -f1-3 /proc/loadavg | tr ' ' ',')
  mem_avail=$(awk '/MemAvailable/ {printf "%d", $2/1024}' /proc/meminfo)
  swap_used=$(awk '/SwapTotal/ {t=$2} /SwapFree/ {f=$2} END {printf "%d", (t-f)/1024}' /proc/meminfo)
  temp=$(awk '{printf "%.1f", $1/1000}' /sys/class/thermal/thermal_zone0/temp 2>/dev/null || echo "")
  disk=$(df --output=pcent / | tail -1 | tr -dc 0-9)
  local containers
  containers=$(docker stats --no-stream --format '{{.Name}}={{.CPUPerc}}/{{.MemUsage}}' 2>/dev/null \
    | { grep '^bird-painting-' || true; } | sed 's/^bird-painting-//; s/-1=/=/; s/ //g' | tr '\n' ' ' | sed 's/ $//')
  echo "$(date -Iseconds),$cpu,$load,$mem_avail,$swap_used,$temp,$disk,\"$containers\""
}

header="time,cpu_pct,load1,load5,load15,mem_available_mib,swap_used_mib,cpu_temp_c,disk_used_pct,containers"

case ${1:-} in
  --every)
    every=$2; duration=${4:-3600}
    echo "$header"
    end=$((SECONDS + duration))
    while (( SECONDS < end )); do sample; sleep "$((every > 2 ? every - 2 : 0))"; done
    ;;
  --summary)
    awk -F, 'NR == 1 { for (i = 2; i <= 9; i++) name[i] = $i; next }
      { n++; for (i = 2; i <= 9; i++) { v = $i + 0; s[i] += v;
          if (n == 1 || v < lo[i]) lo[i] = v; if (n == 1 || v > hi[i]) hi[i] = v } }
      END { printf "%-20s %8s %8s %8s  (%d samples)\n", "", "min", "mean", "max", n;
            for (i = 2; i <= 9; i++) printf "%-20s %8.1f %8.1f %8.1f\n", name[i], lo[i], s[i] / n, hi[i] }' "$2"
    ;;
  *)
    echo "$header"
    sample
    ;;
esac
