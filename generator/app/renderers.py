"""Small, separate renderers for the supported installers."""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import secrets
from pathlib import Path
from xml.etree import ElementTree as ET

import yaml
from jsonschema import Draft7Validator

from . import windows_catalog


LINUX_SYSTEMS = ("ubuntu", "centos", "debian", "kali", "arch")
WINDOWS_SYSTEMS = ("windows10", "windows11", "windows_server")

MIRRORS = {
    "official": "http://archive.ubuntu.com/ubuntu/",
    "tsinghua": "https://mirrors.tuna.tsinghua.edu.cn/ubuntu/",
    "aliyun": "https://mirrors.aliyun.com/ubuntu/",
    "tencent": "https://mirrors.cloud.tencent.com/ubuntu/",
}
LINUX_MIRRORS = {
    "ubuntu": MIRRORS,
    "centos": {
        "official": "https://mirror.stream.centos.org/9-stream/",
        "tsinghua": "https://mirrors.tuna.tsinghua.edu.cn/centos-stream/9-stream/",
        "aliyun": "https://mirrors.aliyun.com/centos-stream/9-stream/",
        "tencent": "https://mirrors.cloud.tencent.com/centos-stream/9-stream/",
    },
    "debian": {
        "official": "https://deb.debian.org/debian/",
        "tsinghua": "https://mirrors.tuna.tsinghua.edu.cn/debian/",
        "aliyun": "https://mirrors.aliyun.com/debian/",
        "tencent": "https://mirrors.cloud.tencent.com/debian/",
    },
    "kali": {
        "official": "https://http.kali.org/kali/",
        "tsinghua": "https://mirrors.tuna.tsinghua.edu.cn/kali/",
        "aliyun": "https://mirrors.aliyun.com/kali/",
        "tencent": "https://mirrors.cloud.tencent.com/kali/",
    },
    "arch": {
        "official": "https://geo.mirror.pkgbuild.com/",
        "tsinghua": "https://mirrors.tuna.tsinghua.edu.cn/archlinux/",
        "aliyun": "https://mirrors.aliyun.com/archlinux/",
        "tencent": "https://mirrors.cloud.tencent.com/archlinux/",
    },
}
UBUNTU_RELEASES = {"22.04": "jammy", "24.04": "noble", "26.04": "resolute"}
COMMON_PACKAGES = ("docker.io", "net-tools", "curl", "vim", "git", "openssh-server", "qemu-guest-agent", "htop")
HOST_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9-]{0,62}$")
PACKAGE_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]*$")
USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
KEY_RE = re.compile(r"^[A-Z0-9]{5}(?:-[A-Z0-9]{5}){4}$")
DISK_RE = re.compile(r"^/dev/(?:sd[a-z]+|vd[a-z]+|xvd[a-z]+|nvme\d+n\d+)$")
SERIAL_RE = re.compile(r"^[A-Za-z0-9_.:-]{3,128}$")
IFACE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")
SSH_KEY_RE = re.compile(r"^(?:ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(?:256|384|521)) [A-Za-z0-9+/=]+(?: .*)?$")
WINDOWS_DRIVER_RE = re.compile(r"^X:\\[A-Za-z0-9_.\\-]{1,180}$", re.IGNORECASE)
DOMAIN_RE = re.compile(r"^(?=.{3,253}$)[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
REMOVABLE_APPS = {
    "Clipchamp.Clipchamp": "Clipchamp", "Microsoft.BingNews": "新闻",
    "Microsoft.GetHelp": "获取帮助", "Microsoft.MicrosoftSolitaireCollection": "纸牌游戏",
    "Microsoft.People": "联系人", "Microsoft.WindowsFeedbackHub": "反馈中心",
    "MSTeams": "Teams", "Microsoft.XboxGamingOverlay": "Xbox 游戏栏",
}
SIZE_FIELDS = {"efi_mb": (100, 1024), "msr_mb": (16, 128), "recovery_mb": (0, 4096),
               "system_mb": (100, 4096), "root_gb": (0, 2048), "home_gb": (0, 2048),
               "swap_gb": (0, 256), "windows_gb": (0, 2048)}
PLAN_RULES = {
    "computer_name_max": 15,
    "random_prefix_max": 9,
    "time_prefix_max": 3,
    "first_logon_max": 259,
    "recovery_mb_min": 500,
    "recovery_mb_max": 4096,
    "max_image_bytes": 20 * 1024**3,
}
AUTOINSTALL_SCHEMA = json.loads((Path(__file__).parent / "data" / "autoinstall-schema.json").read_text())
AUTOINSTALL_VALIDATOR = Draft7Validator(AUTOINSTALL_SCHEMA)


def size(p: dict, key: str, default: int) -> int:
    raw = p.get(key, default)
    if raw is None or str(raw).strip() == "":
        return int(default)
    return int(raw)


_RANDOM_HOST_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"
_RANDOM_HOST_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def pure_random_computer_name() -> str:
    """Generate a NetBIOS-safe (12 char, starts with letter) purely random Windows computer name."""
    first = secrets.choice(_RANDOM_HOST_LETTERS)
    rest = "".join(secrets.choice(_RANDOM_HOST_ALPHABET) for _ in range(11))
    return first + rest


def random_computer_name(prefix: str = "") -> str:
    """Generate a NetBIOS-safe (<=15 char) prefix + random Windows computer name."""
    clean = (prefix or "WIN-").strip().upper()
    suffix = "".join(secrets.choice(_RANDOM_HOST_ALPHABET) for _ in range(6))
    return (clean[:9] + suffix)[:15]


def time_computer_name(prefix: str = "") -> str:
    """Generate a NetBIOS-safe (<=15 char) UTC-to-second + 2-char random Windows computer name."""
    from datetime import datetime, timezone
    clean = (prefix or "PC-").strip().upper()[:3]
    ts = datetime.now(timezone.utc).strftime("%m%d%H%M%S")
    rand2 = "".join(secrets.choice(_RANDOM_HOST_ALPHABET) for _ in range(2))
    return (clean + ts + rand2)[:15]


def validate(plan: dict) -> list[str]:
    errors = []
    system = plan.get("system")
    if system not in (*LINUX_SYSTEMS, *WINDOWS_SYSTEMS):
        errors.append("仅支持 Windows 10/11/Server 与 Ubuntu/CentOS 9/Debian/Kali/Arch。")
    if not HOST_RE.fullmatch(plan.get("hostname", "")):
        errors.append("主机名须为 1–63 位英文字母、数字或连字符。")
    if plan.get("firmware") not in ("uefi", "bios"):
        errors.append("请选择 UEFI 或 BIOS。")
    if plan.get("disk_mode") != "wipe":
        errors.append("仅支持自动清空指定磁盘模式。")
    if plan.get("disk_mode") == "wipe":
        disk = str(plan.get("disk", ""))
        if system in LINUX_SYSTEMS:
            match_type = plan.get("disk_match", "path")
            if system != "ubuntu" and match_type != "path":
                errors.append("非 Ubuntu Linux 清盘仅支持按设备路径（/dev/sdX、/dev/vdX 或 /dev/nvmeXnY）。")
            elif match_type == "path" and not DISK_RE.fullmatch(disk):
                errors.append("Linux 清盘须指定经过核对的 /dev/sdX、/dev/vdX 或 /dev/nvmeXnY。")
            elif match_type == "serial" and not SERIAL_RE.fullmatch(disk):
                errors.append("Ubuntu 按序列号选盘时，请填写目标磁盘的完整序列号。")
            elif match_type not in ("path", "serial"):
                errors.append("Linux 目标盘匹配方式无效。")
        if system in WINDOWS_SYSTEMS and (not disk.isdigit() or int(disk) > 99):
            errors.append("Windows 清盘须明确填写经核对的磁盘编号。")
        for field, (minimum, maximum) in SIZE_FIELDS.items():
            try:
                value = size(plan, field, minimum)
                if not minimum <= value <= maximum:
                    raise ValueError()
                if field == "recovery_mb" and 0 < value < 500:
                    errors.append("恢复分区容量须为 0（不创建）或 500–4096 MB。")
            except (ValueError, TypeError):
                errors.append(f"{field} 容量超出允许范围。")
        if plan.get("storage_layout", "direct") not in ("direct", "lvm", "custom"):
            errors.append("磁盘布局无效。")
    if system in LINUX_SYSTEMS:
        mirror = plan.get("mirror", "tsinghua")
        if mirror == "custom":
            url = plan.get("mirror_custom", "")
            if not url.startswith(("https://", "http://")) or any(char.isspace() for char in url) or "#" in url:
                errors.append("自定义镜像源须为有效的 HTTP(S) 地址。")
        elif mirror not in LINUX_MIRRORS.get(system, MIRRORS):
            errors.append("镜像源无效。")
        if system == "ubuntu":
            version = plan.get("ubuntu_version", "26.04")
            if version not in UBUNTU_RELEASES:
                errors.append("请选择受支持的 Ubuntu Server 版本。")
            iso_name = plan.get("iso_name", "")
            found_version = re.search(r"ubuntu[-_](\d{2}\.\d{2})(?:\.\d+)?[-_]", iso_name, re.IGNORECASE)
            if found_version and found_version.group(1) != version:
                errors.append("Ubuntu 版本与填写的 ISO 文件名不一致。")
            if plan.get("ubuntu_source", "default") not in ("default", "minimal"):
                errors.append("Ubuntu 安装源无效。")
        packages = plan.get("packages", [])
        if len(packages) > 100 or any(not PACKAGE_RE.fullmatch(p) for p in packages):
            errors.append("软件包名称不合法，或超过 100 个。")
        if not USER_RE.fullmatch(plan.get("username", "")):
            errors.append("Linux 用户名须符合账户命名规则。")
        if not plan.get("password_hash"):
            errors.append("Linux 方案需要账户密码哈希。")
        if plan.get("ubuntu_shutdown", "reboot") not in ("reboot", "poweroff"):
            errors.append("安装结束动作无效。")
        if plan.get("ubuntu_network_mode", "dhcp") not in ("dhcp", "static"):
            errors.append("Linux 网络模式无效。")
        if plan.get("ubuntu_network_mode") == "static":
            if not IFACE_RE.fullmatch(plan.get("ubuntu_network_interface", "")):
                errors.append("静态网络需要有效的网卡名，例如 ens18。")
            static_address = plan.get("ubuntu_static_address", "")
            if "/" not in static_address:
                errors.append("静态 IP 必须填写 CIDR 前缀长度，例如 10.10.10.55/24；请按实际子网填写，不能只填 IP。")
            try:
                address = ipaddress.ip_interface(static_address)
                gateway = ipaddress.ip_address(plan.get("ubuntu_gateway", ""))
                dns = [ipaddress.ip_address(x.strip()) for x in plan.get("ubuntu_dns", "").split(",") if x.strip()]
                if address.version != gateway.version or not dns:
                    raise ValueError()
                if plan.get("ubuntu_disable_ipv6", False) and address.version == 6:
                    errors.append("已开启关闭 IPv6 时不能配置 IPv6 静态地址。")
            except ValueError:
                errors.append("静态网络需要同版本的 CIDR 地址和网关，以及至少一个有效 DNS。")
        keys = [line.strip() for line in plan.get("ubuntu_ssh_keys", "").splitlines() if line.strip()]
        if len(keys) > 20 or any(not SSH_KEY_RE.fullmatch(key) for key in keys):
            errors.append("SSH 公钥格式无效，或超过 20 条。")
        if len(plan.get("ubuntu_first_boot", "")) > 4000:
            errors.append("首次启动命令不能超过 4000 字符。")
    elif system in WINDOWS_SYSTEMS:
        driver_path = plan.get("windows_driver_path", "")
        if driver_path and not WINDOWS_DRIVER_RE.fullmatch(driver_path):
            errors.append("驱动路径须为 WinPE 中的 X: 盘目录，例如 X:\\drivers。")
        if re.match(r"^X:\\drivers\\pack-[0-9]+\\amd64$", driver_path, re.IGNORECASE):
            errors.append("这是旧 PXE 服务的驱动路径；请按 WinPE 内实际驱动目录重新填写，或清空。")
        key_mode = plan.get("windows_product_key_preset") or ("custom" if plan.get("windows_product_key") else "none")
        if key_mode not in ("auto", "custom", "none"):
            errors.append("Windows 安装密钥来源无效。")
        elif key_mode == "auto" and not windows_catalog.edition_for(system, plan.get("windows_edition", "")):
            errors.append("请选择与目标 Windows 系统匹配的具体版本。")
        elif key_mode == "custom" and not plan.get("windows_product_key"):
            errors.append("手动密钥模式必须填写产品密钥。")
        if len(plan.get("hostname", "")) > 15:
            errors.append("Windows 计算机名最多 15 字符；请缩短名称或前缀。")
        if plan.get("computer_name_mode", "manual") not in ("manual", "pure_random", "time", "random"):
            errors.append("计算机命名方式无效。")
        if plan.get("computer_name_mode") == "time":
            prefix = plan.get("computer_name_prefix", "")
            if not prefix or len(prefix) > 3 or not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*", prefix):
                errors.append("前缀+安装时间+随机模式下前缀须以字母开头、最多 3 字符（与 12 位时间随机后缀合计不超过 15 字符）。")
        elif plan.get("computer_name_mode") == "random":
            prefix = plan.get("computer_name_prefix", "")
            if not prefix or len(prefix) > 9 or not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*", prefix):
                errors.append("前缀+随机模式下前缀须以字母开头、1–9 字符，只能包含字母、数字和连字符。")
        if plan.get("windows_network_mode", "dhcp") not in ("dhcp", "static"):
            errors.append("Windows 网络模式无效。")
        if plan.get("windows_network_mode") == "static":
            static_addr = plan.get("windows_static_address", "")
            if "/" not in static_addr:
                errors.append("Windows 静态 IP 必须填写 CIDR 前缀长度，例如 10.10.10.100/24。")
            try:
                addr = ipaddress.ip_interface(static_addr)
                gw = ipaddress.ip_address(plan.get("windows_gateway", ""))
                dns_list = [ipaddress.ip_address(x.strip()) for x in plan.get("windows_dns", "").split(",") if x.strip()]
                if addr.version != 4 or gw.version != 4 or not dns_list or any(d.version != 4 for d in dns_list):
                    raise ValueError()
            except ValueError:
                errors.append("Windows 静态网络需要有效的 IPv4 CIDR 地址、IPv4 网关及至少一个 IPv4 DNS。")
        driver_ids = plan.get("windows_driver_ids", [])
        if not isinstance(driver_ids, list) or any(not isinstance(x, int) or x < 1 for x in driver_ids):
            errors.append("选择的 WinPE 驱动包列表无效。")
        if plan.get("join_domain"):
            if not DOMAIN_RE.fullmatch(plan.get("domain_name", "")):
                errors.append("加域需要有效的 DNS 域名，例如 corp.example.com。")
            if not plan.get("domain_user") or not plan.get("domain_password"):
                errors.append("加域需要用户名和密码。")
        if plan.get("windows_start_layout", "default") not in ("default", "minimal"):
            errors.append("开始菜单设置无效。")
        if plan.get("windows_start_layout") == "minimal" and system != "windows11":
            errors.append("精简开始菜单目前仅支持 Windows 11。")
        if plan.get("windows_taskbar_search", "default") not in ("default", "hide"):
            errors.append("任务栏搜索设置无效。")
        if plan.get("windows_taskbar_align", "default") not in ("default", "left", "center"):
            errors.append("任务栏对齐设置无效。")
        if plan.get("windows_taskbar_align") in ("left", "center") and system != "windows11":
            errors.append("任务栏对齐选项目前仅支持 Windows 11。")
        if any(x not in REMOVABLE_APPS for x in plan.get("windows_remove_apps", [])):
            errors.append("包含未支持的内置应用移除选项。")
        if system == "windows_server" and plan.get("windows_remove_apps"):
            errors.append("Windows Server 不支持客户端预置应用移除选项。")
        if any(len(command) > 259 for command in _specialize_commands(plan)):
            errors.append("Windows specialize 命令超过 259 字符限制。")
        if len(plan.get("windows_first_logon", "")) > PLAN_RULES["first_logon_max"]:
            errors.append(f"首次登录命令超过 {PLAN_RULES['first_logon_max']} 字符限制，请改用「安装后 PowerShell 脚本」。")
        if not errors:
            try:
                for is_wim in (True, False):
                    sample_root = ET.fromstring(render_windows(plan, for_wim=is_wim))
                    for cmd_el in sample_root.findall(".//{*}FirstLogonCommands//{*}CommandLine"):
                        if cmd_el.text and len(cmd_el.text) > PLAN_RULES["first_logon_max"]:
                            errors.append(f"生成的 FirstLogonCommands 命令超过 {PLAN_RULES['first_logon_max']} 字符限制（当前 {len(cmd_el.text)} 字符）。")
                            break
                    if errors:
                        break
            except Exception:
                pass
        if plan.get("windows_image_mode", "index") == "name":
            if not plan.get("windows_image_name", "").strip():
                errors.append("按映像名称安装时必须填写 ISO 中的准确映像名称。")
        elif plan.get("windows_image_mode", "index") == "index":
            if not str(plan.get("image_index", "")).isdigit() or int(plan["image_index"]) < 1:
                errors.append("Windows 必须填写目标 ISO 对应的映像索引。")
        else:
            errors.append("Windows 映像选择方式无效。")
        if plan.get("windows_locale", "zh-CN") not in ("zh-CN", "en-US", "en-GB"):
            errors.append("Windows 语言选项无效。")
        if plan.get("windows_keyboard", "en-US") not in ("zh-CN", "en-US", "en-GB"):
            errors.append("Windows 键盘选项无效。")
        if plan.get("windows_account_group", "Administrators") not in ("Administrators", "Users"):
            errors.append("Windows 账户类型无效。")
        if plan.get("windows_product_key") and not KEY_RE.fullmatch(plan["windows_product_key"].upper()):
            errors.append("Windows 产品密钥格式应为 XXXXX-XXXXX-XXXXX-XXXXX-XXXXX。")
        if len(plan.get("windows_post_ps", "")) > 8000:
            errors.append("安装后 PowerShell 脚本不能超过 8000 字符。")
        if (plan.get("windows_first_logon") or plan.get("windows_post_ps")) and not plan.get("windows_auto_logon"):
            errors.append("使用首次登录命令或安装后 PowerShell 脚本时，请开启首次自动登录一次，否则安装过程不会执行。")
        if not plan.get("username"):
            errors.append("Windows 本地用户名不能为空。")
        if plan.get("username", "").lower() == "administrator" and not plan.get("windows_auto_logon"):
            errors.append("使用内置 Administrator 时须启用首次自动登录，才能在无人值守安装中启用该账户。")
        if not plan.get("windows_password"):
            errors.append("Windows 本地账户密码不能为空。")
    return errors


def _node(parent, tag, value=None, **attrs):
    child = ET.SubElement(parent, tag, attrs)
    if value is not None:
        child.text = str(value)
    return child


def _specialize_commands(p: dict) -> list[str]:
    """Keep each Windows Deployment Path within its documented 259-char limit."""
    commands = []
    if p.get("windows_start_layout") == "minimal" and p["system"] == "windows11":
        shell = r"C:\Users\Default\AppData\Local\Microsoft\Windows\Shell"
        commands.append(f'powershell.exe -NoProfile -Command "New-Item -Force -ItemType Directory \'{shell}\' | Out-Null"')
        commands.append(f'powershell.exe -NoProfile -Command "Set-Content -Encoding UTF8 -Path \'{shell}\\LayoutModification.json\' -Value (\'{{\'+[char]34+\'pinnedList\'+[char]34+\':[]}}\')"')
    if p["system"] != "windows_server":
        for app in p.get("windows_remove_apps", []):
            commands.append(
                'powershell.exe -NoProfile -Command "Get-AppxProvisionedPackage -Online | '
                f"Where-Object DisplayName -EQ '{app}' | Remove-AppxProvisionedPackage -Online\""
            )
    return commands


def _encode_unattend_password(password: str, suffix: str) -> str:
    """Encode Windows Unattend.xml password per Microsoft spec (UTF-16LE + suffix -> Base64)."""
    import base64
    return base64.b64encode((password + suffix).encode("utf-16le")).decode("ascii")


def render_windows_post_ps(p: dict, *, log_url: str = "", cleanup_unattend: bool = True) -> str:
    """Build combined post-install.ps1 (OOBE logging + network config + custom PS1 + unattend cleanup)."""
    blocks = []
    if log_url:
        safe_url = log_url.replace("'", "''")
        blocks.append("\n".join([
            f"$PxeLogUrl = '{safe_url}'",
            "function Send-PxeLog([string]$lvl, [string]$msg) {",
            "  try {",
            "    $enc = [Uri]::EscapeDataString($msg.Substring(0, [Math]::Min($msg.Length, 300)))",
            '    & curl.exe -fsS -m 5 -X POST "$PxeLogUrl?level=$lvl&source=oobe&msg=$enc" > $null 2>&1',
            "  } catch {}",
            "}",
            "Send-PxeLog 'info' 'oobe_first_logon_start'",
        ]))
    if p.get("windows_network_mode") == "static" or p.get("windows_disable_ipv6"):
        ps_lines = [
            "try {",
            "  $nics = Get-NetAdapter | Where-Object { $_.Status -eq 'Up' }",
            "  if (-not $nics) { $nics = Get-NetAdapter }",
        ]
        if p.get("windows_disable_ipv6"):
            ps_lines.append("  foreach ($n in $nics) { Disable-NetAdapterBinding -Name $n.Name -ComponentID ms_tcpip6 -ErrorAction SilentlyContinue }")
        if p.get("windows_network_mode") == "static":
            iface = ipaddress.ip_interface(p["windows_static_address"])
            gw = p["windows_gateway"]
            dns_items = ",".join(f"'{x.strip()}'" for x in p["windows_dns"].split(",") if x.strip())
            ps_lines += [
                "  $nic = $nics | Select-Object -First 1",
                "  if ($nic) {",
                "    Set-NetIPInterface -InterfaceIndex $nic.ifIndex -Dhcp Disabled -ErrorAction SilentlyContinue",
                "    Get-NetIPAddress -InterfaceIndex $nic.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue | Remove-NetIPAddress -Confirm:$false -ErrorAction SilentlyContinue",
                "    Get-NetRoute -InterfaceIndex $nic.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue | Remove-NetRoute -Confirm:$false -ErrorAction SilentlyContinue",
                f"    New-NetIPAddress -InterfaceIndex $nic.ifIndex -IPAddress '{iface.ip}' -PrefixLength {iface.network.prefixlen} -DefaultGateway '{gw}' -ErrorAction SilentlyContinue",
                f"    Set-DnsClientServerAddress -InterfaceIndex $nic.ifIndex -ServerAddresses @({dns_items}) -ErrorAction SilentlyContinue",
                "  }",
            ]
        if log_url:
            ps_lines.append("  Send-PxeLog 'info' 'network_configured'")
        ps_lines += [
            "} catch {",
            "  Write-Output \"Network config error: $_\"",
            *([ "  Send-PxeLog 'error' \"network_failed: $_\"" ] if log_url else []),
            "}",
        ]
        blocks.append("\n".join(ps_lines))
    custom_ps = (p.get("windows_post_ps") or "").strip()
    if custom_ps:
        indented = "\n".join("  " + ln for ln in custom_ps.splitlines())
        blocks.append("\n".join([
            "try {",
            indented,
            *([ "  Send-PxeLog 'info' 'custom_ps_ok'" ] if log_url else []),
            "} catch {",
            "  Write-Output \"Custom script error: $_\"",
            *([ "  Send-PxeLog 'error' \"custom_ps_failed: $_\"" ] if log_url else []),
            "}",
        ]))
    if cleanup_unattend:
        blocks.append("\n".join([
            "foreach ($f in @('C:\\Windows\\Panther\\Unattend.xml','C:\\Windows\\Panther\\Unattend\\Unattend.xml','C:\\Windows\\Setup\\Scripts\\post-install.ps1')) {",
            "  if (Test-Path $f) { Remove-Item -Force -ErrorAction SilentlyContinue $f }",
            "}",
            *([ "Send-PxeLog 'info' 'unattend_cleaned'" ] if log_url else []),
        ]))
    return "\n\n".join(blocks)


def render_windows(p: dict, *, for_wim: bool = False, first_boot_callback: str = "") -> bytes:
    # XML tree construction escapes all administrator supplied text.
    ns = "urn:schemas-microsoft-com:unattend"
    ET.register_namespace("", ns)
    ET.register_namespace("wcm", "http://schemas.microsoft.com/WMIConfig/2002/State")
    root = ET.Element(f"{{{ns}}}unattend")
    locale = p.get("windows_locale", "zh-CN")
    key_mode = p.get("windows_product_key_preset") or ("custom" if p.get("windows_product_key") else "none")
    resolved_key = ""
    if key_mode == "auto":
        resolved_key = windows_catalog.edition_for(p["system"], p["windows_edition"])["key"]
    elif key_mode == "custom":
        resolved_key = p["windows_product_key"].upper()
    if not for_wim:
        settings = _node(root, "settings")
        settings.set("pass", "windowsPE")
        setup = _node(settings, "component", name="Microsoft-Windows-Setup", processorArchitecture="amd64",
                      publicKeyToken="31bf3856ad364e35", language="neutral", versionScope="nonSxS")
        user_data = _node(setup, "UserData")
        _node(user_data, "AcceptEula", "true")
        if p.get("windows_full_name"):
            _node(user_data, "FullName", p["windows_full_name"])
        if p.get("windows_org"):
            _node(user_data, "Organization", p["windows_org"])
        key = _node(user_data, "ProductKey")
        if resolved_key:
            _node(key, "Key", resolved_key)
            _node(key, "WillShowUI", "Never")
        else:
            # Interactive edition/key selection follows the Schneegans generator's
            # Windows PE convention; the previous file omitted ProductKey and the
            # tested Server 2022 setup reported it could not read that setting.
            _node(key, "Key", "00000-00000-00000-00000-00000")
            _node(key, "WillShowUI", "Always")
        intl = _node(settings, "component", name="Microsoft-Windows-International-Core-WinPE", processorArchitecture="amd64",
                     publicKeyToken="31bf3856ad364e35", language="neutral", versionScope="nonSxS")
        ui = _node(intl, "SetupUILanguage")
        _node(ui, "UILanguage", locale)
        _node(intl, "InputLocale", p.get("windows_keyboard", "zh-CN"))
        for field in ("SystemLocale", "UILanguage", "UserLocale"):
            _node(intl, field, locale)
        driver_path = p.get("windows_driver_path", "")
        if driver_path:
            pnp = _node(settings, "component", name="Microsoft-Windows-PnpCustomizationsWinPE", processorArchitecture="amd64",
                        publicKeyToken="31bf3856ad364e35", language="neutral", versionScope="nonSxS")
            paths = _node(pnp, "DriverPaths")
            item = _node(paths, "PathAndCredentials", **{
                "{http://schemas.microsoft.com/WMIConfig/2002/State}action": "add",
                "{http://schemas.microsoft.com/WMIConfig/2002/State}keyValue": "1",
            })
            _node(item, "Path", driver_path)
        image = _node(setup, "ImageInstall")
        osimage = _node(image, "OSImage")
        _node(_node(_node(osimage, "InstallFrom"), "MetaData", **{"{http://schemas.microsoft.com/WMIConfig/2002/State}action": "add"}), "Key", "/IMAGE/NAME" if p.get("windows_image_mode") == "name" else "/IMAGE/INDEX")
        metadata = osimage.find("./InstallFrom/MetaData")
        _node(metadata, "Value", p.get("windows_image_name") if p.get("windows_image_mode") == "name" else p["image_index"])
        _node(osimage, "WillShowUI", "OnError")
        if p["disk_mode"] == "wipe":
            disk_id = p["disk"]
            cfg = _node(setup, "DiskConfiguration")
            disk = _node(cfg, "Disk", **{"{http://schemas.microsoft.com/WMIConfig/2002/State}action": "add"})
            _node(disk, "DiskID", disk_id)
            _node(disk, "WillWipeDisk", "true")
            create = _node(disk, "CreatePartitions")
            if p["firmware"] == "uefi":
                rec_mb = size(p, "recovery_mb", 0)
                entries = [("EFI", size(p, "efi_mb", 260)), ("MSR", size(p, "msr_mb", 16))]
                if rec_mb > 0:
                    entries.append(("Recovery", rec_mb))
                entries.append(("Primary", size(p, "windows_gb", 0) * 1024 or None))
                install_partition = len(entries)
            else:
                entries = [("Primary", size(p, "system_mb", 550)),
                           ("Primary", size(p, "windows_gb", 0) * 1024 or None)]
                install_partition = 2
            for i, (kind, part_size) in enumerate(entries, 1):
                part = _node(create, "CreatePartition", **{"{http://schemas.microsoft.com/WMIConfig/2002/State}action": "add"})
                _node(part, "Order", i)
                _node(part, "Type", "Primary" if kind == "Recovery" else kind)
                if part_size is None:
                    _node(part, "Extend", "true")
                else:
                    _node(part, "Size", part_size)
            modify = _node(disk, "ModifyPartitions")
            for i, (kind, _) in enumerate(entries, 1):
                part = _node(modify, "ModifyPartition", **{"{http://schemas.microsoft.com/WMIConfig/2002/State}action": "add"})
                _node(part, "Order", i)
                _node(part, "PartitionID", i)
                if kind == "EFI":
                    _node(part, "Label", "System")
                    _node(part, "Format", "FAT32")
                elif kind == "Primary":
                    _node(part, "Label", "System" if p["firmware"] == "bios" and i == 1 else "Windows")
                    if i == install_partition:
                        _node(part, "Letter", "C")
                    _node(part, "Format", "NTFS")
                    if p["firmware"] == "bios" and i == 1:
                        _node(part, "Active", "true")
                elif kind == "Recovery":
                    _node(part, "TypeID", "de94bba4-06d1-4d40-a16a-bfd50179d6ac")
            _node(_node(osimage, "InstallTo"), "DiskID", disk_id)
            _node(osimage.find("InstallTo"), "PartitionID", install_partition)
            _node(cfg, "WillShowUI", "OnError")
        else:
            # Leave disk and installation destination to Windows Setup.
            pass
        # Windows SIM emits DiskConfiguration before ImageInstall and UserData.
        # Keep the same order so Setup reads the disk layout before InstallTo.
        if p["disk_mode"] == "wipe":
            setup.remove(cfg)
            setup.insert(0, cfg)
            setup.remove(image)
            setup.insert(1, image)
        else:
            setup.remove(image)
            setup.insert(0, image)
    spec = _node(root, "settings")
    spec.set("pass", "specialize")
    shell = _node(spec, "component", name="Microsoft-Windows-Shell-Setup", processorArchitecture="amd64",
                  publicKeyToken="31bf3856ad364e35", language="neutral", versionScope="nonSxS")
    _node(shell, "ComputerName", p["hostname"])
    _node(shell, "TimeZone", p.get("timezone") or "China Standard Time")
    if for_wim and resolved_key:
        _node(shell, "ProductKey", resolved_key)
    if p.get("join_domain"):
        join = _node(spec, "component", name="Microsoft-Windows-UnattendedJoin", processorArchitecture="amd64",
                     publicKeyToken="31bf3856ad364e35", language="neutral", versionScope="nonSxS")
        identity = _node(join, "Identification")
        _node(identity, "JoinDomain", p["domain_name"])
        if p.get("domain_ou"):
            _node(identity, "MachineObjectOU", p["domain_ou"])
        credentials = _node(identity, "Credentials")
        _node(credentials, "Domain", p["domain_name"])
        _node(credentials, "Username", p["domain_user"])
        _node(credentials, "Password", p["domain_password"])
    commands = _specialize_commands(p)
    if commands:
        deployment = _node(spec, "component", name="Microsoft-Windows-Deployment", processorArchitecture="amd64",
                           publicKeyToken="31bf3856ad364e35", language="neutral", versionScope="nonSxS")
        synchronous = _node(deployment, "RunSynchronous")
        for index, line in enumerate(commands, 1):
            command = _node(synchronous, "RunSynchronousCommand",
                            **{"{http://schemas.microsoft.com/WMIConfig/2002/State}action": "add"})
            _node(command, "Description", "Windows 桌面与应用设置")
            _node(command, "Order", str(index))
            _node(command, "Path", line)
    oobe_settings = _node(root, "settings")
    oobe_settings.set("pass", "oobeSystem")
    shell = _node(oobe_settings, "component", name="Microsoft-Windows-Shell-Setup", processorArchitecture="amd64",
                  publicKeyToken="31bf3856ad364e35", language="neutral", versionScope="nonSxS")
    oobe_intl = _node(oobe_settings, "component", name="Microsoft-Windows-International-Core", processorArchitecture="amd64",
                      publicKeyToken="31bf3856ad364e35", language="neutral", versionScope="nonSxS")
    _node(oobe_intl, "InputLocale", p.get("windows_keyboard", "zh-CN"))
    for field in ("SystemLocale", "UILanguage", "UserLocale"):
        _node(oobe_intl, field, locale)
    user_accounts = _node(shell, "UserAccounts")
    if p.get("windows_password"):
        admin_pw = _node(user_accounts, "AdministratorPassword")
        _node(admin_pw, "Value", _encode_unattend_password(p["windows_password"], "AdministratorPassword"))
        _node(admin_pw, "PlainText", "false")
    if p["username"].lower() != "administrator":
        accounts = _node(user_accounts, "LocalAccounts")
        account = _node(accounts, "LocalAccount", **{"{http://schemas.microsoft.com/WMIConfig/2002/State}action": "add"})
        _node(account, "Name", p["username"])
        _node(account, "Group", p.get("windows_account_group", "Administrators"))
        if p.get("windows_display_name"):
            _node(account, "DisplayName", p["windows_display_name"])
        if p.get("windows_password"):
            _node(_node(account, "Password"), "Value", _encode_unattend_password(p["windows_password"], "Password"))
            _node(account.find("Password"), "PlainText", "false")
    oobe = _node(shell, "OOBE")
    _node(oobe, "HideEULAPage", "true")
    _node(oobe, "HideOnlineAccountScreens", "true" if p.get("windows_hide_online", True) else "false")
    _node(oobe, "HideWirelessSetupInOOBE", "true" if p.get("windows_hide_wifi", True) else "false")
    if p["system"] == "windows_server":
        _node(oobe, "HideLocalAccountScreen", "true")
    _node(oobe, "ProtectYourPC", "3")
    if p.get("windows_auto_logon"):
        autologon = _node(shell, "AutoLogon")
        _node(autologon, "Username", p["username"])
        _node(autologon, "Enabled", "true")
        _node(autologon, "LogonCount", "1")
        _node(_node(autologon, "Password"), "Value", _encode_unattend_password(p["windows_password"], "Password"))
        _node(autologon.find("Password"), "PlainText", "false")
    taskbar_commands = []
    if not for_wim:
        if p.get("windows_disable_ipv6"):
            taskbar_commands.append(
                'powershell.exe -NoP -C "Disable-NetAdapterBinding -Name \'*\' -ComponentID ms_tcpip6 -EA 0"'
            )
        if p.get("windows_network_mode") == "static":
            iface = ipaddress.ip_interface(p["windows_static_address"])
            gw = p["windows_gateway"]
            dns_items = ",".join(f"'{x.strip()}'" for x in p["windows_dns"].split(",") if x.strip())
            taskbar_commands.append(
                f'powershell.exe -NoP -C "$i=(Get-NetAdapter|? Status -eq Up|select -First 1).ifIndex;'
                f'New-NetIPAddress $i {iface.ip} -PrefixLength {iface.network.prefixlen} -DefaultGateway {gw} -EA 0"'
            )
            taskbar_commands.append(
                f'powershell.exe -NoP -C "$i=(Get-NetAdapter|? Status -eq Up|select -First 1).ifIndex;'
                f'Set-DnsClientServerAddress $i @({dns_items}) -EA 0"'
            )
    if p.get("windows_taskbar_search") == "hide":
        taskbar_commands.append(r"reg add HKCU\Software\Microsoft\Windows\CurrentVersion\Search /v SearchboxTaskbarMode /t REG_DWORD /d 0 /f")
    if p.get("windows_taskbar_align") in ("left", "center") and p["system"] == "windows11":
        value = "0" if p["windows_taskbar_align"] == "left" else "1"
        taskbar_commands.append(r"reg add HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced /v TaskbarAl /t REG_DWORD /d " + value + " /f")
    if p.get("windows_first_logon"):
        taskbar_commands.append(p["windows_first_logon"])
    if for_wim:
        if render_windows_post_ps(p):
            taskbar_commands.append(
                r'cmd /c powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\Windows\Setup\Scripts\post-install.ps1 '
                r'> C:\Windows\Setup\Scripts\post-install.log 2>&1'
            )
    elif p.get("windows_post_ps", "").strip():
        import base64
        script_text = p["windows_post_ps"].strip()
        encoded = base64.b64encode(script_text.encode("utf-16le")).decode("ascii")
        inline_cmd = f"powershell.exe -NoProfile -ExecutionPolicy Bypass -EncodedCommand {encoded}"
        if len(inline_cmd) <= PLAN_RULES["first_logon_max"]:
            taskbar_commands.append(inline_cmd)
        else:
            b64_utf8 = base64.b64encode(script_text.encode("utf-8-sig")).decode("ascii")
            chunk_len = 160
            for idx in range(0, len(b64_utf8), chunk_len):
                op = ">" if idx == 0 else ">>"
                taskbar_commands.append(f"cmd /c echo {b64_utf8[idx:idx + chunk_len]}{op}C:\\Windows\\Temp\\ppp-post.b64")
            taskbar_commands.append(
                "powershell -NoP -EP Bypass -C \""
                "[IO.File]::WriteAllBytes('C:\\Windows\\Temp\\ppp-post.ps1',"
                "[Convert]::FromBase64String((gc C:\\Windows\\Temp\\ppp-post.b64 -Raw)));"
                "& C:\\Windows\\Temp\\ppp-post.ps1;rm C:\\Windows\\Temp\\ppp-post.*\""
            )
    if first_boot_callback:
        taskbar_commands.append(first_boot_callback)
    if taskbar_commands:
        commands = _node(shell, "FirstLogonCommands")
        for order, line in enumerate(taskbar_commands, 1):
            command = _node(commands, "SynchronousCommand", **{"{http://schemas.microsoft.com/WMIConfig/2002/State}action": "add"})
            _node(command, "Order", order)
            _node(command, "CommandLine", line)
            _node(command, "Description", "任务栏设置或管理员指定命令")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _ubuntu_custom_storage(p: dict) -> dict:
    disk_match = {"path" if p.get("disk_match", "path") == "path" else "serial": p["disk"]}
    actions = [{"id": "disk0", "type": "disk", **disk_match,
                "ptable": "gpt" if p["firmware"] == "uefi" else "msdos",
                "wipe": "superblock-recursive", "grub_device": True}]
    if p["firmware"] == "uefi":
        actions.extend([
            {"id": "efi", "type": "partition", "device": "disk0", "size": f"{size(p, 'efi_mb', 512)}M", "flag": "boot"},
            {"id": "efi-fs", "type": "format", "volume": "efi", "fstype": "fat32"},
            {"id": "efi-mount", "type": "mount", "device": "efi-fs", "path": "/boot/efi"},
        ])
    root_gb = size(p, "root_gb", 0)
    home_gb = size(p, "home_gb", 0)
    if home_gb and not root_gb:
        # A size of -1 consumes the remaining disk; create fixed partitions first.
        actions.extend([
            {"id": "home", "type": "partition", "device": "disk0", "size": f"{home_gb}G"},
            {"id": "home-fs", "type": "format", "volume": "home", "fstype": "ext4"},
            {"id": "home-mount", "type": "mount", "device": "home-fs", "path": "/home"},
        ])
    actions.extend([
        {"id": "root", "type": "partition", "device": "disk0", "size": f"{root_gb}G" if root_gb else -1},
        {"id": "root-fs", "type": "format", "volume": "root", "fstype": "ext4"},
        {"id": "root-mount", "type": "mount", "device": "root-fs", "path": "/"},
    ])
    if home_gb and root_gb:
        actions.extend([
            {"id": "home", "type": "partition", "device": "disk0", "size": f"{home_gb}G"},
            {"id": "home-fs", "type": "format", "volume": "home", "fstype": "ext4"},
            {"id": "home-mount", "type": "mount", "device": "home-fs", "path": "/home"},
        ])
    swap_size = size(p, "swap_gb", 0)
    return {"config": actions, "swap": {"size": f"{swap_size}G" if swap_size else 0}}


def render_ubuntu(p: dict) -> bytes:
    mirror = p.get("mirror", "tsinghua")
    url = p.get("mirror_custom") if mirror == "custom" else MIRRORS[mirror]
    version = p.get("ubuntu_version", "26.04")
    source_types = "deb deb-src" if p.get("ubuntu_source_enabled", True) else "deb"
    security_url = url if p.get("ubuntu_security_mirror", False) else "http://security.ubuntu.com/ubuntu/"
    if version == "22.04":
        source_lines = [f"{kind} {url} $RELEASE{pocket} main restricted universe multiverse"
                        for pocket in ("", "-updates", "-backports")
                        for kind in source_types.split()]
        source_lines.extend(f"{kind} {security_url} $RELEASE-security main restricted universe multiverse"
                            for kind in source_types.split())
        if p.get("ubuntu_proposed", False):
            source_lines.extend(f"{kind} {url} $RELEASE-proposed main restricted universe multiverse"
                                for kind in source_types.split())
        sources_list = "\n".join(source_lines) + "\n"
    else:
        source_blocks = [f"Types: {source_types}\nURIs: {url}\nSuites: $RELEASE $RELEASE-updates $RELEASE-backports\n"
                         "Components: main restricted universe multiverse\nSigned-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg",
                         f"Types: {source_types}\nURIs: {security_url}\nSuites: $RELEASE-security\n"
                         "Components: main restricted universe multiverse\nSigned-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg"]
        if p.get("ubuntu_proposed", False):
            source_blocks.append(f"Types: {source_types}\nURIs: {url}\nSuites: $RELEASE-proposed\n"
                                 "Components: main restricted universe multiverse\nSigned-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg")
        sources_list = "\n\n".join(source_blocks) + "\n"
    storage = {"layout": {"name": p.get("storage_layout", "direct")}}
    if p["disk_mode"] == "wipe":
        if p.get("storage_layout") == "custom":
            storage = _ubuntu_custom_storage(p)
        else:
            storage["layout"]["match"] = {"path" if p.get("disk_match", "path") == "path" else "serial": p["disk"]}
            if p["firmware"] == "bios":
                storage["layout"]["ptable"] = "msdos"
            if p.get("storage_layout") == "lvm":
                storage["layout"]["sizing-policy"] = "all"
    keys = [line.strip() for line in p.get("ubuntu_ssh_keys", "").splitlines() if line.strip()]
    requested_packages = list(dict.fromkeys(package for package in p.get("packages", []) if package != "openssh-server"))
    autoinstall = {"version": 1,
            "identity": {"hostname": p["hostname"], "username": p["username"], "password": p["password_hash"]},
            "locale": p.get("locale") or "zh_CN.UTF-8", "keyboard": {"layout": p.get("keyboard") or "us"},
            "timezone": p.get("timezone") or "Asia/Shanghai",
            "refresh-installer": {"update": False},
            "apt": {"preserve_sources_list": False, "mirror-selection": {"primary": [{"uri": url}]},
                    "sources_list": sources_list, "fallback": "offline-install", "geoip": False},
            "ssh": {"install-server": p.get("ubuntu_ssh_install", True), "authorized-keys": keys, "allow-pw": not bool(keys)},
            "shutdown": p.get("ubuntu_shutdown", "reboot")}
    if p.get("ubuntu_source") == "minimal":
        autoinstall["source"] = {"id": "ubuntu-server-minimal"}
    if p.get("ubuntu_network_mode") == "static":
        iface = {
            "dhcp4": False, "addresses": [p["ubuntu_static_address"]],
            "routes": [{"to": "default", "via": p["ubuntu_gateway"]}],
            "nameservers": {"addresses": [item.strip() for item in p["ubuntu_dns"].split(",") if item.strip()]}}
        if p.get("ubuntu_disable_ipv6", False):
            iface.update({"dhcp6": False, "accept-ra": False, "link-local": []})
        autoinstall["network"] = {"version": 2, "ethernets": {p["ubuntu_network_interface"]: iface}}
    elif p.get("ubuntu_disable_ipv6", False):
        autoinstall["network"] = {"version": 2, "ethernets": {"all-en": {
            "match": {"name": "e*"}, "dhcp4": True, "dhcp6": False, "accept-ra": False, "link-local": []}}}
    first_boot = []
    if requested_packages:
        # Package installation must never hold up the base OS install when offline.
        packages = " ".join(requested_packages)
        first_boot.append("if timeout 45 apt-get update -o Acquire::Retries=0 -o Acquire::http::Timeout=8 "
                          "-o Acquire::https::Timeout=8 -o APT::Update::Error-Mode=any; then "
                          f"timeout 900 apt-get install -y {packages} || true; fi")
    if p.get("ubuntu_first_boot", "").strip():
        first_boot.append(p["ubuntu_first_boot"].strip())
    if first_boot:
        autoinstall["user-data"] = {"runcmd": first_boot}
    data = {"autoinstall": autoinstall}
    if p["disk_mode"] == "wipe":
        autoinstall["storage"] = storage
    else:
        autoinstall["interactive-sections"] = ["storage"]
    errors = list(AUTOINSTALL_VALIDATOR.iter_errors(autoinstall))
    if errors:
        raise ValueError("Ubuntu autoinstall schema 校验失败：" + errors[0].message)
    user_data = "#cloud-config\n" + yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    return user_data.encode("utf-8")


def _linux_mirror_url(p: dict) -> str:
    system = p.get("system", "ubuntu")
    mirror = p.get("mirror", "tsinghua")
    if mirror == "custom":
        return p.get("mirror_custom", "").strip()
    table = LINUX_MIRRORS.get(system, MIRRORS)
    return table.get(mirror, next(iter(table.values())))


def _sh_single_quote(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


def render_kickstart(p: dict) -> bytes:
    """Render RHEL 9 / CentOS Stream 9 / Rocky / Alma / UOS-Server Kickstart."""
    disk_name = Path(p["disk"]).name
    lang = p.get("locale") or "zh_CN.UTF-8"
    keyboard = p.get("keyboard") or "us"
    tz = p.get("timezone") or "Asia/Shanghai"
    noipv6 = " --noipv6" if p.get("ubuntu_disable_ipv6") else ""
    if p.get("ubuntu_network_mode") == "static":
        iface = ipaddress.ip_interface(p["ubuntu_static_address"])
        dns = ",".join(x.strip() for x in p["ubuntu_dns"].split(",") if x.strip())
        net_line = (
            f"network --bootproto=static --device={p['ubuntu_network_interface']} "
            f"--ip={iface.ip} --netmask={iface.netmask} --gateway={p['ubuntu_gateway']} "
            f"--nameserver={dns} --activate --onboot=yes{noipv6} --hostname={p['hostname']}"
        )
    else:
        net_line = f"network --bootproto=dhcp --activate --onboot=yes{noipv6} --hostname={p['hostname']}"
    lines = [
        "# PxeHub RHEL 9+ / CentOS Stream 9 Kickstart",
        "text",
        "eula --agreed",
        "# PXEHUB_NET_REPO",
        "poweroff" if p.get("ubuntu_shutdown") == "poweroff" else "reboot",
        f"lang {lang}",
        f"keyboard --vckeymap={keyboard}",
        f"timezone {tz} --utc",
        net_line,
        "rootpw --lock",
        f"user --name={p['username']} --groups=wheel --iscrypted --password={p['password_hash']}",
    ]
    for key in [ln.strip() for ln in p.get("ubuntu_ssh_keys", "").splitlines() if ln.strip()]:
        lines.append(f'sshkey --username={p["username"]} "{key}"')
    lines += [
        "firewall --enabled --service=ssh",
        "zerombr",
        f"clearpart --all --initlabel --drives={disk_name}",
        f"ignoredisk --only-use={disk_name}",
    ]
    layout = p.get("storage_layout", "direct")
    if layout == "custom":
        if p["firmware"] == "uefi":
            lines.append(f'part /boot/efi --fstype="efi" --ondisk={disk_name} --size={size(p, "efi_mb", 512)}')
        lines.append(f'part /boot --fstype="xfs" --ondisk={disk_name} --size=1024')
        root_gb = size(p, "root_gb", 0)
        home_gb = size(p, "home_gb", 0)
        swap_gb = size(p, "swap_gb", 0)
        if root_gb > 0:
            lines.append(f'part / --fstype="xfs" --ondisk={disk_name} --size={root_gb * 1024}')
        else:
            lines.append(f'part / --fstype="xfs" --ondisk={disk_name} --size=8192 --grow')
        if home_gb > 0:
            lines.append(f'part /home --fstype="xfs" --ondisk={disk_name} --size={home_gb * 1024}')
        if swap_gb > 0:
            lines.append(f'part swap --fstype="swap" --ondisk={disk_name} --size={swap_gb * 1024}')
    else:
        part_type = "lvm" if layout == "lvm" else "plain"
        lines.append(f"autopart --type={part_type}")
    pkgs = ["@^minimal-environment"]
    if p.get("ubuntu_ssh_install", True):
        pkgs.append("openssh-server")
    for pkg in p.get("packages", []):
        if pkg not in ("openssh-server", "docker.io"):
            pkgs.append(pkg)
    lines += ["", "%packages", *pkgs, "%end", "", "%pre --erroronfail", "# PXEHUB_PRE_CALLBACK", "%end", "", "%onerror", "# PXEHUB_ERROR_CALLBACK", "%end"]
    first_boot = (p.get("ubuntu_first_boot") or "").strip()
    lines += [
        "",
        "%post --log=/root/pxehub-post.log",
        f'echo "{p["username"]} ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/90-pxehub && chmod 440 /etc/sudoers.d/90-pxehub',
        "# PXEHUB_POST_CALLBACK",
    ]
    if first_boot:
        lines += [
            "cat > /usr/local/sbin/pxehub-firstboot.sh <<'PXEEOF'",
            "#!/bin/bash",
            first_boot,
            "# PXEHUB_FIRST_BOOT_CALLBACK",
            "systemctl disable pxehub-firstboot.service >/dev/null 2>&1 || true",
            "PXEEOF",
            "chmod +x /usr/local/sbin/pxehub-firstboot.sh",
            "cat > /etc/systemd/system/pxehub-firstboot.service <<'UNITEOF'",
            "[Unit]",
            "Description=PxeHub First Boot Script",
            "After=network-online.target",
            "Wants=network-online.target",
            "[Service]",
            "Type=oneshot",
            "ExecStart=/usr/local/sbin/pxehub-firstboot.sh",
            "[Install]",
            "WantedBy=multi-user.target",
            "UNITEOF",
            "systemctl enable pxehub-firstboot.service",
        ]
    else:
        lines.append("# PXEHUB_FIRST_BOOT_SERVICE")
    lines.append("%end")
    return ("\n".join(lines) + "\n").encode("utf-8")


def render_preseed(p: dict) -> bytes:
    """Render Debian / Kali Linux d-i Preseed configuration."""
    from urllib.parse import urlparse
    parsed = urlparse(_linux_mirror_url(p))
    mirror_host = parsed.netloc or "mirrors.tuna.tsinghua.edu.cn"
    mirror_dir = "/" + (parsed.path.strip("/") or p.get("system", "debian"))
    mirror_proto = parsed.scheme if parsed.scheme in ("http", "https") else "http"
    locale = p.get("locale") or "zh_CN.UTF-8"
    lang = locale.split(".")[0]
    keyboard = p.get("keyboard") or "us"
    tz = p.get("timezone") or "Asia/Shanghai"
    lines = [
        f"# PxeHub {p.get('system', 'debian')} Preseed",
        f"d-i debian-installer/locale string {locale}",
        f"d-i debian-installer/language string {lang}",
        f"d-i keyboard-configuration/xkb-keymap select {keyboard}",
        f"d-i netcfg/get_hostname string {p['hostname']}",
        "d-i netcfg/get_domain string localdomain",
        "d-i netcfg/choose_interface select auto",
    ]
    if p.get("ubuntu_network_mode") == "static":
        iface = ipaddress.ip_interface(p["ubuntu_static_address"])
        dns_list = " ".join(x.strip() for x in p["ubuntu_dns"].split(",") if x.strip())
        lines += [
            "d-i netcfg/disable_autoconfig boolean true",
            f"d-i netcfg/get_ipaddress string {iface.ip}",
            f"d-i netcfg/get_netmask string {iface.netmask}",
            f"d-i netcfg/get_gateway string {p['ubuntu_gateway']}",
            f"d-i netcfg/get_nameservers string {dns_list}",
            "d-i netcfg/confirm_static boolean true",
        ]
    lines += [
        f"d-i mirror/protocol string {mirror_proto}",
        "d-i mirror/country string manual",
        f"d-i mirror/{mirror_proto}/hostname string {mirror_host}",
        f"d-i mirror/{mirror_proto}/directory string {mirror_dir}",
        f'd-i mirror/{mirror_proto}/proxy string ""',
        *(["d-i mirror/suite string kali-rolling"] if p.get("system") == "kali" else []),
        "d-i clock-setup/utc boolean true",
        f"d-i time/zone string {tz}",
        "d-i passwd/root-login boolean false",
        f"d-i passwd/user-fullname string {p['username']}",
        f"d-i passwd/username string {p['username']}",
        f"d-i passwd/user-password-crypted password {p['password_hash']}",
        "d-i user-setup/allow-password-weak boolean true",
        f"d-i partman-auto/disk string {p['disk']}",
        "d-i partman-auto/method string " + ("lvm" if p.get("storage_layout") == "lvm" else "regular"),
        "d-i partman-auto/choose_recipe select atomic",
        "d-i partman-lvm/device_remove_lvm boolean true",
        "d-i partman-lvm/confirm boolean true",
        "d-i partman-lvm/confirm_nooverwrite boolean true",
        "d-i partman-partitioning/confirm_write_new_label boolean true",
        "d-i partman/choose_partition select finish",
        "d-i partman/confirm boolean true",
        "d-i partman/confirm_nooverwrite boolean true",
        "d-i partman-efi/non_efi_system boolean true" if p["firmware"] == "uefi" else "d-i partman-efi/non_efi_system boolean false",
        "d-i grub-installer/only_debian boolean true",
        f"d-i grub-installer/bootdev string {p['disk']}",
        "tasksel tasksel/first multiselect standard",
    ]
    pkgs = list(dict.fromkeys((["openssh-server"] if p.get("ubuntu_ssh_install", True) else []) + list(p.get("packages", []))))
    if pkgs:
        lines.append(f"d-i pkgsel/include string {' '.join(pkgs)}")
    lines.append("d-i pkgsel/upgrade select none")
    lines.append("popularity-contest popularity-contest/participate boolean false")
    late_cmds = [f"echo '{p['username']} ALL=(ALL) NOPASSWD:ALL' > /target/etc/sudoers.d/90-pxehub && chmod 440 /target/etc/sudoers.d/90-pxehub"]
    keys = [ln.strip() for ln in p.get("ubuntu_ssh_keys", "").splitlines() if ln.strip()]
    if keys:
        joined = "\\n".join(keys).replace("'", "'\"'\"'")
        late_cmds.append(f"in-target mkdir -p /home/{p['username']}/.ssh && printf '{joined}\\n' > /target/home/{p['username']}/.ssh/authorized_keys && in-target chown -R {p['username']}:{p['username']} /home/{p['username']}/.ssh && chmod 700 /target/home/{p['username']}/.ssh && chmod 600 /target/home/{p['username']}/.ssh/authorized_keys")
    if p.get("ubuntu_disable_ipv6"):
        late_cmds.append("printf 'net.ipv6.conf.all.disable_ipv6=1\\nnet.ipv6.conf.default.disable_ipv6=1\\n' > /target/etc/sysctl.d/99-pxehub-noipv6.conf")
    first_boot = (p.get("ubuntu_first_boot") or "").strip()
    if first_boot:
        script_b64 = __import__("base64").b64encode((first_boot + "\n").encode("utf-8")).decode("ascii")
        late_cmds.append(f"echo '{script_b64}' | base64 -d > /target/usr/local/sbin/pxehub-firstboot.sh && chmod +x /target/usr/local/sbin/pxehub-firstboot.sh")
    lines += [
        "# PXEHUB_EARLY_CMD",
        f"d-i preseed/late_command string {'; '.join(late_cmds)} # PXEHUB_LATE_CMD",
        "d-i debian-installer/exit/poweroff boolean true" if p.get("ubuntu_shutdown") == "poweroff" else "d-i finish-install/reboot_in_progress note",
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def render_arch_script(p: dict) -> bytes:
    """Render self-contained Arch Linux automated install script executed via archiso script=."""
    mirror_url = _linux_mirror_url(p).rstrip("/")
    disk = p["disk"]
    uefi = p["firmware"] == "uefi"
    locale = p.get("locale") or "en_US.UTF-8"
    tz = p.get("timezone") or "Asia/Shanghai"
    pkgs = ["base", "linux", "linux-firmware", "networkmanager", "grub", "sudo"]
    if uefi:
        pkgs.append("efibootmgr")
    if p.get("ubuntu_ssh_install", True):
        pkgs.append("openssh")
    for pkg in p.get("packages", []):
        mapped = "docker" if pkg == "docker.io" else pkg
        if mapped not in pkgs:
            pkgs.append(mapped)
    keys = [ln.strip() for ln in p.get("ubuntu_ssh_keys", "").splitlines() if ln.strip()]
    first_boot = (p.get("ubuntu_first_boot") or "").strip()
    if p.get("ubuntu_network_mode") == "static":
        iface = ipaddress.ip_interface(p["ubuntu_static_address"])
        dns = ";".join(x.strip() for x in p["ubuntu_dns"].split(",") if x.strip())
        nm_lines = [
            "cat > /mnt/etc/NetworkManager/system-connections/pxehub.nmconnection <<'NMEOF'",
            "[connection]",
            "id=pxehub",
            "type=ethernet",
            f"interface-name={p['ubuntu_network_interface']}",
            "[ipv4]",
            "method=manual",
            f"address1={iface.ip}/{iface.network.prefixlen},{p['ubuntu_gateway']}",
            f"dns={dns};",
            "[ipv6]",
            "method=" + ("disabled" if p.get("ubuntu_disable_ipv6") else "auto"),
            "NMEOF",
            "chmod 600 /mnt/etc/NetworkManager/system-connections/pxehub.nmconnection",
        ]
    elif p.get("ubuntu_disable_ipv6"):
        nm_lines = [
            "mkdir -p /mnt/etc/sysctl.d",
            "printf 'net.ipv6.conf.all.disable_ipv6=1\\nnet.ipv6.conf.default.disable_ipv6=1\\n' > /mnt/etc/sysctl.d/99-pxehub-noipv6.conf",
        ]
    else:
        nm_lines = []

    part_block = [
        f"wipefs -af {_sh_single_quote(disk)}",
        "PART_PREFIX=\"\"",
        f"case {_sh_single_quote(disk)} in *nvme*|*mmcblk*) PART_PREFIX=\"p\" ;; esac",
    ]
    if uefi:
        efi_mb = size(p, "efi_mb", 512)
        part_block += [
            f"sgdisk -Z {_sh_single_quote(disk)}",
            f"sgdisk -n 1:0:+{efi_mb}M -t 1:ef00 -n 2:0:0 -t 2:8300 {_sh_single_quote(disk)}",
            f"partprobe {_sh_single_quote(disk)} && sleep 2",
            f"EFI_PART={_sh_single_quote(disk)}${{PART_PREFIX}}1",
            f"ROOT_PART={_sh_single_quote(disk)}${{PART_PREFIX}}2",
            "mkfs.fat -F32 \"$EFI_PART\"",
            "mkfs.ext4 -F \"$ROOT_PART\"",
            "mount \"$ROOT_PART\" /mnt",
            "mount --mkdir \"$EFI_PART\" /mnt/boot",
        ]
    else:
        part_block += [
            f"printf 'label: dos\\n,,83,*\\n' | sfdisk {_sh_single_quote(disk)}",
            f"partprobe {_sh_single_quote(disk)} && sleep 2",
            f"ROOT_PART={_sh_single_quote(disk)}${{PART_PREFIX}}1",
            "mkfs.ext4 -F \"$ROOT_PART\"",
            "mount \"$ROOT_PART\" /mnt",
        ]

    lines = [
        "#!/usr/bin/env bash",
        "set -euo pipefail",
        'PXE_REPORT_BASE="__PXE_REPORT_BASE__"',
        'report() { [ -n "$PXE_REPORT_BASE" ] && curl -fsS -m 10 -X POST "$PXE_REPORT_BASE/$1" >/dev/null 2>&1 || true; }',
        "trap 'report failed' ERR",
        "report installing",
        "systemctl stop reflector.service >/dev/null 2>&1 || true",
        f"echo 'Server = {mirror_url}/$repo/os/$arch' > /etc/pacman.d/mirrorlist",
        *part_block,
        f"pacstrap -K /mnt {' '.join(pkgs)}",
        "genfstab -U /mnt >> /mnt/etc/fstab",
        f"ln -sf /usr/share/zoneinfo/{tz} /mnt/etc/localtime",
        "arch-chroot /mnt hwclock --systohc",
        f"sed -i '/^{re.escape(locale)}/s/^#//' /mnt/etc/locale.gen || true",
        f"grep -q '^{re.escape(locale)}' /mnt/etc/locale.gen || echo '{locale} UTF-8' >> /mnt/etc/locale.gen",
        "arch-chroot /mnt locale-gen",
        f"echo 'LANG={locale}' > /mnt/etc/locale.conf",
        f"echo {_sh_single_quote(p['hostname'])} > /mnt/etc/hostname",
        f"arch-chroot /mnt useradd -m -G wheel -s /bin/bash {_sh_single_quote(p['username'])}",
        f"printf '%s:%s\\n' {_sh_single_quote(p['username'])} {_sh_single_quote(p['password_hash'])} | arch-chroot /mnt chpasswd -e",
        "echo '%wheel ALL=(ALL:ALL) NOPASSWD: ALL' > /mnt/etc/sudoers.d/90-pxehub && chmod 440 /mnt/etc/sudoers.d/90-pxehub",
    ]
    if keys:
        key_payload = "\n".join(keys) + "\n"
        lines += [
            f"mkdir -p /mnt/home/{p['username']}/.ssh",
            f"cat > /mnt/home/{p['username']}/.ssh/authorized_keys <<'KEYEOF'",
            key_payload.rstrip("\n"),
            "KEYEOF",
            f"arch-chroot /mnt chown -R {p['username']}:{p['username']} /home/{p['username']}/.ssh",
            f"chmod 700 /mnt/home/{p['username']}/.ssh && chmod 600 /mnt/home/{p['username']}/.ssh/authorized_keys",
        ]
    lines += nm_lines
    lines.append("arch-chroot /mnt systemctl enable NetworkManager")
    if p.get("ubuntu_ssh_install", True):
        lines.append("arch-chroot /mnt systemctl enable sshd")
    if uefi:
        lines.append("arch-chroot /mnt grub-install --target=x86_64-efi --efi-directory=/boot --bootloader-id=GRUB --removable")
    else:
        lines.append(f"arch-chroot /mnt grub-install --target=i386-pc {_sh_single_quote(disk)}")
    lines.append("arch-chroot /mnt grub-mkconfig -o /boot/grub/grub.cfg")
    if first_boot:
        lines += [
            "cat > /mnt/usr/local/sbin/pxehub-firstboot.sh <<'FBEOF'",
            "#!/usr/bin/env bash",
            first_boot,
            "FBEOF",
            "chmod +x /mnt/usr/local/sbin/pxehub-firstboot.sh",
            "cat > /mnt/etc/systemd/system/pxehub-firstboot.service <<'UNITEOF'",
            "[Unit]\nDescription=PxeHub First Boot\nAfter=network-online.target\nWants=network-online.target\n[Service]\nType=oneshot\nExecStart=/usr/local/sbin/pxehub-firstboot.sh\n[Install]\nWantedBy=multi-user.target",
            "UNITEOF",
            "arch-chroot /mnt systemctl enable pxehub-firstboot.service",
        ]
    lines += [
        "# PXEHUB_ARCH_FIRSTBOOT",
        "report installed",
        "umount -R /mnt",
        "poweroff" if p.get("ubuntu_shutdown") == "poweroff" else "reboot",
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def output(p: dict) -> tuple[str, bytes, str]:
    errors = validate(p)
    if errors:
        raise ValueError("；".join(errors))
    system = p["system"]
    if system == "ubuntu":
        content = render_ubuntu(p)
        return "ubuntu-autoinstall.yaml", content, hashlib.sha256(content).hexdigest()
    if system == "centos":
        content = render_kickstart(p)
        return "centos-ks.cfg", content, hashlib.sha256(content).hexdigest()
    if system in ("debian", "kali"):
        content = render_preseed(p)
        return f"{system}-preseed.cfg", content, hashlib.sha256(content).hexdigest()
    if system == "arch":
        content = render_arch_script(p)
        return "arch-install.sh", content, hashlib.sha256(content).hexdigest()
    content = render_windows(p)
    return "Autounattend.xml", content, hashlib.sha256(content).hexdigest()


def download(p: dict) -> tuple[str, bytes, str]:
    name, content, _ = output(p)
    if p["system"] == "ubuntu":
        media = "text/yaml; charset=utf-8"
    elif p["system"] in WINDOWS_SYSTEMS:
        media = "application/xml; charset=utf-8"
    else:
        media = "text/plain; charset=utf-8"
    return name, content, media
