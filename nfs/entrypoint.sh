#!/bin/sh
set -eu
mkdir -p /etc/ganesha /var/run/ganesha /var/lib/nfs/ganesha /run/rpcbind
SRC_ALLOW="/srv/platform/.access/nfs-allow.conf"

pool_mounts() {
  awk '$2 ~ /^\/export\/pools\/[^\/]+$/ {print $2}' /proc/mounts | sort -u
}

state_hash() {
  { sha256sum "$SRC_ALLOW" 2>/dev/null || echo none; pool_mounts; } | sha256sum | awk '{print $1}'
}

write_conf() {
  if [ -f "$SRC_ALLOW" ] && [ -s "$SRC_ALLOW" ]; then
    client_block="$(cat "$SRC_ALLOW")"
  else
    client_block='CLIENT {
  Clients = *;
  Access_Type = RO;
}'
  fi
  pool_blocks=""
  eid=100
  for mp in $(pool_mounts); do
    pool_blocks="${pool_blocks}
EXPORT {
  Export_Id = ${eid};
  Path = ${mp};
  Pseudo = ${mp};
  FSAL { Name = VFS; }
  Transports = TCP;
  Protocols = 3, 4;
${client_block}
}"
    eid=$((eid + 1))
  done
  cat > /etc/ganesha/ganesha.conf <<EOF
NFS_CORE_PARAM {
  NFS_Port = 2049;
  MNT_Port = 20048;
  NLM_Port = 32768;
  NFS_Protocols = 3, 4;
  Bind_addr = 0.0.0.0;
  Enable_UDP = false;
  allow_set_io_flusher_fail = true;
}
EXPORT_DEFAULTS {
  Access_Type = None;
  Squash = All_Squash;
  SecType = sys, none;
  PrivilegedPort = false;
}
EXPORT {
  Export_Id = 1;
  Path = /export/linux;
  Pseudo = /export/linux;
  FSAL { Name = VFS; }
  Transports = TCP;
  Protocols = 3, 4;
${client_block}
}
EXPORT {
  Export_Id = 2;
  Path = /export/pools;
  Pseudo = /export/pools;
  FSAL { Name = VFS; }
  Transports = TCP;
  Protocols = 3, 4;
${client_block}
}${pool_blocks}
EOF
}

write_conf
last_hash="$(state_hash)"
rpcbind -w
ganesha.nfsd -F -L /dev/stdout -f /etc/ganesha/ganesha.conf &
nfs_pid=$!
trap 'kill "$nfs_pid" 2>/dev/null || true; wait "$nfs_pid" 2>/dev/null || true; exit 0' INT TERM
while kill -0 "$nfs_pid" 2>/dev/null; do
  cur_hash="$(state_hash)"
  if [ "$cur_hash" != "$last_hash" ]; then
    write_conf
    kill -HUP "$nfs_pid" 2>/dev/null || true
    last_hash="$cur_hash"
  fi
  sleep 2 & wait $!
done
wait "$nfs_pid"
