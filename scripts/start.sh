#!/usr/bin/env bash
# Start the Hackstage demo with one command.
#
#   scripts/start.sh python  [options]   bare-metal Python: makes .venv (Python 3.11), installs requirements, runs uvicorn
#   scripts/start.sh docker  [options]   container: pulls the image from ghcr.io (or builds it), docker/podman compose up
#   scripts/start.sh stop                stops whatever this script started (Python process and/or containers)
#   scripts/start.sh status              is the app answering, and which cameras run
#   scripts/start.sh logs                follow the log (Python run) or the container log
#
# Options (python and docker):
#   --port N        port to serve on (default 8765; 8000 is taken on some PCs)
#   --no-seed       do not create the demo friend groups after start
# Options (python only):
#   --bg            run in the background (log: data/run/server.log, stop with: scripts/start.sh stop)
#   --lan           listen on all interfaces (other devices on the network can open it), default is this PC only
#   --keep-db       keep the database of the last run (default: start with a fresh one, as docs/SETUP.md advises)
#   --minimal       only the gate-1 face camera and the room-1 fall camera (for a weak laptop)
#   --cpu           run every model on the CPU even if a GPU / NPU is available
#   --intel         install the OpenVINO build of onnxruntime (Intel GPU / NPU); default: when one is found
#   --no-intel      keep the plain CPU build of onnxruntime
# Options (docker only):
#   --pull          pull the newest published image (default: pull only when there is no image here yet)
#   --build         build the image here instead (from the COMMITTED files: commit your changes first)
#   --reset         wipe the containers' data volume first (fresh database)
#   --intel         run the Intel iGPU image (:latest-intel, OpenVINO) instead of the CPU one
# A private package needs `docker login ghcr.io` to pull (see docker-compose.yml); if the pull fails the
# script builds the image here. HS_IMAGE / HS_IMAGE_INTEL pick another image or tag.
#
# Any HS_* variable already set in your shell wins over the defaults below (e.g. HS_TOKEN_ADMIN=secret scripts/start.sh python).
# Works on Linux, macOS and Git Bash on Windows.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
RUN_DIR="data/run"
PID_FILE="$RUN_DIR/vali.pid"
# a background app started before the rename still writes the old file: stop/logs must still find it
[[ ! -f "$PID_FILE" && -f "$RUN_DIR/hackstage.pid" ]] && PID_FILE="$RUN_DIR/hackstage.pid"
LOG_FILE="$RUN_DIR/server.log"
HS_IMAGE="${HS_IMAGE:-ghcr.io/bogdan-mario/hackstage:latest}"          # docker-compose.yml reads the same two variables
HS_IMAGE_INTEL="${HS_IMAGE_INTEL:-ghcr.io/bogdan-mario/hackstage:latest-intel}"
export HS_IMAGE HS_IMAGE_INTEL

