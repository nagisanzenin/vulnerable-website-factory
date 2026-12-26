#!/usr/bin/env bash
# Build and run one vulnerable lab locally, then optionally expose it over a Cloudflare quick
# tunnel. Handles both lab shapes: a Docker Compose lab (e.g. assets/enterprise-base, the
# "ledgerly" base) and a single-container lab with a bare Dockerfile (e.g. examples/ledgerly-idor,
# tideport-sqli). The flag is generated per run and passed only at runtime via LAB_FLAG; it is
# never written to the image.
#
# Usage:
#   scripts/run-lab.sh <lab-dir> [options]
#
# Options:
#   --port N            Host port to publish (default: a free port chosen automatically)
#   --tunnel            After the app is healthy, open a Cloudflare quick tunnel and print the URL
#   --protocol P        cloudflared tunnel transport (quic|http2|auto; default: auto). Use http2
#                       on networks that block UDP/7844, where the default QUIC dial times out.
#   --slots "a=b,c=d"   LAB_SLOTS for a compose lab (selects vulnerable slot variants)
#   --flag FLAG{...}    Use this flag instead of generating one (must match FLAG{[A-Za-z0-9_-]{24,}})
#   --name NAME         Container/image name (default: the lab directory's basename)
#   --container-port N  Port the app listens on inside the container (default: 3000)
#   --no-build          Reuse the existing image instead of rebuilding
#   -h, --help          Show this help
#
# Examples:
#   scripts/run-lab.sh assets/enterprise-base --slots "invite.accept=unbound_email,attachment.fetch=any_member" --tunnel
#   scripts/run-lab.sh examples/ledgerly-idor --tunnel
set -euo pipefail

die() { printf 'error: %b\n' "$*" >&2; exit 1; }

usage() { sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

sha256_prefix() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum | cut -c1-12
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 | cut -c1-12
  elif command -v python3 >/dev/null 2>&1; then
    python3 -c 'import hashlib, sys; print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest()[:12])'
  else
    die "need sha256sum, shasum, or python3 to compute the flag digest"
  fi
}

LAB_DIR=""
HOST_PORT=""
PORT_PINNED=0
CONTAINER_PORT="3000"
WANT_TUNNEL=0
PROTOCOL="auto"
SLOTS=""
FLAG=""
NAME=""
DO_BUILD=1

while [ $# -gt 0 ]; do
  case "$1" in
    --port) [ $# -ge 2 ] || die "--port requires a value"; HOST_PORT="$2"; PORT_PINNED=1; shift 2 ;;
    --tunnel) WANT_TUNNEL=1; shift ;;
    --protocol) [ $# -ge 2 ] || die "--protocol requires a value"; PROTOCOL="$2"; shift 2 ;;
    --slots) [ $# -ge 2 ] || die "--slots requires a value"; SLOTS="$2"; shift 2 ;;
    --flag) [ $# -ge 2 ] || die "--flag requires a value"; FLAG="$2"; shift 2 ;;
    --name) [ $# -ge 2 ] || die "--name requires a value"; NAME="$2"; shift 2 ;;
    --container-port) [ $# -ge 2 ] || die "--container-port requires a value"; CONTAINER_PORT="$2"; shift 2 ;;
    --no-build) DO_BUILD=0; shift ;;
    -h|--help) usage 0 ;;
    -*) die "unknown option: $1 (try --help)" ;;
    *) [ -z "$LAB_DIR" ] || die "only one lab dir allowed"; LAB_DIR="$1"; shift ;;
  esac
done

case "$PROTOCOL" in
  auto|quic|http2) : ;;
  *) die "invalid --protocol: $PROTOCOL (must be auto, quic, or http2)" ;;
esac

if [ -n "$HOST_PORT" ] && ! [[ "$HOST_PORT" =~ ^[0-9]+$ ]]; then
  die "invalid --port: $HOST_PORT"
