# PxeHub

> **Version**: `v0.0.2` · **License**: [MIT](LICENSE) · **Deploy**: Docker Compose

**PxeHub** 是一套开箱即用的自建 PXE 网络装机与无人值守自动化部署平台。通过单份 `docker-compose` 编排 Web 控制台、高速 HTTP 文件服务、只读 SMB 共享、只读 NFSv3 共享与 ProxyDHCP/TFTP 服务，完整支持 **Legacy BIOS** 与 **UEFI Secure Boot（安全启动）** 下的 Ubuntu Server、CentOS 9+、Debian、Kali、Arch Linux、Deepin、统信 UOS、Windows 10/11/Server 原版交互安装、全自动无人值守部署与自定义 WIM/ESD 一键恢复。

> [!IMPORTANT]
> **声明**：本项目由 **ChatGPT** 与 **Gemini** 协作开发，当前版本为 `v0.0.2`。PXE 自动化装机涉及磁盘清盘与网络引导，**投入生产环境前请务必在隔离测试网段充分测试验证！**

> 深入的系统架构、引导链路、协议实现、安全设计与排障指南请查阅技术文档：**[TECHNICAL.md](TECHNICAL.md)**。

---

## 技术栈

| 层级 | 技术选型 | 说明 |
|---|---|---|
| **前端控制台** | Vue 3 · Vite 6 · Arco Design Vue · ECharts 5 | 单页应用，内置白天/黑夜液态玻璃主题、网卡实时流量折线图、原生拖拽排序 |
| **后端服务** | Python 3.12 · FastAPI · Uvicorn · Pydantic v2 | REST API、20 GiB 分片断点续传、动态 iPXE/GRUB 引导脚本与无人值守配置渲染 |
| **持久化与安全** | SQLite (WAL 模式) · Argon2 · Cryptography (Fernet) | 管理员认证、方案密码与快照加密存储、每日自动在线备份、系统审计日志 |
| **网络引导层** | dnsmasq (ProxyDHCP/TFTP) · iPXE · shimx64 · GRUB 2 · wimboot v2.9.0 | 不接管现有局域网 DHCP；支持 BIOS/UEFI 双栈、UEFI Secure Boot 与免 U 盘 MOK 注册 |
| **文件与共享层** | Nginx 1.27 · Samba 4 (SMB2/3) · NFS-Ganesha (NFSv3/v4) · 7-Zip · xorriso · wimlib · sbsigntool | HTTP Range 大文件分发、只读 WIM/ISO 共享、Deepin/UOS 只读 NFS 根挂载、MOK 内核自动签名 |
| **WinPE 工具** | MinGW-w64 自编译 `pppfetch.exe` | 轻量原生 WinPE HTTP 客户端，负责下载 WIM/驱动/脚本与状态日志回传 |
| **部署方式** | Docker Compose（5 容器） | `generator`、`files`、`smb`、`nfs`、`proxydhcp` 一键构建与启停 |

---

## 核心功能

- **BIOS / UEFI 双栈 + Secure Boot 安全启动**：
  - Legacy BIOS 走 `undionly.kpxe` → iPXE 菜单；
  - UEFI Secure Boot 走微软签名 `shimx64.efi` → Ubuntu 官方签名 `grubx64.efi`；Ubuntu 零配置直启，非 Ubuntu Linux（CentOS 9 / Debian / Kali / Arch / Deepin / UOS）内核导入时自动用 PxeHub MOK 签名，Windows 通过 MOK 签名 `ipxe-signed.efi` + 微软签名 `wimboot v2.9.0` 高速 HTTP 挂载（支持免 U 盘网络一次性 MOK 注册）。
  - 自动执行 **BIOS / UEFI 固件隔离**，防止在 UEFI 设备误选 BIOS 分区方案。
