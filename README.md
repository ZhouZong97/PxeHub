# PxeHub

> **Version**: `v0.0.2` · **License**: [MIT](LICENSE) · **Deploy**: Docker Compose

**PxeHub** 是一套开箱即用的自建 PXE 网络装机与无人值守自动化部署平台，通过 Docker Compose 编排 Web 控制台、HTTP 文件分发、只读 SMB/NFS 共享与 ProxyDHCP/TFTP，完整支持 **Legacy BIOS** 与 **UEFI Secure Boot（安全启动）**。

> [!IMPORTANT]
> **声明**：本项目由 **ChatGPT** 与 **Gemini** 协作开发，当前版本为 `v0.0.2`。PXE 自动化装机涉及磁盘清盘与网络引导，**投入生产环境前请务必在隔离测试网段充分测试验证！**

> 技术栈、引导链路、协议实现与安全细节请查阅 **[TECHNICAL.md](TECHNICAL.md)**。

---

## 核心功能

- **BIOS / UEFI 双栈 + Secure Boot 安全启动**：支持 `undionly.kpxe`（BIOS）与 `shimx64 → grubx64`（UEFI Secure Boot），自带固件隔离；Ubuntu 官方签名直启，Windows 与非 Ubuntu Linux 支持 MOK 签名及免 U 盘注册。
- **多系统原版引导与无人值守**：覆盖 Ubuntu、CentOS 9+ / 统信 UOS Server、Debian、Kali、Arch Linux、Deepin、统信 UOS 桌面版及 Windows 10/11/Server / 自定义 `.wim`/`.esd`（注：Arch 需目标机联网；Deepin / UOS / Debian Live 走 NFSv3 且启用约 30 秒 `soft` 超时，避免关机重启卡 6 分钟）。
- **镜像上传与存储管理**：支持最大 20 GiB 分片断点续传（1 小时自动清理残留分片）、SHA-256 去重与在线挂载本地盘 / SMB / NFS 存储池；**上传 ISO 时自动预检至少 2 倍体积剩余空间**，防止解压失败，解压后自动清理冗余 ISO。
- **驱动自动分类与注入**：上传 `.zip`/`.7z` 自动解析 `.inf` 分类（存储/网卡/显卡/其他），WinPE 阶段热加载存储与网卡驱动，目标系统阶段离线全量注入。
- **引导菜单编排与部署监控**：Web 端拖拽排序/隐藏 PXE 菜单项，任务抽屉实时追踪部署阶段与 OOBE 日志。
- **访问控制与数据安全**：支持 BIOS/UEFI 统一 PXE 启动密码、Web 统一管理 **HTTP / SMB / NFS** IP 网段白名单、USB 防误清检测、密码加密存储与每日数据库备份。

---

## 测试验证矩阵（PVE 虚拟化环境）

> [!NOTE]
> 以下测试**全程均在 Proxmox VE（PVE）虚拟机环境中完成，具体物理机尚未测试**。

| 系统 | Legacy BIOS | UEFI (Secure Boot) |
|---|---|---|
| Ubuntu Server | ✅ | ✅ |
| CentOS Stream 9 / RHEL 9 | ✅ | ✅ |
| 统信 UOS Server 25 | ✅ | ✅ |
| Debian Live 13 / Netboot | ✅ | ✅ |
| Kali Linux 2026.3 | ✅ | ✅ |
| Arch Linux 2026.11 | ✅ | ✅ |
| Deepin 25.3 | ✅ | ✅ |
| Windows 10 / 11 / Server | ✅ | ✅ |

---

## UEFI Secure Boot（安全启动）密钥使用方式

为保证安全，仓库 `pxe/boot/` 仅内置预编译引导文件与测试公钥，**不包含签名私钥 `pxe/mok/ppp-mok.key`**。部署与目标机引导流程如下：

### 1. 服务器端准备 MOK 私钥与证书

