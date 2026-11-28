# PxeHub `v0.0.1` — 技术架构与实现细节文档

本文档记录 **PxeHub** 的系统架构、BIOS/UEFI Secure Boot 引导链路、镜像与存储池机制、Windows/Ubuntu 无人值守渲染与回调、安全加固及测试方法。快速部署与使用说明请见 [README.md](README.md)。

---

## 1. 系统架构与容器编排

PxeHub 通过单份 [compose.yaml](compose.yaml) 编排 4 个容器：

```text
[PXE 客户端 (BIOS / UEFI / Secure Boot)]
   │  UDP 67/4011 (ProxyDHCP) + UDP 69 (TFTP)
   ▼
[proxydhcp] dnsmasq (host 网络，轮询 /control/pxe-control 启停)
   │  BIOS: undionly.kpxe ──▶ iPXE
   │  UEFI: shimx64.efi ──▶ grubx64.efi (HTTPS/HTTP via nginx)
   ▼
[files] Nginx (:8000) ◀── 反代 /boot/grub/ 与 /boot/win/ + 只读静态文件 (/files/, /bootfiles/)
   │
   ▼
[generator] FastAPI + Vue 3 (:8090) ──▶ SQLite (WAL) + 每日在线备份 + 驱动/镜像处理
   │
   ▼
[smb] Samba 4 (:445) ──▶ 只读 SMB2/3 ([winpe], [wim], [pools]) 供原版 Windows Setup & 微 PE 使用
```

### 后端代码模块布局（`generator/app/`）

| 文件 | 职责 |
|---|---|
| `version.py` | 统一应用名 `PxeHub` 与版本号 `0.0.1` |
| `store.py` | SQLite (WAL) 连接、Argon2 密码、Fernet 加密（`seal_plan`/`seal_blob`）、会话与每日在线备份 `backup_db()` |
| `main.py` | FastAPI 入口、管理员登录/会话中间件、方案 CRUD、`/api/plans/editor` 规则下发、`/healthz` |
| `renderers.py` | Ubuntu `#cloud-config` 与 Windows `Unattend.xml` / `post-install.ps1` 渲染、259 字符与 15 字符校验、`PLAN_RULES` |
| `platform.py` | 镜像上传/分片续传/UDF 提取、驱动包分类与 WIM 打包、iPXE/GRUB 菜单生成、WinPE 部署脚本与回调 |
| `platform_storage.py` | 存储池管理路由（本地目录 / SMB / NFS 挂载、切换默认池、卸载） |
| `platform_tasks.py` | 部署任务列表、日志查询、失败重试、审计日志与日志保留策略 |
| `windows_catalog.py` | Windows 客户端/服务器版本目录与 GVLK 映射 |

---

## 2. 引导链路与固件隔离

### Legacy BIOS 引导链
1. `dnsmasq` 识别 BIOS 客户端（arch `0`），通过 TFTP 下发 `undionly.kpxe`。
2. `undionly.kpxe` 链式加载 `GET /boot/start.ipxe?mac=...&platform=pcbios`。
3. 展示首屏（默认 10 秒倒计时启动本地硬盘）；进入部署菜单时按需校验 PXE 密码（HMAC 签名票据绑定 MAC，10 分钟有效），加载 `GET /boot/menu.ipxe`。

### UEFI & UEFI Secure Boot 引导链
1. `dnsmasq` 识别 x64 UEFI 客户端（arch `7`/`9`），通过 TFTP 下发微软签名 `shimx64.efi`，由其验证并加载 Ubuntu Canonical 签名 `grubx64.efi`。
2. GRUB 通过 Nginx `:8000` 代理访问 `GET /boot/grub/{mac}/menu.cfg`（Nginx 层设置 `keepalive_timeout 0` 并输出标准大小写 `Content-Length:`，规避 GRUB 2.14 HTTP 阻塞问题）。
3. **Ubuntu 项**：直接通过 GRUB HTTP 加载 Canonical 签名 `vmlinuz` + `initrd`，全程无需导入任何自定义密钥。
4. **Windows 项**：
   - 将目标菜单项持久化到 SQLite `pxe_pending_targets` 表（TTL 180s），随后链式加载 MOK 签名的 `ipxe-signed.efi`。
   - 若设备尚未注册 PxeHub MOK，`shim` 会触发进入免 U 盘网络注册内核（`mok-vmlinuz` + `mok-enroll.initrd`），自动提交 `ppp-mok.der` 并重启进入 `mmx64.efi` 蓝屏确认一次即可永久信任。
   - `ipxe-signed.efi` 启动后直接读取 `pxe_pending_targets` 跳过重复菜单，使用微软双签 `wimboot v2.9.0` 高速 HTTP 挂载 `boot.wim`、`BCD`、`boot.sdi` 及动态注入脚本。

