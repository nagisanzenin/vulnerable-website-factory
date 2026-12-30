#!/usr/bin/env bash
# One approved research cycle on the execution VM: one build, one verification, one experiment.
# Usage: one_cycle.sh <runner config>
# "lab_execution" is true only while this script runs; the original file is put back however it ends.
# Each job runs through `runner-agent --once`, so no runner is left polling with execution enabled.
set -euo pipefail

CFG=$(readlink -f "${1:?usage: one_cycle.sh <runner config>}")
ORCH_DIR=${ORCH_DIR:-$HOME/factory-runner/orchestrator}
ORCH_CMD=${ORCH_CMD:-python3 -m orch}
VERIFIER_COMMIT=${VERIFIER_COMMIT:-4ff040fc7caf4f634c33485e8dec4a01e15f3ddc}
EVALUATION_COMMIT=${EVALUATION_COMMIT:-8377dec00964dda6eaeff4d488df261c9dc358d1}
OUT=${OUT:-$HOME/cycle-evidence/$(date -u +%Y%m%dT%H%M%SZ)}
export PYTHONDONTWRITEBYTECODE=1

die() { echo "STOP: $*"; exit 1; }
field() { python3 -I -c 'import json,sys
v = json.load(open(sys.argv[1]))
for k in sys.argv[2].split("."): v = v[k]
print(v)' "$CFG" "$1"; }

# ---- refuse to start ----
[ -w "$CFG" ] || die "cannot write $CFG"
[ "$(field lab_execution)" = False ] || die "lab_execution is not false; find out why before continuing"
for name in verifier evaluation; do
  want=$VERIFIER_COMMIT; [ $name = verifier ] || want=$EVALUATION_COMMIT
  path=$(field $name.path)
  [ "$(field $name.commit)" = "$want" ] || die "the configuration does not pin $name $want"
  [ "$(git -C "$path" rev-parse HEAD)" = "$want" ] || die "$name checkout is not at $want"
  [ -z "$(git -C "$path" status --porcelain)" ] || die "$name checkout is not clean"
done
[ -z "$(docker ps -a --format '{{.Names}}')" ] || die "containers exist on this host"
! pgrep -f 'orch runner-agent' >/dev/null || die "a runner is running; stop it first"

mkdir -p "$OUT"
chmod 700 "$OUT"
record() {  # record <file>: what this host holds
  {
    echo "== $(date -u +%FT%TZ)"
    echo "orchestrator $(git -C "$ORCH_DIR" rev-parse HEAD)"
    echo "verifier $(git -C "$(field verifier.path)" rev-parse HEAD)"
    echo "evaluation $(git -C "$(field evaluation.path)" rev-parse HEAD)"
    echo "lab_execution $(field lab_execution)"
    echo "docker $(docker version --format '{{.Server.Version}}' || true)"
    echo "== containers"; docker ps -a --format '{{.Names}} {{.Image}} {{.Status}}' || true
    echo "== networks"; docker network ls --format '{{.Name}} {{.Driver}}' || true
    echo "== images"; docker images --no-trunc --format '{{.Repository}}:{{.Tag}} {{.ID}}' || true
  } > "$OUT/$1"
}
record before.txt
cp -p "$CFG" "$OUT/runner-config.json"   # holds the token's path, never the token

events=""
finish() {
  local status=$?
  cp "$OUT/runner-config.json" "$CFG"    # restore first: nothing below may delay it
  echo "lab_execution restored to $(field lab_execution)"
  [ -z "$events" ] || kill "$events" 2>/dev/null || true
  record after.txt
  (cd "$OUT" && find . -type f ! -name SHA256SUMS -exec sha256sum {} + > SHA256SUMS)
  echo "exit $status; runner record in $OUT"
  exit "$status"
}
trap finish EXIT
trap 'exit 130' INT TERM HUP

docker events --filter type=container --filter type=network --filter type=image --format '{{json .}}' \
  > "$OUT/docker-events.jsonl" 2>/dev/null &
events=$!

python3 -I - "$CFG" <<'PY'
import json, sys
from pathlib import Path
path = Path(sys.argv[1])
config = json.loads(path.read_text(encoding="utf-8"))
config["lab_execution"] = True
path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
PY

orch() { (cd "$ORCH_DIR" && $ORCH_CMD "$@"); }
ask() {
  local answer=""
  echo; echo ">>> $1"
  read -r -p "Type yes to continue, anything else to stop: " answer || true
  [ "$answer" = yes ] || die "stopped by the operator"
}
once() {  # once <true|false> <label>: at most one job; say whether one was expected
  local out
  out=$(orch runner-agent "$CFG" --once) || die "$2: the runner failed: $out"
  echo "$2: $out" | tee -a "$OUT/runner.log"
  case "$out" in
    *"\"ran\": $1"*) ;;
    *) die "$2: expected ran=$1; check the control plane for an unrelated or missing job" ;;
  esac
}

orch runner-check "$CFG" | tee "$OUT/runner-check.log" || die "the host is not ready"
ask "VPS step A: start the build. Continue once it is queued."
once true build
ask "VPS step B: has the build succeeded and is a verify job pending?"
once true verify
ask "VPS step C: has verification passed and have you proposed the experiment (not yet approved)?"
once false refresh
ask "VPS step D: approve the experiment now. Continue once approved."
once true experiment
echo "CYCLE COMPLETE on this host. Check the result on the VPS (step E)."