fi
if ! [[ "$CONTAINER_PORT" =~ ^[0-9]+$ ]]; then
  die "invalid --container-port: $CONTAINER_PORT"
fi

if [ -n "$FLAG" ]; then
  [[ "$FLAG" =~ ^FLAG\{[A-Za-z0-9_-]{24,}\}$ ]] || die "flag must match FLAG{[A-Za-z0-9_-]{24,}}"
fi

[ -n "$LAB_DIR" ] || usage 1
[ -d "$LAB_DIR" ] || die "lab dir not found: $LAB_DIR"
command -v docker >/dev/null 2>&1 || die "docker is not on PATH"

[ -n "$NAME" ] || NAME="$(basename "$(cd "$LAB_DIR" && pwd)")"
NAME="$(printf '%s' "$NAME" | tr '[:upper:]' '[:lower:]' | sed 's/[^a-z0-9._-]/-/g; s/^[^a-z0-9]*//')"
[ -n "$NAME" ] || die "invalid container/project name after sanitization"

# A free host port, if none was requested.
free_port() {
  if command -v python3 >/dev/null 2>&1; then
    python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()'
  else
    echo $(( (RANDOM % 20000) + 20000 ))
  fi
}
[ -n "$HOST_PORT" ] || HOST_PORT="$(free_port)"

# A runtime flag, if none was supplied. Random, 32 chars of the flag alphabet. Read a bounded
# chunk and slice in the shell so no pipe closes early (which would trip pipefail via SIGPIPE).
if [ -z "$FLAG" ]; then
  rand="$(head -c 512 /dev/urandom | LC_ALL=C tr -dc 'A-Za-z0-9_-')"
  [ "${#rand}" -ge 32 ] || die "could not generate a random flag"
  FLAG="FLAG{${rand:0:32}}"
fi
[[ "$FLAG" =~ ^FLAG\{[A-Za-z0-9_-]{24,}\}$ ]] || die "flag must match FLAG{[A-Za-z0-9_-]{24,}}"
FLAG_SHA="$(printf '%s' "$FLAG" | sha256_prefix)"

COMPOSE_FILE=""
for f in compose.yaml compose.yml docker-compose.yaml docker-compose.yml; do
  [ -f "$LAB_DIR/$f" ] && { COMPOSE_FILE="$f"; break; }
done

if [ -n "$COMPOSE_FILE" ]; then
  # Docker Compose v2 strips '.' from project names; replace dots so container labels match state files.
  NAME="$(printf '%s' "$NAME" | tr '.' '-' | sed 's/^[^a-z0-9]*//')"
  [ -n "$NAME" ] || die "invalid compose project name after sanitization"
fi

LOCAL_URL="http://127.0.0.1:${HOST_PORT}"
ABS_LAB_DIR="$(cd "$LAB_DIR" && pwd -P)"
MODE="$([ -n "$COMPOSE_FILE" ] && echo compose || echo single)"

