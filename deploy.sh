#!/usr/bin/env bash
# Run on BarPi, from the repository checkout. See docs/deployment.md.
#
#   ./deploy.sh preflight         check the host: arch, docker, free ports, RAM, disk
#   ./deploy.sh init              create .env and ./data, seed BirdNET-Go's config (once)
#   ./deploy.sh up [--dev]        start (with --dev: the Phase 1A test rig too)
#   ./deploy.sh down              stop this project's containers (nothing else)
#   ./deploy.sh status | logs [service]
#   ./deploy.sh backup            consistent snapshot of ./data and .env into ./backups
#   ./deploy.sh upgrade           back up, pull the tags now in .env, restart, check health
#   ./deploy.sh rollback [name]   restore the .env and data of a backup (default: latest)
#   ./deploy.sh metrics [args]    resource usage (scripts/monitor.sh)
set -euo pipefail
cd "$(dirname "$0")"

PROJECT=bird-painting
COMPOSE=(docker compose -p "$PROJECT")
PORT_VARS=(BIRDNET_GO_PORT FUGLERAMME_PORT CONTROLLER_PORT FUGLERAMME_SIM_PORT BIRDSIM_PORT RTSP_PORT)

say()  { printf '\033[1m%s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
die()  { printf '  \033[31m✗\033[0m %s\n' "$*" >&2; exit 1; }

env_value() {  # value of KEY in .env, else in .env.example
  local key=$1 file=.env
  [[ -f $file ]] || file=.env.example
  sed -n "s/^${key}=//p" "$file" | tail -1
}

dev_flag() { [[ ${1:-} == --dev ]] && echo "--profile dev" || true; }

preflight() {
  say "Preflight"
  [[ $(uname -m) == aarch64 || $(uname -m) == arm64 ]] && ok "arch $(uname -m)" || warn "arch $(uname -m): images are pinned for arm64 and amd64"
  docker version --format '{{.Server.Version}}' >/dev/null 2>&1 && ok "docker $(docker version --format '{{.Server.Version}}')" || die "docker is not running or not accessible"
  docker compose version >/dev/null 2>&1 && ok "$(docker compose version)" || die "docker compose v2 is missing"
  local ours busy=0
  ours=$("${COMPOSE[@]}" ps -q 2>/dev/null | wc -l | tr -d ' ')
  for var in "${PORT_VARS[@]}"; do
    local port; port=$(env_value "$var")
    if ss -Htln "sport = :$port" 2>/dev/null | grep -q .; then
      if [[ $ours -gt 0 ]] && docker ps --filter "label=com.docker.compose.project=$PROJECT" --format '{{.Ports}}' | grep -q ":$port->"; then
        ok "port $port ($var) is ours"
      else
        warn "port $port ($var) is already in use by something else"; busy=1
      fi
    else
      ok "port $port ($var) free"
    fi
  done
  local avail_mb; avail_mb=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)
  [[ $avail_mb -gt 2048 ]] && ok "RAM available ${avail_mb} MiB" || warn "only ${avail_mb} MiB RAM available"
  local free_gb; free_gb=$(df -BG --output=avail . | tail -1 | tr -dc 0-9)
  [[ $free_gb -gt 10 ]] && ok "disk free ${free_gb} GiB" || warn "only ${free_gb} GiB disk free"
  [[ $busy -eq 0 ]] || die "change the busy ports in .env before starting"
}

init() {
  say "Init"
  if [[ ! -f .env ]]; then
    cp .env.example .env
    sed -i.orig "s/^PUID=.*/PUID=$(id -u)/; s/^PGID=.*/PGID=$(id -g)/" .env && rm -f .env.orig  # GNU and BSD sed
    chmod 600 .env
    ok "created .env (PUID=$(id -u) PGID=$(id -g)); edit it, then run init again"
  fi
  # shellcheck disable=SC1091
  set -a; source .env; set +a
  [[ -n ${BIRDNET_LATITUDE:-} && -n ${BIRDNET_LONGITUDE:-} ]] || die "set BIRDNET_LATITUDE and BIRDNET_LONGITUDE in .env first"
  mkdir -p data/birdnet-go/config data/birdnet-go/data data/fugleramme data/fugleramme-sim \
           data/painting-controller data/birdsim backups
  local cfg=data/birdnet-go/config/config.yaml
  if [[ -f $cfg ]]; then
    ok "BirdNET-Go config exists; leaving it alone (change settings in its web UI)"
  else
    sed -e "s/__BIRDNET_LATITUDE__/${BIRDNET_LATITUDE}/" -e "s/__BIRDNET_LONGITUDE__/${BIRDNET_LONGITUDE}/" \
        -e "s/__BIRDNET_THRESHOLD__/${BIRDNET_THRESHOLD:-0.8}/" -e "s/__BIRDNET_THREADS__/${BIRDNET_THREADS:-2}/" \
        config/birdnet-go/config.yaml.template > "$cfg"
    ok "seeded $cfg"
  fi
  ok "data directories ready under ./data"
}

