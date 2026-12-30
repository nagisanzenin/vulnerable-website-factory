#!/bin/sh
# Reads a DECRYPTED backup tar on stdin, so the private key never has to be on this host.
#   --check  restores into a staging folder on the data volume and verifies it; live data is untouched
#   --apply  replaces live data; the previous data is kept in the volume under pre-restore-*
# The staged plaintext is removed when the script ends. It sits beside the live data, which is not encrypted either.
set -eu
cd "$(dirname "$(readlink -f "$0")")/.."
. deploy/env.sh
dc="docker compose -f deploy/compose.yaml -p ${COMPOSE_PROJECT:-factory-orchestrator}"
mode="${1:-}"
[ "$mode" = --check ] || [ "$mode" = --apply ] || { echo "usage: restore.sh --check|--apply < backup.tar" >&2; exit 2; }
if [ "$mode" = --apply ]; then
  # A failed restore must not leave the service stopped, unless live data is only partly replaced.
  trap 'if [ -e "$ORCH_HOME/data/restore-in-progress" ]; then
          echo "live data is incomplete: services left stopped; see $ORCH_HOME/data/pre-restore-*" >&2
        else
          $dc up -d --no-build
        fi' EXIT
  $dc stop worker console
fi
$dc run --rm --no-deps -T --entrypoint sh worker -c '
  set -eu
  mkdir -p /data/staging
  work=$(mktemp -d /data/staging/restore-XXXXXX)
  trap "rm -rf \"$work\"" EXIT
  mkdir "$work/in"; tar -C "$work/in" -xf -
  python -m orch --data /tmp/none restore "$work"/in/* "$work/out" >/dev/null   # refuses a damaged backup
  python -m orch --data "$work/out" audit verify
  python -c "import sys; from orch import db; s=db.Store(sys.argv[1]); print({t: s.one(f\"SELECT COUNT(*) n FROM {t}\")[\"n\"] for t in (\"users\",\"apps\",\"workflows\",\"jobs\",\"audit\")})" "$work/out"
  if [ "$1" = --apply ]; then
    python -m orch --data /data swap "$work/out"
  else
    echo "restore check passed; live data untouched"
  fi
' sh "$mode"