# Record the lab in .factory/labs/<name>.json so the factory console can list, stop and delete
# it (and close its tunnel) later. Best effort: a lab runs fine without it.
STATE_DIR="${FACTORY_STATE_DIR:-$(cd "$(dirname "$0")/.." && pwd)/.factory/labs}"
STATE_CLEARED=0
write_state() {  # write_state [--update-only] <public_url> <tunnel_pid>
  [ "$STATE_CLEARED" -eq 0 ] || return 0
  local update_only=0
  if [ "${1:-}" = "--update-only" ]; then
    update_only=1
    shift
  fi
  command -v python3 >/dev/null 2>&1 || return 0
  python3 - "$STATE_DIR" "$NAME" "$ABS_LAB_DIR" "$MODE" "$LOCAL_URL" "${1:-}" "${2:-}" "$update_only" <<'PY' >/dev/null 2>&1 || true
import json, os, sys, tempfile, time
state_dir, name, lab_dir, mode, local_url, public_url, tunnel_pid, update_only = sys.argv[1:9]
path = os.path.join(state_dir, name + ".json")
if update_only == "1" and not os.path.exists(path):
    sys.exit(0)
os.makedirs(state_dir, mode=0o700, exist_ok=True)
started = int(time.time())
try:
    with open(path, encoding="utf-8") as fh:
        prev = json.load(fh)
    if isinstance(prev, dict):
        prev_started = prev.get("started_at")
        if prev.get("local_url") == local_url and isinstance(prev_started, int) and not isinstance(prev_started, bool):
            started = prev_started
except (OSError, ValueError):
    if update_only == "1" and not os.path.exists(path):
        sys.exit(0)
data = {"name": name, "lab_dir": lab_dir, "mode": mode, "local_url": local_url,
        "public_url": public_url or None, "tunnel_pid": int(tunnel_pid) if tunnel_pid else None,
        "started_at": started}
fd, tmp = tempfile.mkstemp(dir=state_dir, prefix=f".{name}.", suffix=".tmp")
closed = False
try:
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        closed = True
        json.dump(data, fh, indent=2)
    if update_only == "1" and not os.path.exists(path):
        os.unlink(tmp)
        sys.exit(0)
    os.replace(tmp, path)
except Exception:
    if not closed:
        try:
            os.close(fd)
        except OSError:
            pass
    try:
        os.unlink(tmp)
    except OSError:
        pass
    raise
PY
}

cleanup_containers() {
  if [ -n "$COMPOSE_FILE" ]; then
    ( cd "$LAB_DIR" && docker compose -p "$NAME" down -v >/dev/null 2>&1 ) || true
  else
    docker rm -f -- "$NAME" >/dev/null 2>&1 || true
  fi
  STATE_CLEARED=1
  rm -f "$STATE_DIR/$NAME.json" 2>/dev/null || true
}

echo "== run-lab =="
echo "  lab dir   : $LAB_DIR"
echo "  mode      : $([ -n "$COMPOSE_FILE" ] && echo "compose ($COMPOSE_FILE)" || echo "single container")"
echo "  name      : $NAME"
echo "  host port : $HOST_PORT -> container $CONTAINER_PORT"
echo "  flag      : generated (sha256 ${FLAG_SHA}...)  [not baked into the image]"
[ -n "$SLOTS" ] && echo "  slots     : $SLOTS"
echo

if [ -n "$COMPOSE_FILE" ]; then
  ( cd "$LAB_DIR"
    export APP_HOST_PORT="$HOST_PORT" APP_BIND="127.0.0.1" \
           LAB_SLOTS="$SLOTS" LAB_FLAG="$FLAG" LAB_PLAYER_PASSWORD="${LAB_PLAYER_PASSWORD:-Player-Pass-2026}"
    if [ "$DO_BUILD" -eq 1 ]; then docker compose -p "$NAME" up --build -d; else docker compose -p "$NAME" up -d; fi )
else
  [ -f "$LAB_DIR/Dockerfile" ] || die "no compose file and no Dockerfile in $LAB_DIR"
  if [ "$DO_BUILD" -eq 1 ] && grep -q 'vwf-chassis' "$LAB_DIR/Dockerfile"; then
    python3 "$(dirname "$0")/chassis.py" ensure || die "could not build the lab chassis image"
  fi
  if [ "$DO_BUILD" -eq 1 ]; then ( cd "$LAB_DIR" && docker build -t "$NAME" . ); fi
  # Docker Desktop (especially on WSL) sometimes fails to publish a port that was free a moment
  # ago ("ports are not available" / "/forwards/expose ... 500"). Unless the caller pinned a
  # port, pick another free port and try again instead of failing a finished build.
  RUN_ENV=(-e LAB_FLAG)
  if [ "$WANT_TUNNEL" -eq 1 ]; then
    RUN_ENV+=(-e TRUST_PROXY=1 -e COOKIE_SECURE=1)
  fi
  attempt=1
  while :; do
    docker rm -f -- "$NAME" >/dev/null 2>&1 || true
    if run_err="$(LAB_FLAG="$FLAG" docker run -d --name "$NAME" --label "vwf.lab=$NAME" \
        -p "127.0.0.1:${HOST_PORT}:${CONTAINER_PORT}" "${RUN_ENV[@]}" "$NAME" 2>&1 >/dev/null)"; then
      break
    fi
    printf '%s\n' "$run_err" >&2
    if [ "$PORT_PINNED" -eq 0 ] && [ "$attempt" -lt 5 ] \
        && printf '%s' "$run_err" | grep -qiE 'ports are not available|port is already allocated|address already in use|/forwards/expose'; then
      attempt=$((attempt + 1))
      HOST_PORT="$(free_port)"
      LOCAL_URL="http://127.0.0.1:${HOST_PORT}"
      echo "docker could not publish that port; retrying on ${HOST_PORT} (attempt ${attempt}/5)"
      continue
    fi
    cleanup_containers
    die "docker run failed"
  done