wait_healthy() {
  local deadline=$((SECONDS + ${1:-180})) unhealthy
  while (( SECONDS < deadline )); do
    unhealthy=$("${COMPOSE[@]}" ps --format '{{.Service}} {{.Health}}' | awk '$2 != "" && $2 != "healthy" {print $1}')
    [[ -z $unhealthy ]] && { ok "all health checks pass"; return 0; }
    sleep 5
  done
  warn "not healthy yet: $unhealthy (see ./deploy.sh logs)"; return 1
}

up() {
  [[ -f .env ]] || die "run ./deploy.sh init first"
  [[ -f data/birdnet-go/config/config.yaml ]] || die "run ./deploy.sh init first"
  say "Starting"
  # shellcheck disable=SC2046
  "${COMPOSE[@]}" $(dev_flag "${1:-}") up -d --build --remove-orphans
  wait_healthy 240 || true
  local host; host=$(env_value PUBLIC_HOST)
  echo
  echo "  BirdNET-Go           http://$host:$(env_value BIRDNET_GO_PORT)"
  echo "  Painting (live)      http://$host:$(env_value FUGLERAMME_PORT)"
  echo "  Controller           http://$host:$(env_value CONTROLLER_PORT)"
  if [[ ${1:-} == --dev ]]; then
    echo "  Painting (simulated) http://$host:$(env_value FUGLERAMME_SIM_PORT)"
    echo "  Audio simulator      http://$host:$(env_value BIRDSIM_PORT)"
    echo "  Virtual e-ink        http://$host:$(env_value CONTROLLER_PORT)/display/"
  fi
}

backup() {
  local name; name=${1:-$(date +%Y%m%d-%H%M%S)}
  local dir=backups/$name
  mkdir -p "$dir"
  say "Backup -> $dir"
  local running; running=$("${COMPOSE[@]}" ps --status running --services 2>/dev/null || true)
  # Stop the writers briefly so the SQLite files are consistent.
  if [[ -n $running ]]; then "${COMPOSE[@]}" stop birdnet-go painting-controller >/dev/null 2>&1 || true; fi
  tar -czf "$dir/data.tgz" --exclude=data/birdsim data
  if [[ -n $running ]]; then
    "${COMPOSE[@]}" start birdnet-go painting-controller >/dev/null 2>&1 || true
    wait_healthy 180 >/dev/null || warn "services not healthy yet after the backup (see ./deploy.sh status)"
  fi
  cp .env "$dir/env"
  chmod 600 "$dir/env"
  ok "data.tgz ($(du -h "$dir/data.tgz" | cut -f1)) and env saved"
  echo "$name"
}

upgrade() {
  say "Upgrade to: BirdNET-Go $(env_value BIRDNET_GO_TAG), Fugleramme $(env_value FUGLERAMME_TAG), MediaMTX $(env_value MEDIAMTX_TAG)"
  local name; name=$(backup "pre-upgrade-$(date +%Y%m%d-%H%M%S)" | tail -1)
  "${COMPOSE[@]}" --profile dev pull --ignore-buildable
  local dev=; [[ -n $("${COMPOSE[@]}" ps -q birdsim 2>/dev/null) ]] && dev=--dev
  up "$dev"
  ok "if something is wrong: ./deploy.sh rollback $name"
}

rollback() {
  local name=${1:-$(ls -1t backups | head -1)}
  local dir=backups/$name
  [[ -f $dir/data.tgz && -f $dir/env ]] || die "no backup named '$name' (see ls backups/)"
  say "Rollback to $name"
  read -r -p "  This replaces ./data and .env with the backup's. Continue? [y/N] " answer
  [[ $answer == [yY] ]] || die "aborted"
  local dev=; [[ -n $("${COMPOSE[@]}" ps -q birdsim 2>/dev/null) ]] && dev=--dev
  "${COMPOSE[@]}" --profile dev down
  local kept; kept="data.before-rollback-$(date +%Y%m%d-%H%M%S)"
  mv data "$kept"
  tar -xzf "$dir/data.tgz"
  # Downloaded test recordings are not in backups; carry them over.
  [[ -d $kept/birdsim ]] && mv "$kept/birdsim" data/birdsim
  cp "$dir/env" .env
  ok "restored (the replaced data is kept in $kept)"
  up "$dev"
}

case ${1:-help} in
  preflight) preflight ;;
  init)      init ;;
  up)        shift; up "${1:-}" ;;
  down)      "${COMPOSE[@]}" --profile dev down ;;
  status)    "${COMPOSE[@]}" --profile dev ps ;;
  logs)      shift; "${COMPOSE[@]}" --profile dev logs -f --tail 100 "$@" ;;
  backup)    shift; backup "${1:-}" ;;
  upgrade)   upgrade ;;
  rollback)  shift; rollback "${1:-}" ;;
  metrics)   shift; exec scripts/monitor.sh "$@" ;;
  *) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//' ;;
esac
