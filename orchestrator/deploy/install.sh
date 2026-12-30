#!/bin/sh
# Run from an unpacked bundle. Writes under $ORCH_HOME and builds one image. Starts nothing.
set -eu
umask 077
source_dir="$(cd "$(dirname "$0")/.." && pwd -P)"
export ORCH_HOME="${ORCH_HOME:-$HOME/factory-orchestrator}"
version="$(cat "$source_dir/VERSION")"
for tool in docker openssl tar sha256sum; do command -v $tool >/dev/null || { echo "missing: $tool" >&2; exit 1; }; done
(cd "$source_dir" && sha256sum -c SHA256SUMS >/dev/null)
mkdir -p "$ORCH_HOME/releases" "$ORCH_HOME/config/tls" "$ORCH_HOME/data" "$ORCH_HOME/backups"
free=$(df -Pm "$ORCH_HOME" | awk 'NR==2{print $4}')
[ "$free" -ge 1500 ] || { echo "only ${free} MB free; 1500 needed" >&2; exit 1; }
release="$ORCH_HOME/releases/$version"
[ -e "$release" ] && { echo "$release already exists" >&2; exit 1; }
cp -a "$source_dir" "$release"
chmod -R u=rwX,go=rX "$release"   # copied into the image and read there
[ -f "$ORCH_HOME/config/.env" ] || cp "$release/deploy/.env.example" "$ORCH_HOME/config/.env"
chmod 600 "$ORCH_HOME/config/.env"
if [ ! -f "$ORCH_HOME/config/tls/key.pem" ]; then
  openssl req -x509 -newkey rsa:3072 -nodes -days 365 -subj /CN=localhost \
    -addext "subjectAltName=DNS:localhost,IP:127.0.0.1" \
    -keyout "$ORCH_HOME/config/tls/key.pem" -out "$ORCH_HOME/config/tls/cert.pem" 2>/dev/null
  chmod 600 "$ORCH_HOME/config/tls/key.pem"
fi
ln -s "$ORCH_HOME/config/.env" "$release/deploy/.env"
"$release/deploy/ctl.sh" build
echo "installed $version in $release (not started)"