say()  { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mwarning:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31merror:\033[0m %s\n' "$*" >&2; exit 1; }
usage() { awk 'NR>1 && !/^#/{exit} NR>1{sub(/^# ?/,""); print}' "$0"; exit "${1:-0}"; }

port_busy() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

wait_healthy() {  # wait_healthy PORT SECONDS [PID]
  local port=$1 limit=$2 pid=${3:-} i
  say "waiting for the app on port $port (the first start downloads the face and pose models, ~300 MB)..."
  for ((i = 0; i < limit; i += 2)); do
    if curl -fsS "http://127.0.0.1:$port/api/health" >/dev/null 2>&1; then return 0; fi
    if [[ -n "$pid" ]] && ! kill -0 "$pid" 2>/dev/null; then return 1; fi
    sleep 2
  done
  return 1
}

# ---------------------------------------------------------------- bare-metal Python

find_python311() {
  local cand
  if [[ -x .venv/bin/python ]]; then VENV_PY=.venv/bin/python; elif [[ -x .venv/Scripts/python.exe ]]; then VENV_PY=.venv/Scripts/python.exe; else VENV_PY=""; fi
  if [[ -n "$VENV_PY" ]] && "$VENV_PY" -c 'import sys; sys.exit(sys.version_info[:2] != (3, 11))' 2>/dev/null; then return 0; fi
  [[ -n "$VENV_PY" ]] && die ".venv exists but is not Python 3.11 (insightface/onnxruntime need 3.11). Remove .venv and run again."

  export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
  if command -v uv >/dev/null; then
    say "creating .venv with uv (Python 3.11)"
    uv venv .venv --python 3.11
  else
    for cand in python3.11 "py -3.11" python3 python; do
      if $cand -c 'import sys; sys.exit(sys.version_info[:2] != (3, 11))' 2>/dev/null; then
        say "creating .venv with $cand"
        $cand -m venv .venv
        break
      fi
    done
  fi
  if [[ -x .venv/bin/python ]]; then VENV_PY=.venv/bin/python; elif [[ -x .venv/Scripts/python.exe ]]; then VENV_PY=.venv/Scripts/python.exe; else
    die "Python 3.11 not found. Install uv (https://docs.astral.sh/uv/) or Python 3.11, then run again."
  fi
}

has_intel_accel() {  # an Intel NPU, or an Intel GPU, that OpenVINO could use (Linux)
  compgen -G "/dev/accel/accel*" >/dev/null && return 0
  grep -qs 0x8086 /sys/class/drm/card*/device/vendor
}

install_requirements() {  # install_requirements intel(0|1)
  local intel=$1 want have=""
  want="$(cksum < requirements.txt) intel=$intel"
  [[ "$intel" == 1 ]] && want+=" $(cksum < requirements-intel.txt)"
  [[ -f .venv/.requirements.stamp ]] && have="$(cat .venv/.requirements.stamp)"
  [[ "$want" == "$have" ]] && return 0
  say "installing requirements (first time takes a few minutes)"
  local pip=("$VENV_PY" -m pip)
  command -v uv >/dev/null && pip=(uv pip)
  local py=(); [[ "${pip[0]}" == uv ]] && py=(--python "$VENV_PY")
  "${pip[@]}" install "${py[@]}" -r requirements.txt
  # onnxruntime and onnxruntime-openvino ship the same module: keep exactly one of them
  if [[ "$intel" == 1 ]]; then
    say "Intel GPU/NPU found: installing the OpenVINO build of onnxruntime (--no-intel to skip)"
    "${pip[@]}" uninstall "${py[@]}" onnxruntime >/dev/null 2>&1 || true
    "${pip[@]}" install "${py[@]}" --reinstall -r requirements-intel.txt 2>/dev/null \
      || "${pip[@]}" install "${py[@]}" --force-reinstall -r requirements-intel.txt
  else
    "${pip[@]}" uninstall "${py[@]}" onnxruntime-openvino >/dev/null 2>&1 || true
    "${pip[@]}" install "${py[@]}" --reinstall onnxruntime 2>/dev/null || "${pip[@]}" install "${py[@]}" --force-reinstall onnxruntime
  fi
  echo "$want" > .venv/.requirements.stamp
}

demo_env() {  # sets defaults only where the caller has not set the variable already
  local minimal=$1 extra=""
  # live runs write alert snapshots to data/run/snapshots: data/snapshots holds the committed demo pictures, which a fresh
  # database would otherwise overwrite (event numbers restart at 1)
  : "${HS_DEMO:=1}" "${HS_DB:=data/demo_run.db}" "${HS_SNAPSHOTS:=data/run/snapshots}" "${HS_DEMO_WATCHLIST:=data/chokepoint/watchlist}"
  : "${HS_DEMO_VIDEO:=data/video/chokepoint_P1E_S1_C1.mp4}" "${HS_DEMO_VIDEO2:=data/video/fall_reel.mp4}"
  : "${HS_FALLS:=1}" "${HS_FALL_CAMS:=room-1}" "${HS_FALL_ZONE:=demo}"
  # glibc gives every thread its own malloc arena; with ~50 threads that alone held ~55 MB of fragmented memory
  : "${MALLOC_ARENA_MAX:=2}"
  export PYTHONUTF8=1 MALLOC_ARENA_MAX HS_DEMO HS_DB HS_SNAPSHOTS HS_DEMO_WATCHLIST HS_DEMO_VIDEO HS_DEMO_VIDEO2 HS_FALLS HS_FALL_CAMS HS_FALL_ZONE
  if [[ "$minimal" == 1 ]]; then
    : "${HS_FACE_CAMS:=gate-1}"; export HS_FACE_CAMS
    return
  fi
  # the bag and panic clips are not in the repo (licences): add their cameras only when the files are there
  [[ -f data/bags/aboda/video1.avi ]] && extra+="bag-1=data/bags/aboda/video1.avi,"
  [[ -f data/video/tamper_demo.mp4 ]] && extra+="tamper-1=data/video/tamper_demo.mp4,"
  [[ -f data/panic/Crowd-Activity-All.avi ]] && extra+="panic-1=data/panic/Crowd-Activity-All.avi,"
  : "${HS_DEMO_VIDEO3:=data/video/chokepoint_crowd_P2E_S5_C1.mp4}" "${HS_DEMO_EXTRA:=${extra%,}}"
  : "${HS_FACE_CAMS:=gate-1,door-crowd}" "${HS_DENSITY:=1}" "${HS_INTRUSION:=1}" "${HS_TAILGATE:=1}"
  export HS_DEMO_VIDEO3 HS_DEMO_EXTRA HS_FACE_CAMS HS_DENSITY HS_INTRUSION HS_TAILGATE
  if [[ "$extra" == *bag-1* ]];    then : "${HS_BAGS:=1}" "${HS_BAG_CAMS:=bag-1}" "${HS_BAG_UNATTENDED_S:=10}"; export HS_BAGS HS_BAG_CAMS HS_BAG_UNATTENDED_S; fi
  if [[ "$extra" == *tamper-1* ]]; then : "${HS_TAMPER:=1}" "${HS_TAMPER_CAMS:=tamper-1}"; export HS_TAMPER HS_TAMPER_CAMS; fi
  if [[ "$extra" == *panic-1* ]];  then : "${HS_PANIC:=1}" "${HS_PANIC_CAMS:=panic-1}"; export HS_PANIC HS_PANIC_CAMS; fi
}

seed_groups_local() {
  say "creating the demo friend groups"
  "$VENV_PY" scripts/seed_groups.py "http://127.0.0.1:$1" || warn "seeding friend groups failed (the app still runs)"
}

cmd_python() {
  local port=8765 bg=0 host=127.0.0.1 keep=0 minimal=0 seed=1 intel=auto
  while [[ $# -gt 0 ]]; do
    case $1 in
      --port) port=${2:?--port needs a number}; shift ;;
      --bg) bg=1 ;; --lan) host=0.0.0.0 ;; --keep-db) keep=1 ;; --minimal) minimal=1 ;;
      --cpu) export HS_DEVICE=cpu ;; --no-seed) seed=0 ;; --intel) intel=1 ;; --no-intel) intel=0 ;;
      -h|--help) usage ;; *) die "unknown option: $1 (see scripts/start.sh --help)" ;;
    esac
    shift
  done
  port_busy "$port" && die "port $port is already in use (another Hackstage? try: scripts/start.sh stop, or --port 8766)"
  [[ -d data/video ]] || die "data/video is missing: the demo clips come with the repo (git lfs?) or from scripts/fetch_demo_data.py"

  find_python311
  if [[ "$intel" == auto ]]; then if has_intel_accel; then intel=1; else intel=0; fi; fi
  install_requirements "$intel"
  demo_env "$minimal"
  mkdir -p "$RUN_DIR"
  if [[ "$keep" == 0 ]]; then rm -f "$HS_DB" "$HS_DB-wal" "$HS_DB-shm"; fi

  local cams="gate-1 room-1${HS_DEMO_VIDEO3:+ door-crowd}" item
  IFS=, read -ra items <<< "${HS_DEMO_EXTRA:-}"
  for item in "${items[@]}"; do cams+=" ${item%%=*}"; done
  say "cameras: $cams  |  database: $HS_DB"
  local url="http://localhost:$port"
  [[ "$host" == 0.0.0.0 ]] && warn "--lan: anyone on this network can open the console. Set HS_TOKEN_ADMIN etc. outside the demo."

  if [[ "$bg" == 1 ]]; then
    nohup "$VENV_PY" -m uvicorn app.api:app --host "$host" --port "$port" > "$LOG_FILE" 2>&1 &
    local pid=$!
    echo "$pid" > "$PID_FILE"
    if wait_healthy "$port" 900 "$pid"; then
      [[ "$seed" == 1 ]] && seed_groups_local "$port"
      say "running in the background (pid $pid): open $url"
      say "log: $LOG_FILE   stop: scripts/start.sh stop"
    else
      tail -n 30 "$LOG_FILE" >&2; die "the app did not start (full log: $LOG_FILE)"
    fi
  else
    if [[ "$seed" == 1 ]]; then
      ( wait_healthy "$port" 900 >/dev/null && seed_groups_local "$port" && say "ready: open $url" ) &
    fi
    say "starting in the foreground: open $url once it says 'startup complete' (Ctrl+C stops it)"
    exec "$VENV_PY" -m uvicorn app.api:app --host "$host" --port "$port"
  fi
}