### BIOS / UEFI 固件隔离与菜单编排
- **固件隔离**：`[Original ISO]`、`[Windows Original]`、`[WinPE]` 双固件均可见；`[Auto]`、`[Windows Auto]`、`[Windows WIM]` 严格按 `firmware` 字段隔离显示。
- **菜单编排**：`pxe_settings` 表中 `pxe_menu_config` 保存 JSON `{"order": [...], "hidden": [...]}`，统一作用于 `menu()`（iPXE）与 `grub_menu()`（GRUB）；GRUB 始终保持 `Boot local hard disk` 为 `default=0`。

---

## 3. 镜像上传、零冗余存储与多存储池

### 20 GiB 分片断点续传
- 上限 `MAX_IMAGE_BYTES = 20 * 1024**3`，分片大小 `CHUNK_UPLOAD_SIZE = 16 MiB`。
- 接口：
  1. `POST /api/platform/images/uploads/init`：按 `pool_id:filename:total_size:last_modified` 计算确定性 `upload_id`，返回服务器上已有字节偏移 `offset`。
  2. `PUT /api/platform/images/uploads/{upload_id}`：校验 `X-Upload-Offset` 一致性后追加写入，前端单片失败自动重试 3 次。
  3. `POST /api/platform/images/uploads/{upload_id}/complete`：计算 SHA-256，若已存在则直接复用并返回 `deduplicated: true`。

### 零冗余存储与 UDF 兼容
- **Ubuntu ISO**：保留 `images/<sha>.iso` 供内核 `url=...iso` 挂载，同时通过 `xorriso` 提取 `vmlinuz`、`initrd`、`install-sources.yaml` 至 `linux/<sha>/`。
- **Windows 原版 ISO / WinPE ISO**：
  - 上传临时文件保留原始后缀（`.upload.iso`），使用 `7z` 解析目录并在未匹配 WinPE 文件时自动回退 `-tudf` 兼容 Win10/11 UDF 1.02 镜像。
  - 直接从临时文件解压至 `winpe/<sha>/iso/`，将 `boot.wim`、`boot.sdi`、`BCD`、`install.wim/esd` **硬链接**至 `winpe/<sha>/` 根目录，随后自动删除临时 `.iso`，磁盘占用减半。
- **只读 WIM 共享**：`_sync_wim_share()` 自动在 `wim-share/` 维护指向各存储池内 `.wim`/`.esd` 的可读文件名软链，通过 Samba `[wim]` 共享暴露。

### 多存储池挂载
- `generator` 容器以 `rshared` 挂载 `./storage:/data/platform/pools`，`files` 与 `smb` 容器以 `ro,rslave` 挂载，实现宿主机额外本地目录（`mount --bind`）、SMB（`mount.cifs`）与 NFS（`mount.nfs`）在线挂载后三容器同步可见。

---

## 4. Windows 部署与无人值守细节

### 原版图形安装（`[Windows Original]`）
- `orig-setup/{id}.cmd` 依次执行：加载 `X:\drivers` 存储/网卡驱动 → `wpeinit.exe` 初始化网络与 SMB 客户端 → `net use Z:` 挂载对应存储池共享 → 直接调用 `Z:\...\iso\sources\setup.exe /unattend:X:\Windows\System32\drv.xml`（规避 Windows Server 2025 Build 26100 根目录 `setup.exe` 触发 `setupprep.exe` 闪退重启问题）并持续轮询等待安装进程退出。

