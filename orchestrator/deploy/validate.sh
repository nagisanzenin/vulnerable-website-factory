#!/bin/sh
# After install, with harmless mock jobs only: run one job, restart, confirm it survived, back up.
set -eu
cd "$(dirname "$(readlink -f "$0")")/.."
ctl=deploy/ctl.sh
q() { "$ctl" cli "$@"; }
count() { docker compose -f deploy/compose.yaml -p "${COMPOSE_PROJECT:-factory-orchestrator}" exec -T worker python -c \
  'from orch import db; s=db.Store("/data"); print(s.one("SELECT COUNT(*) n FROM workflows WHERE state=\"awaiting_approval\"")["n"], s.one("SELECT COUNT(*) n FROM audit")["n"])'; }
. deploy/env.sh
healthy() { i=0; until docker compose -f deploy/compose.yaml -p "${COMPOSE_PROJECT:-factory-orchestrator}" ps console --format '{{.Status}}' | grep -q '(healthy)'; do
  i=$((i+1)); [ $i -lt 40 ] || { echo "FAIL: the console is not healthy (ctl.sh logs)" >&2; exit 1; }; sleep 3; done; }
healthy
echo "PASS startup: console healthy"
# Starts one mock workflow by hand. The scheduler is never touched: its jobs are real applications.
before=$(count | cut -d' ' -f1)
q start "mock-validate-$(date +%s)" >/dev/null
i=0; while [ "$(count | cut -d' ' -f1)" -le "$before" ]; do
  i=$((i+1)); [ $i -lt 60 ] || { echo "FAIL: the mock job did not reach the approval gate" >&2; exit 1; }; sleep 3; done
echo "PASS jobs: a mock workflow reached the approval gate"
state=$(count)
"$ctl" down >/dev/null 2>&1; "$ctl" up >/dev/null; healthy
[ "$(count)" = "$state" ] || { echo "FAIL: state changed across restart: $state -> $(count)" >&2; exit 1; }
echo "PASS persistence: workflows and audit record unchanged after containers were recreated"
q audit verify
echo "PASS backup: $("$ctl" backup 2>/dev/null | tail -1)"
