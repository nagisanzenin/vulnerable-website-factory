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
exec "$@"
