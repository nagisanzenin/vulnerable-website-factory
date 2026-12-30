#!/bin/sh
set -eu
if [ -n "${LAB_FLAG:-}" ]; then
  if tmp="$(mktemp /tmp/.f.XXXXXX 2>/dev/null)"; then
    chmod 600 "$tmp"
    printf '%s' "$LAB_FLAG" > "$tmp"
    exec 3<"$tmp"
    rm -f "$tmp"
    unset LAB_FLAG
    export LAB_FLAG_FD=3
  fi
fi
# Seeded staff secrets (standard tier) leave the environment the same way, on descriptor 4.
if [ -n "${LAB_STAFF_PASSWORD:-}${LAB_STAFF_TOTP_SECRET:-}" ]; then
  if tmp="$(mktemp /tmp/.s.XXXXXX 2>/dev/null)"; then
    chmod 600 "$tmp"
    printf '%s\n%s\n' "${LAB_STAFF_PASSWORD:-}" "${LAB_STAFF_TOTP_SECRET:-}" > "$tmp"
    exec 4<"$tmp"
    rm -f "$tmp"
    unset LAB_STAFF_PASSWORD LAB_STAFF_TOTP_SECRET
    export LAB_STAFF_FD=4
  fi
fi
exec "$@"
