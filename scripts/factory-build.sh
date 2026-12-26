#!/usr/bin/env bash
# One command: build and deploy the next vulnerable lab, hands-off.
#
# This is the "one button" of the factory. With no arguments it:
#   1. picks the least-covered coverage cell (class x industry x difficulty) deterministically,
#   2. generates a runnable chassis lab (everything but the vulnerability) and a short prompt,
#      unless the pick is an expert chain (those still use the enterprise base),
#   3. runs your configured headless coding agent to finish the lab from that prompt,
#   4. verifies it with check_lab.py + verify_lab.py (or compose/artifact checks),
#   5. appends the registry row, and
#   6. stands it up on a Cloudflare quick tunnel and prints the public URL.
#
# There is no typing about WHAT to build: the matrix decides. The only thing you configure once
# is WHICH coding agent does the build (via scripts/factory_setup.py or FACTORY_AGENT_CMD).
#
# Required: FACTORY_AGENT_CMD (or saved .factory/agent.env via scripts/factory_setup.py) -- a
#   command template your headless coding agent runs to build a lab from a prompt file.
#   {prompt_file}, {workdir}, {slug} and {lab_dir} are substituted safely. Examples:
#     export FACTORY_AGENT_CMD='cursor-agent -p "$(cat {prompt_file})" --force'
#     export FACTORY_AGENT_CMD='claude --dangerously-skip-permissions -p "$(cat {prompt_file})"'
#   (The agent must leave the finished lab in {workdir}/{slug} or {workdir}.)
#
# Options (all optional):
#   --industry X              Bias the pick to an industry (banking, education, healthcare, ...)
#   --class Vxx               Bias the pick to a vuln class (V01..V10)
#   --difficulty D            Bias the pick to a difficulty (easy|medium|hard|expert)
#   --workdir DIR             Where the lab is built (default: ./runs)
#   --protocol P              cloudflared transport (quic|http2|auto; default: auto). Use http2 where UDP is blocked.
#   --allow-public-local-only Allow opening a public tunnel even for local_only classes (SSRF/CMDi/Upload)
#   --no-deploy               Build + verify + register, but do not open a tunnel
#   --no-register             Do not append the registry row
#   --no-chassis              Build single-container labs from scratch instead of on the chassis
#   --dry-run                 Plan only: pick the cell and write the prompt, then stop (no agent, no build)
#   -h, --help                Show this help
#
# Examples:
#   export FACTORY_AGENT_CMD='cursor-agent -p "$(cat {prompt_file})" --force'
#   scripts/factory-build.sh                       # build + deploy the next lab, hands-off
#   scripts/factory-build.sh --industry banking    # same, but bias to banking
#   scripts/factory-build.sh --dry-run             # just show what it would build
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
PY="${PYTHON:-python3}"
die() { printf 'error: %b\n' "$*" >&2; exit 1; }
usage() { sed -n '2,40p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

WORKDIR="$HERE/../runs"
PROTOCOL="auto"
DRY_RUN=0
DO_DEPLOY=1
DO_REGISTER=1
ALLOW_PUBLIC_LOCAL_ONLY=0
NO_CHASSIS=0
PASS=()  # selection filters forwarded to the orchestrator

while [ $# -gt 0 ]; do
  case "$1" in
    --industry) [ $# -ge 2 ] || die "--industry requires a value"; PASS+=(--industry "$2"); shift 2 ;;
    --class) [ $# -ge 2 ] || die "--class requires a value"; PASS+=(--class "$2"); shift 2 ;;
    --difficulty) [ $# -ge 2 ] || die "--difficulty requires a value"; PASS+=(--difficulty "$2"); shift 2 ;;
    --workdir) [ $# -ge 2 ] || die "--workdir requires a value"; WORKDIR="$2"; shift 2 ;;
    --protocol) [ $# -ge 2 ] || die "--protocol requires a value"; PROTOCOL="$2"; shift 2 ;;
    --allow-public-local-only) ALLOW_PUBLIC_LOCAL_ONLY=1; shift ;;
    --no-deploy) DO_DEPLOY=0; shift ;;
    --no-register) DO_REGISTER=0; shift ;;
    --no-chassis) NO_CHASSIS=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage 0 ;;
    *) die "unknown option: $1 (try --help)" ;;
  esac
done

ARGS=(--workdir "$WORKDIR" "${PASS[@]+"${PASS[@]}"}")
[ "$NO_CHASSIS" -eq 1 ] && ARGS+=(--no-chassis)

# Plan-only: no agent needed. Shows the chosen cell and writes the prompt.
if [ "$DRY_RUN" -eq 1 ]; then
  exec "$PY" "$HERE/build_challenge.py" --dry-run "${ARGS[@]}"
fi

if [ -n "${FACTORY_AGENT_CMD:-}" ]; then
  ARGS+=(--agent-cmd "$FACTORY_AGENT_CMD")
elif ! "$PY" "$HERE/factory_setup.py" --print >/dev/null 2>&1; then
  die "FACTORY_AGENT_CMD is not set and no .factory/agent.env is configured.
Run scripts/factory_setup.py, or point FACTORY_AGENT_CMD at your headless coding agent, e.g.:
  export FACTORY_AGENT_CMD='cursor-agent -p \"\$(cat {prompt_file})\" --force'
Or run with --dry-run to see what would be built without an agent."
fi

ARGS+=(--protocol "$PROTOCOL")
[ "$DO_REGISTER" -eq 1 ] && ARGS+=(--register)
[ "$DO_DEPLOY" -eq 1 ] && ARGS+=(--deploy)
[ "$ALLOW_PUBLIC_LOCAL_ONLY" -eq 1 ] && ARGS+=(--allow-public-local-only)

exec "$PY" "$HERE/build_challenge.py" "${ARGS[@]}"
