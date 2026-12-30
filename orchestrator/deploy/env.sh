# Sourced from a release folder by the other scripts. The install root is two levels up.
export ORCH_VERSION="$(cat VERSION)"
export ORCH_HOME="${ORCH_HOME:-$(dirname "$(dirname "$(pwd -P)")")}"
export ORCH_UID="$(id -u)" ORCH_GID="$(id -g)"