### 全自动 WIM 部署（`[Windows Auto]` / `[Windows WIM]`）
1. **WinPE 驱动加载**：`wimboot` 注入 `winpe-drv.pak`（仅含存储与网卡驱动），启动后 `dism` 展开并 `drvload` 热加载。
2. **USB 盘防误清**：在 `diskpart` 清盘前，先通过 `diskpart detail disk` + `findstr /i /r /c:": *USB$"` 检查目标盘总线类型，若为 USB 立即跳转 `:usb_abort` 中止。
3. **分区与释放**：按 UEFI/GPT 或 BIOS/MBR 分区（`recovery_mb=0` 默认不创建恢复分区），通过 `pppfetch.exe` HTTP 下载 WIM（内置 3 次重试），`dism /Apply-Image` 释放，离线注入全部匹配的目标驱动，`bcdboot` 写引导。
4. **Unattend.xml 加固与 259 字符约束**：
   - 计算机名支持 4 种模式：`manual`（≤15 字符）、`pure_random`（12 位字母开头）、`random`（前缀 ≤9 + 6 位随机）、`time`（前缀 ≤3 + `MMDDHHMMSS` + 2 位随机），动态在部署时生成并写回 `pxe_tasks.computer_name`。
   - 密码按微软规范使用 UTF-16LE 拼接后缀后 Base64 编码（`<PlainText>false</PlainText>`）。
   - 静态 IPv4、禁用 IPv6 与自定义 PowerShell 统一输出至 `C:\Windows\Setup\Scripts\post-install.ps1`，确保 `Unattend.xml` 中所有 `<FirstLogonCommands><CommandLine>` 严格 `≤ 259` 字符（保存前同步预渲染校验）。
5. **OOBE 全链路日志与自清理**：`post-install.ps1` 通过 `curl.exe` 向 `/boot/log/{task_id}/{expires}/{token}` 上报 `oobe_first_logon_start`、`network_configured`、`custom_ps_ok/failed`、`unattend_cleaned`，并在末尾自动删除 `C:\Windows\Panther\Unattend.xml` 与自身脚本。

---

## 5. 数据安全、备份与测试

### 安全与持久化
- **SQLite WAL 模式**：所有连接自动启用 `PRAGMA journal_mode=WAL` 与 `busy_timeout=5000`。
- **加密存储**：`secret.key`（权限 `0600`）保存 Fernet 密钥，用于加密 `plans.data` / `versions.data` / `pxe_profiles.plan_data` 中的敏感密码、SMB/NFS 存储池密码以及 `versions.output` / `pxe_profiles.output` 渲染快照。
- **每日自动在线备份**：`store.backup_db(keep=7)` 使用 SQLite 官方 `backup()` API 在线导出至 `generator/data/backups/generator-YYYYMMDD.sqlite3`（权限 `0600`），默认保留最近 7 份。
- **首次管理员密码**：写入 `generator/data/initial-password.txt`（权限 `0600`），首次成功登录后自动删除文件并隐藏登录页提示。

### 自动化测试套件（50 项）
- `generator/tests/test_renderers.py`：Ubuntu Autoinstall Schema 校验、Windows XML 渲染/分区/密码 Base64/命名校验。
- `generator/tests/test_platform.py`：镜像导入与联动删除、驱动包自动分类与多包合并、iPXE/GRUB 菜单与固件隔离、WIM 部署链路与任务回调。
- `generator/tests/test_artifacts_lint.py`：批处理括号配对/CRLF/禁止管道+`goto`/USB 防护静态检查、全矩阵 XML 259 字符与 Base64 密码校验、Blob 加密/备份/持久化 UEFI 目标、20 GiB 分片断点续传与判重、PXE 菜单排序与隐藏测试。

运行全部测试：

```bash
docker run --rm -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$(pwd)/generator/tests:/srv/generator/tests:ro" \
  ppp-generator python -m unittest discover -s tests -v
```
