#!/bin/sh
# Operate the installed release. Only ever touches the "factory-orchestrator" Compose project.
set -eu
cd "$(dirname "$(readlink -f "$0")")/.."
. deploy/env.sh
dc() { docker compose -f deploy/compose.yaml -p "${COMPOSE_PROJECT:-factory-orchestrator}" "$@"; }
command="${1:-status}"; [ $# -gt 0 ] && shift
case "$command" in
  build)   dc build worker ;;
  up)      dc up -d --no-build ;;
  stop)    dc stop ;;                       # keeps containers and data
  down)    dc down ;;                       # removes containers and network, keeps the data volume
  status)  dc ps -a; docker stats --no-stream --format '{{.Name}} {{.MemUsage}}' $(dc ps -q) 2>/dev/null || true ;;
  disk)    df -h "$ORCH_HOME"; du -sh "$ORCH_HOME"/data "$ORCH_HOME"/backups "$ORCH_HOME"/releases
           docker image ls factory-orchestrator --format '{{.Repository}}:{{.Tag}} {{.Size}}' ;;
  logs)    dc logs --tail "${1:-50}" ;;
  cli)     dc exec worker python -m orch "$@" ;;
  setup)   dc run --rm --no-deps worker "$@" ;;   # before first start, e.g. setup user add NAME --role admin
  backup)  deploy/backup.sh ;;
  restore) deploy/restore.sh "$@" ;;
  validate) deploy/validate.sh ;;
  *) echo "usage: ctl.sh build|up|stop|down|status|disk|logs|cli|setup|backup|restore --check|--apply|validate" >&2; exit 2 ;;
esac
