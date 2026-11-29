#!/bin/sh
set -eu
SRC="/srv/data/platform/.access/nginx-allow.conf"
DST="/etc/nginx/conf.d/allow.inc"
sync_allow() {
  if [ -f "$SRC" ]; then
    cp "$SRC" "$DST"
  else
    printf '# default open\n' > "$DST"
  fi
}
sync_allow
last_hash="$(sha256sum "$DST" | awk '{print $1}')"
nginx -t
nginx -g 'daemon off;' &
nginx_pid=$!
trap 'kill "$nginx_pid" 2>/dev/null || true; wait "$nginx_pid" 2>/dev/null || true; exit 0' INT TERM
while kill -0 "$nginx_pid" 2>/dev/null; do
  if [ -f "$SRC" ]; then
    cur_hash="$(sha256sum "$SRC" | awk '{print $1}')"
    if [ "$cur_hash" != "$last_hash" ]; then
      cp "$SRC" "$DST"
      if nginx -t >/dev/null 2>&1; then
        nginx -s reload >/dev/null 2>&1 || true
        last_hash="$cur_hash"
      fi
    fi
  fi
  sleep 2 & wait $!
done
wait "$nginx_pid"
