#!/bin/sh
# Encrypted backup of state, artifacts and evidence to the public certificate in config/backup-cert.pem.
# The private key is never on this host. The plaintext copy is staged on the data volume, beside the live
# data it copies (which is not encrypted either), and removed when the script ends.
set -eu
(set -o pipefail) 2>/dev/null && set -o pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
. deploy/env.sh
[ -f deploy/.env ] && { set -a; . deploy/.env; set +a; }
cert="$ORCH_HOME/config/backup-cert.pem"
[ -f "$cert" ] || { echo "no $cert; refusing to write an unencrypted backup" >&2; exit 1; }
out="$ORCH_HOME/backups"
free=$(df -Pm "$out" | awk 'NR==2{print $4}')
used=$(cd "$ORCH_HOME/data" && du -smc state.db* artifacts evidence 2>/dev/null | awk 'END{print $1}')
need=${ORCH_BACKUP_MIN_FREE_MB:-1024}
[ "$need" -ge $((${used:-0} * 2 + 100)) ] || need=$((used * 2 + 100))   # the staged copy and the encrypted one
[ "$free" -ge "$need" ] || { echo "only ${free} MB free, ${need} needed; no backup written" >&2; exit 1; }
dc="docker compose -f deploy/compose.yaml -p ${COMPOSE_PROJECT:-factory-orchestrator}"
stamp=$(date -u +%Y%m%dT%H%M%SZ)
umask 077
stage="/data/staging/backup-$stamp"
trap '$dc exec -T worker rm -rf "$stage" >/dev/null 2>&1 || true; rm -f "$out/$stamp.part"' EXIT
$dc exec -T worker python -m orch backup "$stage/$stamp" >/dev/null
$dc exec -T worker tar -C "$stage" -cf - "$stamp" \
  | openssl cms -encrypt -binary -stream -aes-256-gcm -outform DER -out "$out/$stamp.part" "$cert"
[ -s "$out/$stamp.part" ]
mv "$out/$stamp.part" "$out/$stamp.tar.cms"
ls -1t "$out"/*.tar.cms | tail -n +$((${ORCH_BACKUP_KEEP:-7} + 1)) | xargs -r rm -f --
echo "$out/$stamp.tar.cms"