- **PXE 引导菜单拖拽编排**：位于「启动配置 → PXE 引导菜单」，支持按住拖拽手柄自由排序、开关显示/隐藏任意菜单项，同时作用于 BIOS (iPXE) 与 UEFI (GRUB)。
- **资源统一管理（镜像 / 存储 / 驱动）**：左侧「资源管理」折叠菜单集中管理镜像、存储池与驱动包：
  - 支持 Ubuntu、CentOS 9+、Debian、Kali、Arch Linux、Deepin、统信 UOS、原版 Windows ISO（含 Win10/11 UDF 1.02 与 Server 2025）、WinPE ISO、自定义 `.wim`/`.esd`，16 MiB 分片断点续传（超过 1 小时未续传的残留分片自动清理）+ SHA-256 判重；**上传 ISO 时自动预检目标存储池可用空间不少于镜像体积的 2 倍**，避免后续解压空间不足导致失败；Windows/WinPE/CentOS/Arch/Live ISO 解压后自动删除冗余 `.iso` 副本节省一半磁盘空间。
  - 支持在线挂载宿主机额外本地硬盘目录、SMB 共享与 NFS 共享，并自由切换默认上传存储池。
- **多系统部署与无人值守**：
  - **Ubuntu Server**：原版安装（`[Original ISO]`）与 `#cloud-config` Autoinstall（`[Auto]`），支持整盘/LVM/自定义分区、静态 IP / 关闭 IPv6、国内 APT 镜像源、SSH 公钥与首次开机脚本。
  - **CentOS 9 / RHEL 9 / UOS 服务器版**：自动识别 `images/pxeboot/`，支持 HTTP `inst.repo` 原版启动与 Kickstart 无人值守（`[Centos Auto]`）。
  - **Debian / Kali Linux**：导入标准安装 ISO（`netinst` / `DVD-1`）时自动识别版本代号并下载对应官方 Netboot 引导，支持绑定 Preseed 全自动部署（`[Debian Auto]` / `[Kali Auto]`）；Debian Live / Deepin / UOS 桌面版为交互式 NFS 启动。
  - **Arch Linux**：自动支持 `archiso_http_srv` 原版启动与 `script=` 自动安装脚本（**注：Arch ISO 不含离线包，自动装机时目标机需联网访问所选镜像源**）。
  - **Deepin / 统信 UOS（桌面版 Live）**：自动识别 `live/filesystem.squashfs` 并通过内置只读 NFSv3 共享（受 Web IP 白名单控制）启动图形安装器；默认挂载参数为 `nfsopts=nfsvers=3,soft,timeo=100,retrans=3`（约 30 秒超时，用于避免 Live 装完系统重启时在 `networking.service/stop` 卡 6 分钟。注意：**仅影响 NFS Live 模式，不影响任何自动安装方案**；Live 装机期间需保持局域网与存储盘稳定，若存储/网络持续中断超过 30 秒，NFS 读盘将报 I/O 错误）。
  - **Windows**：原版图形安装（`[Windows Original]`，自动认证挂载只读 SMB 并加载驱动）、全自动无人值守（`[Windows Auto]`，支持 4 种计算机命名方式与 15 字符校验、可选恢复分区、静态 IP/禁用 IPv6、自动加域、安装后 PowerShell）、纯 WIM 恢复（`[Windows WIM]`，适合 Easy Sysprep 封装镜像，且通过只读认证共享 `\\<IP>\wim` 暴露可读文件名）。
- **驱动自动分类与两阶段注入**：上传 `.zip`/`.7z` 自动解析 `.inf` 分类（存储/网卡/显卡/其他），WinPE 阶段热加载存储与网卡驱动（合并结果落盘缓存），目标系统阶段通过 `DISM` 离线注入全部分类驱动。
- **安全加固与全链路可观测性**：
  - 支持 BIOS (iPXE) 与 UEFI Secure Boot (GRUB PBKDF2) 统一 PXE 启动密码保护；
  - 支持在「系统与账户设置」在线配置 **HTTP 8000 / SMB 445 / NFS 2049 访问 IP 网段白名单**（2 秒热生效），SMB 强制账号密码认证；
  - Windows 清盘前自动检测 USB 总线防误清；`Unattend.xml` 密码采用 Base64 编码且首次开机自动删除应答文件与脚本；
  - 任务日志抽屉实时追踪 **PXE 引导 → WinPE/Linux 释放 → OOBE/首次开机** 全链路日志，支持 1–365 天日志保留策略。

