#!/bin/sh
set -eu
if [ -z "${PXE_INTERFACE:-}" ] || [ -z "${PXE_SUBNET:-}" ]; then
  if [ "${PXE_VALIDATE_ONLY:-0}" = "1" ]; then
    echo 'PXE_INTERFACE 和 PXE_SUBNET 都必须配置。' >&2
    exit 1
  fi
  echo 'PXE 网络参数未配置；容器待机，不监听 DHCP/TFTP。'
  while :; do
    echo "stopped $(date +%s)" > /control/pxe-status
    sleep 2
  done
fi
if ! ip link show "$PXE_INTERFACE" >/dev/null 2>&1; then
  echo "找不到网卡：$PXE_INTERFACE" >&2
  exit 1
fi
case "${PXE_PUBLIC_URL:-}" in http://*|https://*) ;; *) echo 'PXE_PUBLIC_URL 无效' >&2; exit 1;; esac
mkdir -p /run/pxe /run/pxe/grub
GRUB_BASE_URL="${PXE_FILES_URL:-${PXE_PUBLIC_URL}}"
GRUB_HOSTPORT="${GRUB_BASE_URL#http://}"
GRUB_HOSTPORT="${GRUB_HOSTPORT#https://}"
GRUB_HOSTPORT="${GRUB_HOSTPORT%%/*}"
cat > /run/pxe/bootstrap.ipxe <<EOF
#!ipxe
chain ${PXE_PUBLIC_URL}/boot/start.ipxe?mac=\${net0/mac} || shell
EOF
cat > /run/pxe/grub/grub.cfg <<EOF
set timeout=10
set default=0
configfile (http,${GRUB_HOSTPORT})/boot/grub/\${net_default_mac}/menu.cfg
menuentry "Boot local hard disk" {
  exit
}
EOF
cat > /run/pxe/dnsmasq.conf <<EOF
port=0
interface=${PXE_INTERFACE}
bind-dynamic
log-dhcp
dhcp-range=${PXE_SUBNET},proxy
dhcp-no-override
enable-tftp
tftp-root=/run/pxe
dhcp-match=set:efi64,option:client-arch,7
dhcp-match=set:efi64,option:client-arch,9
dhcp-userclass=set:ipxe,iPXE
dhcp-match=set:ipxe,175
pxe-service=tag:!ipxe,tag:efi64,BC_EFI,PPP UEFI,shimx64.efi
pxe-service=tag:!ipxe,tag:!efi64,X86PC,PPP BIOS,undionly.kpxe
pxe-service=tag:ipxe,tag:efi64,BC_EFI,PPP menu,bootstrap.ipxe
pxe-service=tag:ipxe,tag:!efi64,X86PC,PPP menu,bootstrap.ipxe
dhcp-boot=tag:!ipxe,tag:efi64,shimx64.efi
dhcp-boot=tag:ipxe,bootstrap.ipxe
EOF
cp /srv/tftp/undionly.kpxe /run/pxe/undionly.kpxe
cp /srv/tftp/ipxe.efi /run/pxe/ipxe.efi
cp /srv/tftp/shimx64.efi /run/pxe/shimx64.efi
cp /srv/tftp/mmx64.efi /run/pxe/mmx64.efi
cp /srv/tftp/grubx64.efi /run/pxe/grubx64.efi
mkdir -p /control/tftp-win/Boot /control/tftp-win/EFI/Microsoft/Boot /control/tftp-win/sources
ln -sfn /control/tftp-win/Boot /run/pxe/Boot
ln -sfn /control/tftp-win/Boot /run/pxe/boot
ln -sfn /control/tftp-win/EFI /run/pxe/EFI
ln -sfn /control/tftp-win/sources /run/pxe/sources
dnsmasq --test --conf-file=/run/pxe/dnsmasq.conf
if [ "${PXE_VALIDATE_ONLY:-0}" = "1" ]; then
  echo 'ProxyDHCP 配置校验通过；未启动服务。'
  exit 0
fi
service_pid=""
stop_service() {
  if [ -n "$service_pid" ]; then
    kill "$service_pid" 2>/dev/null || true
    wait "$service_pid" 2>/dev/null || true
    service_pid=""
  fi
}
trap 'stop_service; echo "stopped $(date +%s)" > /control/pxe-status; exit 0' INT TERM
while :; do
  desired="disabled"
  if [ -f /control/pxe-control ]; then
    desired="$(cat /control/pxe-control)"
  fi
  if [ "$desired" = "enabled" ]; then
    if [ -z "$service_pid" ] || ! kill -0 "$service_pid" 2>/dev/null; then
      dnsmasq --keep-in-foreground --conf-file=/run/pxe/dnsmasq.conf &
      service_pid=$!
      echo 'ProxyDHCP 已启动。'
    fi
    echo "running $(date +%s)" > /control/pxe-status
  else
    stop_service
    echo "stopped $(date +%s)" > /control/pxe-status
  fi
  sleep 2 & wait $!
done
