#!/bin/sh
set -eu
SMB_USER="${PXE_SMB_USER:-pxe}"
SMB_PASS="${PXE_SMB_PASSWORD:?PXE_SMB_PASSWORD must be set in .env}"
if ! id "$SMB_USER" >/dev/null 2>&1; then
  adduser -D -H -s /sbin/nologin "$SMB_USER"
fi
printf '%s\n%s\n' "$SMB_PASS" "$SMB_PASS" | smbpasswd -s -a "$SMB_USER" >/dev/null
mkdir -p /srv/platform/winpe /srv/platform/wim-share /etc/samba
SRC_ALLOW="/srv/platform/.access/smb-allow.conf"
DST_ALLOW="/etc/samba/allow.inc"
sync_allow() {
  if [ -f "$SRC_ALLOW" ]; then
    cp "$SRC_ALLOW" "$DST_ALLOW"
  else
    printf '# default open\n' > "$DST_ALLOW"
  fi
}
sync_allow
cat > /etc/samba/smb.conf <<EOF
[global]
  workgroup = WORKGROUP
  server string = PxeHub Read-Only Windows Install Share
  security = user
  server min protocol = SMB2
  disable netbios = yes
  smb ports = 445
  deadtime = 5
  keepalive = 30
  allow insecure wide links = yes
  log file = /dev/stdout
  max log size = 0
  include = /etc/samba/allow.inc

[winpe]
  path = /srv/platform/winpe
  browseable = yes
  read only = yes
  guest ok = no
  valid users = ${SMB_USER}
  acl allow execute always = yes

[wim]
  path = /srv/platform/wim-share
  browseable = yes
  read only = yes
  guest ok = no
  valid users = ${SMB_USER}
  follow symlinks = yes
  wide links = yes
  acl allow execute always = yes

[pools]
  path = /srv/platform/pools
  browseable = yes
  read only = yes
  guest ok = no
  valid users = ${SMB_USER}
  acl allow execute always = yes
EOF
last_hash="$(sha256sum "$DST_ALLOW" | awk '{print $1}')"
smbd --foreground --no-process-group --configfile=/etc/samba/smb.conf &
smbd_pid=$!
trap 'kill "$smbd_pid" 2>/dev/null || true; wait "$smbd_pid" 2>/dev/null || true; exit 0' INT TERM
while kill -0 "$smbd_pid" 2>/dev/null; do
  if [ -f "$SRC_ALLOW" ]; then
    cur_hash="$(sha256sum "$SRC_ALLOW" | awk '{print $1}')"
    if [ "$cur_hash" != "$last_hash" ]; then
      cp "$SRC_ALLOW" "$DST_ALLOW"
      smbcontrol all reload-config >/dev/null 2>&1 || kill -HUP "$smbd_pid" 2>/dev/null || true
      last_hash="$cur_hash"
    fi
  fi
  sleep 2 & wait $!
done
wait "$smbd_pid"
