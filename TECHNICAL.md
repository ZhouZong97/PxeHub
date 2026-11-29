# PxeHub `v0.0.2` — 技术架构与实现细节文档

本文档记录 **PxeHub** 的系统架构、Legacy BIOS 与 UEFI Secure Boot 引导链路、多发行版 Linux 镜像适配与 NFS/Netboot 机制、无人值守配置渲染与回调、安全加固及自动化测试体系。快速部署与验证矩阵请见 [README.md](README.md)。

---

## 1. 技术栈与容器编排

### 技术栈

| 层级 | 技术选型 | 说明 |
|---|---|---|
| **前端控制台** | Vue 3 · Vite 6 · Arco Design Vue · ECharts 5 | 单页应用，内置白天/黑夜液态玻璃主题、网卡实时流量折线图、原生拖拽排序 |
| **后端服务** | Python 3.12 · FastAPI · Uvicorn · Pydantic v2 | REST API、20 GiB 分片断点续传、动态 iPXE/GRUB 引导脚本与无人值守配置渲染 |
| **持久化与安全** | SQLite (WAL 模式) · Argon2 · Cryptography (Fernet) | 管理员认证、方案密码与快照加密存储、每日自动在线备份、系统审计日志 |
| **网络引导层** | dnsmasq (ProxyDHCP/TFTP) · iPXE · shimx64 · GRUB 2 · wimboot v2.9.0 | 不接管现有局域网 DHCP；支持 BIOS/UEFI 双栈、UEFI Secure Boot 与免 U 盘 MOK 注册 |
| **文件与共享层** | Nginx 1.27 · Samba 4 (SMB2/3) · NFS-Ganesha (NFSv3/v4) · 7-Zip · xorriso · wimlib · sbsigntool | HTTP Range 大文件分发、只读 WIM/ISO 共享、Deepin/UOS/Debian Live 只读 NFS 根挂载、MOK 内核自动签名 |
| **WinPE 工具** | MinGW-w64 自编译 `pppfetch.exe` | 轻量原生 WinPE HTTP 客户端，负责下载 WIM/驱动/脚本与状态日志回传 |
| **部署方式** | Docker Compose（5 容器） | `generator`、`files`、`smb`、`nfs`、`proxydhcp` 一键构建与启停 |

### 系统架构与容器编排

PxeHub 通过单份 [compose.yaml](compose.yaml) 编排 **5 个容器**：

```text
[PXE 客户端 (Legacy BIOS / UEFI / UEFI Secure Boot)]
   │  UDP 67/4011 (ProxyDHCP) + UDP 69 (TFTP)
   ▼
[proxydhcp] dnsmasq (host 网络，轮询 /control/pxe-control 启停)
   │  BIOS: undionly.kpxe ──▶ iPXE
   │  UEFI: shimx64.efi ──▶ grubx64.efi (HTTP via nginx)
   ▼
[files] Nginx (:8000) ◀── IP 白名单校验 + /files/ /bootfiles/ 静态分发 + 反代 /boot/grub/ /boot/win/
   │
   ├──▶ [generator] FastAPI + Vue 3 (:8090) ──▶ SQLite (WAL) + 每日备份 + MOK 签名 + 镜像/驱动处理
   │
[smb] Samba 4 (:445) ◀── 强制账号密码 + IP 白名单，只读共享 ([winpe], [wim], [pools])
   │
[nfs] NFS-Ganesha 6.5 (host 网络，:111/:2049/:20048 TCP) ◀── 动态导出 /export/linux 与 /export/pools/* + IP 白名单
```

### 后端代码模块布局（`generator/app/`）

| 文件 | 职责 |
|---|---|
| `version.py` | 统一应用名 `PxeHub` 与版本号 `0.0.2` |
| `store.py` | SQLite (WAL) 连接、Argon2 密码、Fernet 加密（`seal_plan`/`seal_blob`）、会话与每日在线备份 `backup_db()` |
| `main.py` | FastAPI 入口、管理员认证与会话中间件、Linux/Windows 方案 CRUD、`/api/plans/editor` 规则下发、`/healthz` |
| `renderers.py` | Ubuntu `#cloud-config`、CentOS 9/UOS Server Kickstart、Debian/Kali Preseed、Arch 自动脚本、Windows `Unattend.xml` / `post-install.ps1` 渲染与校验 |
| `platform.py` | 分片上传与 1h 残留清理、多发行版 ISO 解包与 `sbsign` MOK 签名、Netboot 拉取、白名单三端同步、iPXE/GRUB 菜单生成、WinPE 脚本与全链路回调 |
| `platform_storage.py` | 存储池管理路由（宿主机额外本地目录 / SMB / NFS 挂载、路径校验、默认池切换、卸载） |
| `platform_tasks.py` | 部署任务列表、阶段日志查询、系统审计日志与过期日志保留策略 |
| `windows_catalog.py` | Windows 客户端/服务器版本目录与 GVLK 密钥映射 |

