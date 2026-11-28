#!/bin/sh
set -eu
SMB_USER="${PXE_SMB_USER:-pxe}"
SMB_PASS="${PXE_SMB_PASSWORD:?PXE_SMB_PASSWORD must be set in .env}"
if ! id "$SMB_USER" >/dev/null 2>&1; then
  adduser -D -H -s /sbin/nologin "$SMB_USER"
fi
printf '%s\n%s\n' "$SMB_PASS" "$SMB_PASS" | smbpasswd -s -a "$SMB_USER" >/dev/null
mkdir -p /srv/platform/winpe /srv/platform/wim-share
cat > /etc/samba/smb.conf <<EOF
[global]
  workgroup = WORKGROUP
  server string = PxeHub Read-Only Windows Install Share
  security = user
  map to guest = Bad User
  server min protocol = SMB2
  disable netbios = yes
  smb ports = 445
  deadtime = 5
  keepalive = 30
  allow insecure wide links = yes
  log file = /dev/stdout
  max log size = 0

[winpe]
  path = /srv/platform/winpe
  browseable = yes
  read only = yes
  guest ok = yes
  valid users = ${SMB_USER} nobody
  follow symlinks = yes
  wide links = yes
  acl allow execute always = yes

[wim]
  path = /srv/platform/wim-share
  browseable = yes
  read only = yes
  guest ok = yes
  valid users = ${SMB_USER} nobody
  follow symlinks = yes
  wide links = yes
  acl allow execute always = yes

[pools]
  path = /srv/platform/pools
  browseable = yes
  read only = yes
  guest ok = yes
  valid users = ${SMB_USER} nobody
  follow symlinks = yes
  wide links = yes
  acl allow execute always = yes
EOF
exec smbd --foreground --no-process-group --configfile=/etc/samba/smb.conf