- **快速开箱（仅用于内部测试环境）**：首次启动前在宿主机生成自签 MOK 密钥供 `generator` 导入非 Ubuntu 内核签名使用（注意：自建私钥无法与仓库预置 `mok-enroll.initrd` 公钥对应，若需使用免 U 盘自动注册工具或重签 `ipxe-signed.efi`，请按下方完整替换步骤执行）：

```bash
mkdir -p pxe/mok && chmod 700 pxe/mok
openssl req -new -x509 -newkey rsa:2048 -nodes -days 3650 \
  -subj "/CN=PxeHub MOK/" \
  -keyout pxe/mok/ppp-mok.key -out pxe/boot/ppp-mok.crt
chmod 600 pxe/mok/ppp-mok.key
openssl x509 -in pxe/boot/ppp-mok.crt -outform DER -out pxe/boot/ppp-mok.der
# 重签 UEFI Windows 引导用 iPXE（宿主机需安装 sbsigntool）
sbsign --key pxe/mok/ppp-mok.key --cert pxe/boot/ppp-mok.crt \
  --output pxe/boot/ipxe-signed.efi pxe/boot/ipxe.efi
```

> `compose.yaml` 会将 `./pxe/mok/ppp-mok.key` 与 `./pxe/boot/ppp-mok.crt` 仅以只读方式挂载进 `generator` 容器（HTTP/SMB/NFS 容器均不可见）；之后通过 Web 上传非 Ubuntu Linux ISO 时，后台会自动调用 `sbsign` 为内核签名。若需连同 `pxe/boot/mok-enroll.initrd` 一并替换为自有证书，请将 `ppp-mok.der` 重新打包进 initrd（细节见 [TECHNICAL.md](TECHNICAL.md)）。

### 2. 目标机首次引导注册（每台开启 Secure Boot 的机器仅 1 次）

- **Ubuntu**：使用 Canonical 官方签名链路，**免注册 MOK 直接启动**。
- **Windows 与其他 Linux**：首次引导时若目标机尚未导入该证书，GRUB 会自动拉起免 U 盘注册工具并在 5 秒后重启进入蓝色 **Perform MOK management** 界面：
  1. 依次选择 **Enroll MOK → Continue → Yes**；
  2. 输入一次性确认密码（预编译 `mok-enroll.initrd` 默认密码为 `12345678`，请用主键盘上方数字键）；
  3. 选择 **Reboot** 重启后即永久生效（后续装机无需再次导入；如自建了新证书且未重打包 `mok-enroll.initrd`，也可从 EFI Shell / 系统内用 `mokutil --import` 导入 `ppp-mok.der`）。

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

1. **开启 PXE 服务与访问控制**：进入「部署概览」打开 PXE 服务开关（ProxyDHCP 模式不影响现有路由器分配 IP）并按需开启 PXE 启动密码；在「系统与账户设置」配置 HTTP 8000 / SMB 445 / NFS 2049 访问 IP 网段白名单。
2. **扩展存储与上传镜像**：在「资源管理 → 存储管理」按需挂载本地磁盘或 SMB/NFS；在「资源管理 → 镜像管理」上传 ISO / WIM / ESD（上传 ISO 需确保目标池有 ≥ 2 倍剩余空间）。
3. **上传驱动与编排方案（可选）**：在「资源管理 → 驱动管理」上传 `.zip`/`.7z` 驱动包；在「自动安装方案 → 新建方案」创建 Linux 或 Windows 无人值守方案，保存后到「启动配置」绑定镜像。
4. **调整 PXE 菜单顺序（可选）**：在「启动配置 → PXE 引导菜单」拖拽排序或隐藏不需要展示的项目，保存后立即生效。
5. **客户端 PXE 启动**：目标主机选择网卡 PXE 启动即可进入引导菜单，在「任务与日志」实时查看部署状态与全链路日志。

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

- `.gitignore` 已排除 `.env`、`pxe/mok/*.key`、`generator/data/` 与 `storage/`，敏感配置与私钥不会提交至版本库。
- 本项目面向隔离装机网段 / 内网运维环境设计，请勿将 8090/8000/445/2049 端口直接暴露至公网。
- 完整架构与实现细节见 **[TECHNICAL.md](TECHNICAL.md)**。