---

## 2. 引导链路、Secure Boot MOK 与多系统参数

### Legacy BIOS 引导链
1. `dnsmasq` 识别 BIOS 客户端（arch `0`），通过 TFTP 下发 `undionly.kpxe`。
2. `undionly.kpxe` 链式加载 `GET /boot/start.ipxe?mac=...&platform=pcbios`。
3. 展示首屏（默认 10 秒倒计时启动本地硬盘）；进入部署菜单时按需校验 PXE 启动密码（Argon2id 校验 + HMAC 签名票据绑定 MAC，10 分钟有效），加载 `GET /boot/menu.ipxe`。

### UEFI & UEFI Secure Boot 引导链
1. `dnsmasq` 识别 x64 UEFI 客户端（arch `7`/`9`），通过 TFTP 下发微软签名 `shimx64.efi`，由其验证并加载 Ubuntu Canonical 签名 `grubx64.efi`。
2. GRUB 通过 Nginx `:8000` 代理访问 `GET /boot/grub/{mac}/menu.cfg`（Nginx 设置 `keepalive_timeout 0` 并输出完整 `Content-Length`，规避 GRUB 2.14 HTTP 阻塞）。
3. **PXE 启动密码（UEFI）**：管理员设置密码时同步生成 PBKDF2-SHA512 哈希（`pxe_auth.grub_hash`），写入 GRUB `superusers` / `password_pbkdf2` 保护菜单项，同时保留本地硬盘 `--unrestricted` 引导。
4. **Ubuntu 项**：直接由 GRUB 加载 Canonical 官方签名 `vmlinuz` + `initrd`，全程无需导入 MOK。
5. **非 Ubuntu Linux 项（CentOS 9 / UOS Server / Debian / Kali / Arch / Deepin）**：
   - `generator` 首次启动调用 `_ensure_mok_assets()`，若 `/data/mok/ppp-mok.key` 不存在则自动生成本机专属 2048 位 MOK 私钥（`0600`）与 X.509 证书，使用 `sbsign` 从 `/bootfiles-src/ipxe.efi` 签出 `/data/platform/mok/ipxe-signed.efi`，并将新 `ppp-mok.der` 热替换进 `/data/platform/mok/mok-enroll.initrd`（仅私钥保留在 `/data/mok/`，不进入 `/data/platform/`、`files`、`smb` 或 `nfs` 容器）。
   - 镜像导入阶段由 `generator` 使用 `/data/mok/ppp-mok.key` 为非 Ubuntu Linux `vmlinuz` 附加 MOK 签名；GRUB 菜单通过 `if linux ...; then ... else ... fi` 实现**免 U 盘 MOK 自动兜底**，未注册设备自动从 `/files/mok/mok-enroll.initrd` 拉起一次性导入并重启进入 `mmx64.efi` 确认（默认确认密码 `12345678`）。
6. **Windows 项**：
   - 将目标菜单项持久化到 SQLite `pxe_pending_targets`（TTL 180s），随后链式加载签名 `/files/mok/ipxe-signed.efi`（未注册 MOK 时同样自动触发上述免 U 盘注册流程）。
   - `ipxe-signed.efi` 启动后跳过重复菜单，使用微软签名 `wimboot v2.9.0` 高速 HTTP 挂载 `boot.wim`、`BCD`、`boot.sdi` 及动态注入脚本。

