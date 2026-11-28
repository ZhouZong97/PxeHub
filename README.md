# PxeHub

> **Version**: `v0.0.1` · **License**: [MIT](LICENSE) · **Deploy**: Docker Compose

**PxeHub** 是一套开箱即用的自建 PXE 网络装机与无人值守自动化部署平台。通过单份 `docker-compose` 编排 Web 控制台、高速 HTTP 文件服务、只读 SMB 共享与 ProxyDHCP/TFTP 服务，完整支持 **Legacy BIOS** 与 **UEFI Secure Boot（安全启动）** 下的 Ubuntu Server、Windows 10/11/Server 原版交互安装、全自动无人值守部署与自定义 WIM/ESD 一键恢复。

> [!IMPORTANT]
> **声明**：本项目由 **ChatGPT** 与 **Gemini** 协作开发，当前版本为 `v0.0.1`。PXE 自动化装机涉及磁盘清盘与网络引导，**投入生产环境前请务必在隔离测试网段充分测试验证！**

> 深入的系统架构、引导链路、协议实现、安全设计与排障指南请查阅技术文档：**[TECHNICAL.md](TECHNICAL.md)**。

---

## 技术栈

| 层级 | 技术选型 | 说明 |
|---|---|---|
| **前端控制台** | Vue 3 · Vite 6 · Arco Design Vue · ECharts 5 | 单页应用，内置白天/黑夜液态玻璃主题、网卡实时流量折线图、原生拖拽排序 |
| **后端服务** | Python 3.12 · FastAPI · Uvicorn · Pydantic v2 | REST API、20 GiB 分片断点续传、动态 iPXE/GRUB 引导脚本与无人值守配置渲染 |
| **持久化与安全** | SQLite (WAL 模式) · Argon2 · Cryptography (Fernet) | 管理员认证、方案密码与快照加密存储、每日自动在线备份、系统审计日志 |
| **网络引导层** | dnsmasq (ProxyDHCP/TFTP) · iPXE · shimx64 · GRUB 2 · wimboot v2.9.0 | 不接管现有局域网 DHCP；支持 BIOS/UEFI 双栈、UEFI Secure Boot 与免 U 盘 MOK 注册 |
| **文件与共享层** | Nginx 1.27 · Samba 4 (SMB2/3) · 7-Zip · xorriso · wimlib | HTTP Range 大文件分发、只读 WIM/ISO 共享、UDF ISO 提取、驱动包 WIM 打包 |
| **WinPE 工具** | MinGW-w64 自编译 `pppfetch.exe` | 轻量原生 WinPE HTTP 客户端，负责下载 WIM/驱动/脚本与状态日志回传 |
| **部署方式** | Docker Compose（4 容器） | `generator`、`files`、`smb`、`proxydhcp` 一键构建与启停 |

---

## 核心功能

- **BIOS / UEFI 双栈 + Secure Boot 安全启动**：
  - Legacy BIOS 走 `undionly.kpxe` → iPXE 菜单；
  - UEFI Secure Boot 走微软签名 `shimx64.efi` → Ubuntu 官方签名 `grubx64.efi`；Ubuntu 零配置直启，Windows 通过 MOK 签名 `ipxe-signed.efi` + 微软签名 `wimboot v2.9.0` 高速 HTTP 挂载（支持免 U 盘网络一次性 MOK 注册）。
  - 自动执行 **BIOS / UEFI 固件隔离**，防止在 UEFI 设备误选 BIOS 分区方案。
- **PXE 引导菜单拖拽编排**：左侧独立「PXE 引导菜单」页面，支持按住拖拽手柄自由排序、开关显示/隐藏任意菜单项，同时作用于 BIOS (iPXE) 与 UEFI (GRUB)。
- **镜像管理 & 20 GiB 分片断点续传**：
  - 支持 Ubuntu Server ISO、原版 Windows ISO（含 Win10/11 UDF 1.02 与 Server 2025）、WinPE ISO、自定义 `.wim`/`.esd`。
  - 16 MiB 分片上传 + 自动重试 + 断网续传 + SHA-256 判重；Windows/WinPE ISO 解压后自动删除冗余 `.iso` 副本节省一半磁盘空间。