---

## 测试验证矩阵（PVE 虚拟化环境）

> [!NOTE]
> **测试边界说明**：以下全部引导与装机测试**全程均在 Proxmox VE（PVE）虚拟机环境中完成，具体物理机尚未测试**。不同主板 UEFI 固件、独立网卡/阵列卡驱动或安全启动（Secure Boot）实现存在差异，物理机上线前请务必在目标机型实测一轮。

| 系统 / 镜像类别 | Legacy BIOS（PVE） | UEFI Secure Boot（PVE） | 物理机 | 实测方式与使用提示 |
|---|---|---|---|---|
| **Ubuntu Server** | 已测试（原版 + 自动安装） | 已测试（原版 + 自动安装） | 未测试 | Canonical 官方签名内核直启，免导入 MOK；支持 `minimal` 源与 `#cloud-config` |
| **Windows 10 / 11 / Server** | 已测试（原版 / 自动 / WIM） | 已测试（原版 / 自动 / WIM） | 未测试 | 走 MOK 签名 `ipxe-signed.efi` + 微软签名 `wimboot v2.9.0` + 只读认证 SMB |
| **CentOS Stream 9 / RHEL 9** | 已测试（原版引导） | 已测试（原版引导） | 未测试 | 推荐使用约 1 GB `boot.iso`（自动注入方案镜像源）；若传 `dvd1.iso`（约 16 GB）需保证存储池剩余空间 ≥ 34 GB；支持绑定 Kickstart |
| **统信 UOS Server 25** | 已测试（原版引导） | 已测试（原版引导） | 未测试 | 通过 HTTP `inst.repo`（已放行 `.treeinfo`/`.discinfo`）引导，支持绑定 Kickstart |
| **Debian Live 13（GNOME / KDE）** | 已测试（NFS 交互启动） | 已测试（NFS 交互启动） | 未测试 | 走只读 NFSv3 挂载；如需 Debian Preseed 全自动安装，请导入标准 `netinst` / `DVD-1` ISO |
| **Kali Linux 2026.3** | 已测试（Netboot 引导） | 已测试（Netboot 引导） | 未测试 | 导入标准安装 ISO 自动下载匹配 Netboot，支持 Preseed 全自动安装（需联网） |
| **Arch Linux 2026.11** | 已测试（HTTP 引导） | 已测试（HTTP 引导） | 未测试 | 需目标机联网 `pacstrap`；当前自动脚本 UEFI 写入无签名 `BOOTX64.EFI`，Arch 装完从本地硬盘启动时需注意关 Secure Boot 或自配 `shim` |
| **Deepin 25.3（桌面版 Live）** | 已测试（NFS 交互启动） | 已测试（NFS 交互启动） | 未测试 | 走只读 NFSv3 挂载，支持 `union=overlay` 中文安装界面；不支持自动安装方案绑定 |

> **PVE / UEFI 测试提示**：PVE 新建 UEFI（OVMF + Q35）虚拟机做 PXE 测试时，如非直通场景，建议将「机型 → vIOMMU」保持为 **默认（None）**，避免部分发行版原版 `initrd` 未内置 `virtio_iommu` 驱动导致 PCI 设备延迟探测卡死；Live NFS 已开启约 30 秒 `soft` 超时，避免关机重启卡死在 `networking.service`。

---

## 快速开始

### 1. 克隆仓库并准备环境变量

```bash
git clone https://github.com/ZhouZong97/PxeHub.git
cd PxeHub
cp .env.example .env
```

编辑 `.env`（请务必修改为你的实际服务器 IP、装机网卡、网段与自定义 SMB 密码）：

```dotenv
GENERATOR_PORT=8090
PXE_FILES_PORT=8000
PXE_PUBLIC_URL=http://192.168.1.10:8090
PXE_FILES_URL=http://192.168.1.10:8000
# 留空时 ProxyDHCP 不启动；确认装机网段无其他 ProxyDHCP 后填写宿主机网卡与网段
PXE_INTERFACE=eth0
PXE_SUBNET=192.168.1.0
# 只读 SMB 共享凭据（必填，请修改为强密码）
PXE_SMB_USER=pxe
PXE_SMB_PASSWORD=ChangeMe-StrongSmbPass-2026
```