### 多发行版引导细节
- **Anaconda（CentOS 9+ / 统信 UOS Server 25）**：Nginx `:8000` 规则使用 `location ~ /\.(?!(?:treeinfo|discinfo)$) { return 404; }`，放行盘片元数据 `.treeinfo`/`.discinfo` 供 `inst.repo=` 读取，同时继续屏蔽 `.access` 等敏感隐藏目录。
- **Arch Linux**：内核参数附加 `net.ifnames=0 BOOTIF=01-<mac>`，避免 `hooks/archiso_pxe_common` 在 `ipconfig` 阶段因 `udev` 将 `eth0` 重命名为 `ens*` 而触发 `SIOCGIFFLAGS: No such device` 死循环。
- **Debian / Kali Netboot**：附加 `interface=auto ip=dhcp ---`，跳过多网卡交互选择。
- **Live NFS（Debian Live / Deepin / UOS Desktop）**：
  - `nfs` 容器运行 `nfs-ganesha`（`network_mode: host` 保留真实客户端 IP，添加 `CAP_DAC_READ_SEARCH` 支持 `open_by_handle_at`，`Enable_UDP = false` 仅走 TCP，`SecType = sys, none` 且 `PrivilegedPort = false` 适配 `klibc nfsmount` 非特权端口）。
  - 由于 NFSv3 `FSAL VFS` 不跨文件系统挂载点，[nfs/entrypoint.sh](nfs/entrypoint.sh) 每 2 秒扫描 `/proc/mounts` 自动为每个 `/export/pools/*` 子挂载点动态生成独立 `EXPORT` 并 `SIGHUP` 热重载。
  - 启动参数遵循 Debian `live-boot`（`9990-mount-nfs.sh`）规范使用独立 `nfsroot=<host>:<dir>` 与 `nfsopts=nfsvers=3,soft,timeo=100,retrans=3`（Deepin/UOS 额外附加 `union=overlay locales=zh_CN.UTF-8`），将 Live 装完关机重启卡死超时从 6 分钟降至约 30 秒。

### BIOS / UEFI 固件隔离与菜单编排
- **固件隔离**：原版/Live/Netboot 镜像项与 `[Windows Original]`、`[WinPE]` 双固件可见；自动化配置（`[Auto]`、`[Centos Auto]`、`[Debian Auto]`、`[Kali Auto]`、`[Arch Auto]`、`[Windows Auto]`、`[Windows WIM]`）严格按 `firmware` 隔离显示。
- **菜单编排**：`pxe_settings.pxe_menu_config` 保存 JSON `{"order": [...], "hidden": [...]}`，统一作用于 BIOS (iPXE) 与 UEFI (GRUB)；GRUB 始终保持 `Boot local hard disk` 为 `default=0`。

---

## 3. 镜像上传、解包适配与多存储池

### 20 GiB 分片断点续传与清理
- 上限 `MAX_IMAGE_BYTES = 20 * 1024**3`，分片大小 `CHUNK_UPLOAD_SIZE = 16 MiB`。
- 服务端每小时以及初始化时清理修改时间超过 **1 小时**（`3600s`）的残留 `.chunk-*` 临时分片，避免占用大存储空间。
- 对需全量解包的 ISO，`_extract_full_iso()` 先对比压缩包大小与目标存储池 `df` 可用空间，空间不足时直接返回明确空间错误，并在 `7z` 失败时透出具体诊断信息；同时 `init_chunk_upload()` 与 `import_image_raw()` 在上传 `.iso` 前预检目标存储池剩余空间不少于 `2 × total_size`（断点续传会扣除已上传偏移量）。

### 多系统导入与零冗余处理
- **Ubuntu ISO**：保留 `images/<sha>.iso` 供 `url=...iso` 挂载，`xorriso` 提取 `vmlinuz`、`initrd`、`install-sources.yaml`。
- **CentOS 9+ / UOS Server / Arch / Live ISO**：通过 `7z`（支持 `-tudf` 回退）解包至 `linux/<sha>/iso/`，硬链接或拷贝内核与 initrd，随后自动删除上传暂存 `.iso`；对非 Ubuntu 内核执行 `sbsign` MOK 签名。
- **Debian / Kali 标准安装 ISO**：识别 `install.amd/` 与 `.disk/info` 版本代号后，自动从清华 TUNA / 官方源下载匹配 Netboot `vmlinuz` + `initrd.gz` 并签名（无需保留完整安装 ISO）。
- **Windows 原版 ISO / WinPE ISO**：解包至 `winpe/<sha>/iso/` 并硬链接核心引导文件，删除冗余 `.iso`；`wim-share/` 同步对外只读共享可读 WIM 文件名。

### 多存储池挂载与安全边界
- `generator` 以 `rshared` 挂载 `./storage:/data/platform/pools`，`files`、`smb` 与 `nfs` 以 `ro,rslave` 挂载。
- 新增本地存储池强制经过 `Path.resolve()`，拒绝软链逃逸或挂载 `/opt/ppp` 自身源码/数据目录。

---

## 4. Linux 与 Windows 无人值守部署