- **多存储池扩容**：支持在 Web 端在线挂载宿主机额外本地硬盘目录、SMB 共享与 NFS 共享，并自由切换默认上传存储池。
- **Ubuntu & Windows 全自动部署**：
  - **Ubuntu Server**：原版安装（`[Original ISO]`）与 `#cloud-config` Autoinstall 全自动安装（`[Auto]`），支持整盘/LVM/自定义分区、静态 IP / 关闭 IPv6、国内 APT 镜像源、SSH 公钥与首次开机脚本。
  - **Windows**：原版图形安装（`[Windows Original]`，自动挂载只读 SMB 并加载驱动）、全自动无人值守（`[Windows Auto]`，支持 4 种计算机命名方式与 15 字符校验、可选恢复分区、静态 IP/禁用 IPv6、自动加域、安装后 PowerShell）、纯 WIM 恢复（`[Windows WIM]`，适合 Easy Sysprep 封装镜像，且通过 `\\<IP>\wim` 暴露可读文件名共享）。
- **驱动自动分类与两阶段注入**：上传 `.zip`/`.7z` 自动解析 `.inf` 分类（存储/网卡/显卡/其他），WinPE 阶段热加载存储与网卡驱动，目标系统阶段通过 `DISM` 离线注入全部分类驱动。
- **安全加固与全链路可观测性**：
  - Windows 清盘前自动检测 USB 总线防误清；`Unattend.xml` 密码采用 Base64 编码且首次开机自动删除应答文件与脚本；
  - 任务日志抽屉实时追踪 **PXE 引导 → WinPE 释放 → OOBE 首次开机** 全链路日志，支持 1–365 天日志保留策略。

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
# UEFI Secure Boot MOK 一次性注册密码
MOK_ENROLL_PASSWORD=12345678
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
# 预期返回: {"status":"ok","app":"PxeHub","version":"0.0.1"}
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

1. **开启 PXE 服务**：进入「部署概览」，打开 PXE 服务开关（ProxyDHCP 模式不影响现有路由器分配 IP）；按需开启或关闭 PXE 启动密码保护。
2. **扩展存储与上传镜像**：如需额外空间，先在「存储管理」挂载本地磁盘或 SMB/NFS；随后在「镜像管理」上传 ISO / WIM / ESD（支持最大 20 GiB 分片断点续传）。
3. **上传驱动与编排方案（可选）**：在「驱动管理」上传 `.zip`/`.7z` 驱动包；在「自动安装方案」创建 Ubuntu 或 Windows 无人值守方案，保存后到「启动配置」绑定镜像。
4. **调整 PXE 菜单顺序（可选）**：在「PXE 引导菜单」通过拖拽手柄排序或隐藏不需要展示的项目，点击保存立即生效。
5. **客户端 PXE 启动**：目标主机选择网卡 PXE 启动即可进入引导菜单，在「任务与日志」实时查看部署状态、OOBE 执行日志与系统审计。

---

## 服务端口一览

| 端口 / 协议 | 服务 | 用途 |
|---|---|---|
| `8090/TCP` | `generator` | Web 管理后台、REST API、分片上传、动态引导脚本与安装回调 |
| `8000/TCP` | `files` | Nginx 只读大文件分发（ISO / WIM / WinPE / GRUB HTTP 代理） |
| `445/TCP` | `smb` | 只读 SMB2/3 共享（`[winpe]`、`[wim]`、`[pools]`） |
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

- 仓库内置了 `pxe/boot/` 预签名引导文件以便开箱即用（不包含任何签名私钥）；生产环境如对 Secure Boot 信任链有严格要求，建议按 [TECHNICAL.md](TECHNICAL.md) 重新生成并签发自有 MOK 密钥。
- 本项目面向隔离装机网段 / 内网运维环境设计，请勿将 8090/8000/445 端口直接暴露至公网。
- 更多架构与实现细节见 **[TECHNICAL.md](TECHNICAL.md)**。
