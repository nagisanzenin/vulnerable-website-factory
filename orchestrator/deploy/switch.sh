#!/bin/sh
# Make an installed release current and start it. The same command upgrades and rolls back.
set -eu
home="${ORCH_HOME:-$HOME/factory-orchestrator}"
target="$home/releases/${1:?usage: switch.sh VERSION}"
[ -d "$target" ] || { ls "$home/releases" >&2; exit 1; }
ln -sfn "$target" "$home/current"
"$home/current/deploy/ctl.sh" up