### 多发行版 Linux 无人值守（均带安装阶段与首次开机回调）
- **Ubuntu Server**：渲染 `#cloud-config` 并用 `autoinstall-schema.json` 校验，支持磁盘序列号/路径匹配、LVM/自定义分区、静态 IP / 关闭 IPv6、`minimal` 源与首次启动命令。
- **CentOS 9 / RHEL 9 / UOS Server**：渲染 Kickstart（`/boot/ks/.../ks.cfg`），支持 `zerombr`/`clearpart`/`ignoredisk`、LVM/自定义 XFS 分区、静态网络与 `systemd` 首次开机单元；服务 `boot.iso`（无本地 `repodata/repomd.xml`）时自动按方案镜像源注入 `url --url=` 与 `AppStream` 仓库。
- **Debian / Kali**：渲染 `d-i` Preseed（`/boot/preseed/.../preseed.cfg`），按镜像源协议动态写入 `mirror/https/*` 或 `mirror/http/*`（Kali 固定 `kali-rolling`），支持静态网络、SSH 公钥与装后脚本。
- **Arch Linux**：渲染自包含 `bash` 部署脚本（`/boot/arch/.../install.sh`），停止 `reflector.service` 后写入指定源，`sgdisk`/`sfdisk` 分区并执行 `pacstrap`、`genfstab`、`grub-install` 与 `systemd` 首次开机服务。

### Windows 无人值守与原版图形安装
- **原版图形安装（`[Windows Original]`）**：`orig-setup/{id}.cmd` 热加载驱动后认证挂载只读 SMB `\\<host>\<share>` 并调用 `sources\setup.exe /unattend:X:\Windows\System32\drv.xml`（兼容 Win10/11 与 Server 2025）。
- **全自动 WIM 部署（`[Windows Auto]` / `[Windows WIM]`）**：
  - WinPE 阶段仅打包缓存存储/网卡驱动包（`winpe-drv.pak`）；清盘前通过 `diskpart detail disk` 检测并拒清 USB 总线磁盘。
  - `pppfetch.exe` HTTP 流式拉取 WIM（3 次重试），`dism` 释放后离线注入全部匹配驱动，`bcdboot` 修复引导。
  - `Unattend.xml` 强制校验计算机名 `≤15` 字符、4 种命名模式、Base64 UTF-16LE 密码与 `<CommandLine>` `≤259` 字符限制；静态网络、禁用 IPv6 与自定义 PowerShell 写入 `post-install.ps1`，首次登录后上报日志并自删除 `Unattend.xml` 与自身脚本。

---

## 5. 访问控制、数据安全与自动化测试

### 统一 IP 白名单与凭据保护
- Web 端「系统与账户设置 → 文件与共享 IP 网段白名单」统一写入并同步生效至三端：
  - Nginx `:8000`：`allow.inc`
  - Samba `:445`：`hosts allow`（并强制 `PXE_SMB_USER` / `PXE_SMB_PASSWORD` 认证）
  - NFS-Ganesha `:2049`：`nfs-allow.conf`（2 秒热重载）
- SQLite 启用 `WAL` + `busy_timeout=5000`，Fernet (`secret.key` `0600`) 加密方案与存储凭据，每日在线导出保留 7 天备份至 `generator/data/backups/`。
- 仓库 [`.gitignore`](.gitignore) 明确排除 `.env`、`generator/data/`、`storage/` 与 `pxe/mok/*.key`，MOK 签名私钥不会进入版本库或下载容器。

### 自动化测试套件（57 项）
- `generator/tests/test_renderers.py`：Ubuntu Autoinstall Schema、CentOS 9 Kickstart、Debian/Kali Preseed（含 HTTPS 与 `kali-rolling`）、Arch 脚本、Windows XML/分区/Base64 密码与命名校验。
- `generator/tests/test_platform.py`：多发行版与 WinPE/Windows 镜像导入识别与联动删除、MOK 签名与 GRUB 免 U 盘兜底菜单、三端白名单同步与 1h 残留清理、外部存储池、驱动分类与合并、`iPXE`/`GRUB`/`Kickstart` 脚本与回调校验。
- `generator/tests/test_artifacts_lint.py`：版本号与 `/healthz` 检查、批处理规范/USB 防护静态检查、XML 259 字符合规矩阵、加密存储/备份/分片续传与 PXE 菜单排序隐藏测试。

运行全部测试：

```bash
docker run --rm -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$(pwd)/generator/tests:/srv/generator/tests:ro" \
  ppp-generator python -m unittest discover -s tests -v
```