> `PXE_PUBLIC_URL` 和 `PXE_FILES_URL` 必须是**装机目标客户端**可访问的宿主机局域网 IP，切勿填写 `127.0.0.1`。

### 2. 构建并启动服务

```bash
sudo docker compose up -d --build
```

验证服务健康状态：

```bash
sudo docker compose ps
curl -fsS http://127.0.0.1:8090/healthz
# 预期返回: {"status":"ok","app":"PxeHub","version":"0.0.2"}
curl -fsS http://127.0.0.1:8000/healthz
```

### 3. 获取首次管理员密码并登录

打开浏览器访问 `http://<服务器IP>:8090/platform`：

- 首次启动会自动生成随机管理员密码并写入 `generator/data/initial-password.txt`（默认账号 `admin`）。
- **首次成功登录后，该密码文件及登录页上的首次密码提示都会自动删除**，建议登录后在「系统与账户设置」中修改为自己的强密码。
- 如忘记管理员密码，可在宿主机执行重置命令：

```bash
sudo docker compose exec generator python -m app.store reset-password
```

---

## 使用流程

1. **开启 PXE 服务与访问控制**：进入「部署概览」打开 PXE 服务开关（ProxyDHCP 模式不影响现有路由器分配 IP）并按需开启 PXE 启动密码；在「系统与账户设置」按需配置 HTTP 8000 / SMB 445 / NFS 2049 访问 IP 网段白名单。
2. **扩展存储与上传镜像**：在「资源管理 → 存储管理」按需挂载本地磁盘或 SMB/NFS；随后在「资源管理 → 镜像管理」上传 ISO / WIM / ESD（支持最大 20 GiB 分片断点续传）。
3. **上传驱动与编排方案（可选）**：在「资源管理 → 驱动管理」上传 `.zip`/`.7z` 驱动包；在「自动安装方案 → 新建方案」创建 Linux（Ubuntu / CentOS 9 / Debian / Kali / Arch）或 Windows 无人值守方案，保存后到「启动配置」绑定镜像。
4. **调整 PXE 菜单顺序（可选）**：在「启动配置 → PXE 引导菜单」通过拖拽手柄排序或隐藏不需要展示的项目，点击保存立即生效。
5. **客户端 PXE 启动**：目标主机选择网卡 PXE 启动即可进入引导菜单，在「任务与日志」实时查看部署状态、OOBE 执行日志与系统审计。

---

## 服务端口一览

| 端口 / 协议 | 服务 | 用途 |
|---|---|---|
| `8090/TCP` | `generator` | Web 管理后台、REST API、分片上传、动态引导脚本与安装回调 |
| `8000/TCP` | `files` | Nginx 只读大文件分发（ISO / WIM / WinPE / GRUB HTTP 代理） |
| `445/TCP` | `smb` | 只读 SMB2/3 共享（`[winpe]`、`[wim]`、`[pools]`） |
| `111`, `2049`, `20048` (TCP) | `nfs` | 只读 NFSv3/v4 共享（Deepin / 统信 UOS / Debian Live 根挂载） |
| `67/UDP`, `69/UDP`, `4011/UDP` | `proxydhcp` | dnsmasq ProxyDHCP 与 TFTP 引导服务（host 网络模式） |

---

## 运行单元测试

```bash
docker run --rm -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$(pwd)/generator/tests:/srv/generator/tests:ro" \
  ppp-generator python -m unittest discover -s tests
```

---

## 安全提示

- 仓库仅包含测试用 MOK 公钥引导文件（`pxe/boot/`），**不包含签名私钥**（`.gitignore` 已忽略 `pxe/mok/*.key`、`.env`、`generator/data/` 与 `storage/`）；生产环境建议按 [TECHNICAL.md](TECHNICAL.md) 重新生成并签发自有 MOK 密钥。
- 本项目面向隔离装机网段 / 内网运维环境设计，请勿将 8090/8000/445 端口直接暴露至公网。
- 更多架构与实现细节见 **[TECHNICAL.md](TECHNICAL.md)**。