# ---------------------------------------------------------------- Docker / Podman

find_engine() {
  if command -v docker >/dev/null && docker info >/dev/null 2>&1; then ENGINE=docker
  elif command -v podman >/dev/null; then ENGINE=podman
  elif command -v docker >/dev/null; then die "docker is installed but not running (start Docker Desktop / the docker service)"
  else die "neither docker nor podman found. Use 'scripts/start.sh python' instead, or install Docker."; fi
  if $ENGINE compose version >/dev/null 2>&1; then COMPOSE=("$ENGINE" compose)
  elif command -v docker-compose >/dev/null; then COMPOSE=(docker-compose)
  elif command -v podman-compose >/dev/null; then COMPOSE=(podman-compose)
  else die "no compose tool found (docker compose plugin, docker-compose or podman-compose)"; fi
}

cmd_docker() {
  local port=8765 build=0 pull=0 reset=0 seed=1 intel=0
  while [[ $# -gt 0 ]]; do
    case $1 in
      --port) port=${2:?--port needs a number}; shift ;;
      --build) build=1 ;; --pull) pull=1 ;; --reset) reset=1 ;; --no-seed) seed=0 ;; --intel) intel=1 ;;
      -h|--help) usage ;; *) die "unknown option: $1 (see scripts/start.sh --help)" ;;
    esac
    shift
  done
  find_engine
  export HS_PORT=$port
  local image=$HS_IMAGE service=app accel=cpu profile=()
  if [[ "$intel" == 1 ]]; then
    image=$HS_IMAGE_INTEL service=app-intel accel=intel profile=(--profile intel)
    [[ -e /dev/dri/renderD128 ]] || die "--intel needs an Intel GPU at /dev/dri/renderD128"
    RENDER_GID="$(stat -c %g /dev/dri/renderD128)"; export RENDER_GID
  fi
  if [[ "$build" == 0 ]] && { [[ "$pull" == 1 ]] || ! $ENGINE image inspect "$image" >/dev/null 2>&1; }; then
    say "pulling $image"
    if ! $ENGINE pull "$image"; then
      [[ "$pull" == 1 ]] && die "could not pull $image (log in first: see the top of docker-compose.yml)"
      warn "could not pull $image (if the package is private, log in to ghcr.io: see docker-compose.yml); building it here instead"
      build=1
    fi
  fi
  if [[ "$build" == 1 ]]; then
    [[ -n "$(git status --porcelain --untracked-files=no 2>/dev/null)" ]] && \
      warn "you have uncommitted changes: the image is built from the last COMMIT, so they will not be in it"
    say "building $image with $ENGINE from the committed files (a few minutes the first time)"
    git archive --format=tar HEAD | $ENGINE build --build-arg ACCEL="$accel" -t "$image" -
  fi
  [[ "$reset" == 1 ]] && { say "removing old containers and volumes"; "${COMPOSE[@]}" --profile intel down -v >/dev/null 2>&1 || true; }
  port_busy "$port" && ! "${COMPOSE[@]}" "${profile[@]}" ps -q "$service" 2>/dev/null | grep -q . && die "port $port is already in use (try --port 8766)"
  mkdir -p "$RUN_DIR" && echo "$service" > "$RUN_DIR/docker-service"
  say "starting $service with ${COMPOSE[*]}"
  "${COMPOSE[@]}" "${profile[@]}" up -d "$service"
  if ! wait_healthy "$port" 900; then
    "${COMPOSE[@]}" "${profile[@]}" logs --tail 30 "$service" >&2 || true
    die "the container did not become healthy (see: scripts/start.sh logs)"
  fi
  if [[ "$seed" == 1 ]]; then
    say "creating the demo friend groups"
    "${COMPOSE[@]}" --profile setup run --rm seed-groups || warn "seeding friend groups failed (the app still runs)"
  fi
  say "running: open http://localhost:$port   (stop: scripts/start.sh stop, fresh data: --reset)"
  curl -fsS "http://127.0.0.1:$port/api/health" | sed -n 's/.*"roles":\({[^}]*}\).*/    models run on: \1/p'; echo
  say "note: the bag and panic cameras are skipped in the container (their clips cannot be redistributed)"
}