fi

printf 'waiting for %s/healthz ' "$LOCAL_URL"
healthy=0
for _ in $(seq 1 60); do
  if curl -fsS "${LOCAL_URL}/healthz" >/dev/null 2>&1; then healthy=1; break; fi
  printf '.'; sleep 2
done
echo
if [ "$healthy" -ne 1 ]; then
  cleanup_containers
  die "app did not become healthy on ${LOCAL_URL} (check: docker ps / logs)"
fi
echo "app is up: ${LOCAL_URL}"
write_state "" ""

if [ "$WANT_TUNNEL" -eq 0 ]; then
  echo "  local  : ${LOCAL_URL}"
  echo
  echo "Run it on Cloudflare with:  cloudflared tunnel --url ${LOCAL_URL}"
  if [ -n "$COMPOSE_FILE" ]; then
    printf 'Stop it with:               (cd "%s" && docker compose -p "%s" down -v)\n' "$LAB_DIR" "$NAME"
  else
    printf 'Stop it with:               docker rm -f -- "%s"\n' "$NAME"
  fi
  exit 0
fi

if ! command -v cloudflared >/dev/null 2>&1; then
  cleanup_containers
  die "cloudflared is not on PATH (see docs/RUNBOOK.md for install)"
fi

echo
echo "opening Cloudflare quick tunnel..."
TLOG="$(mktemp)"
CF_ARGS=(tunnel --url "$LOCAL_URL")
[ "$PROTOCOL" != "auto" ] && CF_ARGS+=(--protocol "$PROTOCOL")
cloudflared "${CF_ARGS[@]}" >"$TLOG" 2>&1 &
TPID=$!
cleanup_tunnel() {
  trap - INT TERM EXIT
  kill "$TPID" 2>/dev/null || true
  rm -f "$TLOG"
  write_state --update-only "" ""
}
trap cleanup_tunnel EXIT
trap 'cleanup_tunnel; exit 130' INT
trap 'cleanup_tunnel; exit 143' TERM

PUBLIC_URL=""
for _ in $(seq 1 30); do
  PUBLIC_URL="$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$TLOG" | head -n1 || true)"
  [ -n "$PUBLIC_URL" ] && break
  if ! kill -0 "$TPID" 2>/dev/null; then
    err_log="$(cat "$TLOG")"
    cleanup_containers
    die "cloudflared exited early:\n${err_log}"
  fi
  sleep 1
done
if [ -z "$PUBLIC_URL" ]; then
  err_log="$(cat "$TLOG")"
  cleanup_containers
  die "could not determine tunnel URL:\n${err_log}"
fi
write_state "$PUBLIC_URL" "$TPID"

echo
echo "================================================================"
echo "  $NAME is live"
echo "  local  : $LOCAL_URL"
echo "  public : $PUBLIC_URL"
echo "  (tunnel is foreground; press Ctrl-C to close it, app keeps running)"
echo "================================================================"
wait "$TPID"