# ---------------------------------------------------------------- stop / status / logs

cmd_stop() {
  local stopped=0
  if [[ -f "$PID_FILE" ]]; then
    local pid; pid="$(cat "$PID_FILE")"
    if kill -0 "$pid" 2>/dev/null; then
      say "stopping the Python app (pid $pid)"; kill "$pid"; stopped=1
      # wait for it to exit: a quick restart would otherwise delete the database the old process still writes to
      local i; for ((i = 0; i < 40; i++)); do kill -0 "$pid" 2>/dev/null || break; sleep 0.25; done
      kill -0 "$pid" 2>/dev/null && { warn "still running after 10 s: forcing it"; kill -9 "$pid" 2>/dev/null || true; }
    fi
    rm -f "$PID_FILE"
  fi
  if ( find_engine ) >/dev/null 2>&1; then
    find_engine
    if "${COMPOSE[@]}" --profile intel ps -q 2>/dev/null | grep -q .; then
      say "stopping the containers"; "${COMPOSE[@]}" --profile intel down; stopped=1
    fi
  fi
  [[ "$stopped" == 1 ]] || say "nothing started by this script is running (a foreground run stops with Ctrl+C)"
}

cmd_status() {
  local port=${HS_PORT:-8765}
  [[ "${1:-}" == --port ]] && port=${2:?}
  if curl -fsS "http://127.0.0.1:$port/api/health" >/dev/null 2>&1; then
    say "up on http://localhost:$port"
    local auth=()   # with access tokens configured the camera list needs one (any role may read it)
    local tok="${HS_TOKEN_ADMIN:-${HS_TOKEN_OPERATOR:-${HS_TOKEN_VIEWER:-${HS_TOKEN:-}}}}"
    [[ -n "$tok" ]] && auth=(-H "x-token: $tok")
    curl -fsS ${auth[@]+"${auth[@]}"} "http://127.0.0.1:$port/api/cameras" | tr '{' '\n' | sed -n 's/.*"id":"\([^"]*\)".*"status":"\([^"]*\)".*"fps":\([0-9.]*\).*/  \1: \2, \3 fps/p'; echo
  else
    say "not answering on port $port"; exit 1
  fi
}

cmd_logs() {
  if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then exec tail -f "$LOG_FILE"; fi
  find_engine
  local service; service="$(cat "$RUN_DIR/docker-service" 2>/dev/null || echo app)"
  exec "${COMPOSE[@]}" --profile intel logs -f "$service"
}

case "${1:-}" in
  python|bare|local) shift; cmd_python "$@" ;;
  docker|container|podman) shift; cmd_docker "$@" ;;
  stop) cmd_stop ;;
  status) shift; cmd_status "$@" ;;
  logs) cmd_logs ;;
  -h|--help|help) usage ;;
  "") usage 1 ;;
  *) die "unknown command: $1 (python, docker, stop, status, logs)" ;;
esac
