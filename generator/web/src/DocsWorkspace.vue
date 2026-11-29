<script setup>
defineProps({ section: { type: String, required: true } })
</script>

<template>
  <div class="doc-body">
    <template v-if="section === 'doc-quickstart'">
      <div class="panel">
        <h2>PxeHub v0.0.2 快速上手：5 步完成局域网装机</h2>
        <a-steps direction="vertical" :current="5" style="margin-top: 12px">
          <a-step title="第一步：开启 PXE 服务与安全策略（部署概览 / 系统与账户设置）" description="在「部署概览」打开 PXE 服务开关（ProxyDHCP 模式，不接管现有路由器 DHCP），按需开启 PXE 启动密码（同时保护 BIOS iPXE 与 UEFI GRUB）；可在「系统与账户设置」配置 HTTP 8000 / SMB 445 / NFS 2049 访问 IP 网段白名单。" />
          <a-step title="第二步：扩展存储与上传镜像（资源管理 → 存储管理 / 镜像管理）" description="支持通过「资源管理 → 存储管理」挂载额外本地硬盘、SMB 或 NFS 共享扩容；在「资源管理 → 镜像管理」支持最大 20 GiB 分片断点续传（Ubuntu、CentOS 9+、Debian、Kali、Arch、Deepin、统信 UOS、Windows 原版 ISO、WinPE ISO、自定义 WIM/ESD），上传 ISO 前自动校验存储池至少有 2 倍镜像体积的剩余空间。" />
          <a-step title="第三步：上传驱动与创建无人值守方案（资源管理 → 驱动管理 / 自动安装方案）" description="在「资源管理 → 驱动管理」上传 .zip/.7z 驱动包自动按 INF 分类；在「自动安装方案 → 新建方案」创建并保存 Linux（Ubuntu/CentOS 9/Debian/Kali/Arch）或 Windows 方案，再到「启动配置」绑定镜像。" />
          <a-step title="第四步：编排引导菜单（启动配置 → PXE 引导菜单）" description="在「启动配置 → PXE 引导菜单」自由调整客户端 PXE 菜单显示顺序，或隐藏暂不需要展示的镜像与配置项，保存后同时对 BIOS 与 UEFI 生效。" />
          <a-step title="第五步：客户端网卡 PXE 启动" description="目标机选择网卡 PXE 启动（支持 Legacy BIOS 与 UEFI 安全启动），在「任务与日志」实时追踪从 PXE 引导、WinPE 释放到 OOBE 首次开机的全链路状态与日志。" />
        </a-steps>
      </div>
      <div class="panel">
        <h2>固件隔离与数据安全机制</h2>
        <a-alert type="info">
          PxeHub 已内置 <strong>BIOS / UEFI 固件隔离</strong>、<strong>USB 防误清保护</strong> 与 <strong>每日数据库在线备份</strong>：
        </a-alert>
        <ul>
          <li><strong>通用原版项</strong>（<code>[Original ISO]</code>、<code>[Windows Original]</code>、<code>[WinPE]</code>）：BIOS 与 UEFI 机器均可看到并启动。</li>
          <li><strong>自动化配置项</strong>（<code>[Auto]</code>、<code>[Windows Auto]</code>、<code>[Windows WIM]</code>）：BIOS 仅显示 <code>BIOS / MBR</code> 配置；UEFI 仅显示 <code>UEFI / GPT</code> 配置。</li>
          <li><strong>防误清 USB 盘</strong>：Windows 自动部署执行 <code>diskpart</code> 清盘前会自动检查目标盘总线类型，若为 USB 设备则立即中止并上报错误。</li>
          <li><strong>敏感信息保护</strong>：方案密码与快照在 SQLite 中使用 Fernet 加密存储；<code>Unattend.xml</code> 内密码采用 UTF-16LE Base64 编码，且首次开机后自动清理目标机上的 <code>Unattend.xml</code> 与 <code>post-install.ps1</code>。</li>
        </ul>
      </div>
    </template>

    <template v-else-if="section === 'doc-ubuntu'">
      <div class="panel">
        <h2>多发行版 Linux 部署矩阵（均支持 BIOS &amp; UEFI Secure Boot）</h2>
        <a-descriptions :column="1" bordered size="large">
          <a-descriptions-item label="Ubuntu Server（Autoinstall）">
            上传 Ubuntu Server ISO 自动生成 <code>[Original ISO]</code>（Canonical 官方签名直启，免 MOK 注册）。在「自动安装方案 → 新建方案」创建 Ubuntu 方案并在「启动配置 → Linux 启动配置」绑定后生成 <code>[Auto]</code>。
          </a-descriptions-item>
          <a-descriptions-item label="CentOS 9 / RHEL 9 / UOS 服务器版（Kickstart）">
            自动识别 <code>images/pxeboot/</code>，解压镜像树并自动删除冗余 ISO 副本，通过 HTTP <code>inst.repo</code> 引导；支持绑定 <code>centos</code> Kickstart 无人值守方案（<code>[CentOS Auto]</code>）。
          </a-descriptions-item>
          <a-descriptions-item label="Debian / Kali Linux（标准 ISO 自动转换 Netboot + Preseed）">
            上传 Debian 或 Kali 标准安装 ISO（<code>netinst</code> / <code>DVD-1</code>，含 <code>install.amd/</code>）时，后台自动识别版本代号并拉取官方 Netboot 内核与 <code>initrd.gz</code>，可绑定 Preseed 全自动部署；Debian Live ISO 则走只读 NFS 交互启动。
          </a-descriptions-item>
          <a-descriptions-item label="Arch Linux（archiso_http_srv + 自动脚本 · 需联网）">
            解压 <code>arch/</code> 目录并支持原版 HTTP 启动与自动安装脚本（<code>script=</code>）。<strong>注意：Arch Linux ISO 不含离线系统软件包，自动装机时目标机必须联网访问所选镜像源（<code>pacstrap</code> 在线拉取）。</strong>
          </a-descriptions-item>
          <a-descriptions-item label="Deepin / 统信 UOS Live（只读 NFS 根挂载）">
            自动识别含 <code>live/filesystem.squashfs</code> 的 Live 镜像，通过内置只读 NFSv3 服务（端口 <code>111 / 2049 / 20048</code> TCP，受「系统与账户设置」IP 白名单保护）挂载根文件系统；已启用约 30 秒 <code>soft</code> 超时（<code>timeo=100,retrans=3</code>）以缩短 Live 重启等待（装机期间请勿让网络或存储持续卡死超过 30 秒）。
          </a-descriptions-item>
        </a-descriptions>
      </div>
      <div class="panel">
        <h2>关键配置提示</h2>
        <ul>
          <li><strong>自动清盘</strong>：请务必核对目标磁盘路径（如 <code>/dev/sda</code>、<code>/dev/vda</code>、<code>/dev/nvme0n1</code>），避免误清数据盘。</li>
          <li><strong>Secure Boot</strong>：除 Ubuntu 外，其余 Linux 发行版内核在导入时均已自动使用 PxeHub MOK 密钥签名；新设备首次启动若未注册 MOK，会自动拉起免 U 盘注册工具。</li>
          <li><strong>进度追踪</strong>：Ubuntu / CentOS / Debian / Kali / Arch 自动安装均会在各关键阶段向平台回调状态，可在「任务与日志」实时查看。</li>
        </ul>
      </div>
    </template>

    <template v-else-if="section === 'doc-windows'">
      <div class="panel">
        <h2>Windows 三种部署模式对比</h2>
        <a-descriptions :column="1" bordered size="large">
          <a-descriptions-item label="1. 原版图形安装（[Windows Original]）">
            上传原版 Windows ISO（Win10 / Win11 / Server 2019/2022/2025，支持 UDF 格式）后自动出现。通过内置只读 SMB 服务挂载安装源、自动加载存储/网卡驱动并直接启动 <code>sources\setup.exe</code>，兼容最新 Server 2025。
          </a-descriptions-item>
          <a-descriptions-item label="2. 全自动无人值守（[Windows Auto]）">
            在「自动安装方案 → 新建方案」创建 Windows 方案，并在「启动配置 → Windows 启动配置」绑定镜像。自动防误清检查 + 清盘分区、HTTP 高速展开 WIM、离线注入驱动，并通过 <code>post-install.ps1</code> 完成静态/DHCP 网络、禁用 IPv6、自定义脚本、OOBE 全链路日志回传与应答文件自动清理。
          </a-descriptions-item>
          <a-descriptions-item label="3. 一键封装恢复（[Windows WIM]）">
            适用于 Easy Sysprep 等已封装好应答文件的自定义 <code>.wim</code> / <code>.esd</code> 镜像：在「启动配置」中将「无人值守方案」留空，平台仅执行清盘、展开镜像、注入驱动与修复引导，完整保留镜像内部原有配置。同时平台通过只读 SMB 共享 <code>\\服务器IP\wim</code> 暴露所有 WIM 供微 PE / DISM++ 直接释放。
          </a-descriptions-item>
        </a-descriptions>
      </div>
      <div class="panel">
        <h2>分区、账户与 4 种计算机命名方式</h2>
        <ul>
          <li><strong>恢复分区（Recovery）</strong>：默认留空或填 <code>0</code> 表示不创建恢复分区（仅创建 EFI + MSR + Windows 系统盘）；如需恢复分区，填写 <code>500–4096 MB</code> 即可自动创建。</li>
          <li><strong>C 盘与 D 盘</strong>：在启动配置中将 <code>C盘GB</code> 设为 <code>0</code> 表示整盘分给 C 盘；设为大于 <code>0</code> 的数值时，剩余空间自动划分为 D 盘并优先暂存 WIM 文件。</li>
          <li><strong>自定义账户与密码</strong>：安装账户与密码位于「Windows 安装选项」顶部。填写自定义用户名（如 <code>zhou</code>）时，会同时创建该本地账户并给内置 <code>Administrator</code> 设置相同密码。<strong>Windows Server 密码必须包含大小写字母 + 数字/符号且不少于 8 位</strong>。</li>
          <li><strong>4 种计算机命名方式</strong>：支持 <strong>完全手动</strong>（≤15 字符）、<strong>完全随机</strong>（12 位字母开头随机名）、<strong>前缀 + 随机</strong>（前缀 ≤9 字符）与 <strong>前缀 + 安装时间 + 随机</strong>（前缀 ≤3 字符）。保存前自动校验总长度不超过 Windows 15 字符上限，并在每次 PXE 部署时动态分配防重名。</li>
          <li><strong>首次登录命令长度</strong>：单行「首次登录命令」受 Windows 应答文件规范限制最多 259 字符，复杂脚本请使用「安装后 PowerShell 脚本」（无长度限制，自动写入 <code>post-install.ps1</code> 执行并回传结果）。</li>
        </ul>
      </div>
    </template>

    <template v-else-if="section === 'doc-drivers'">
      <div class="panel">
        <h2>驱动包自动识别与注入原理</h2>
        <p>将驱动文件（包含 <code>.inf</code>、<code>.sys</code>、<code>.cat</code> 等）打包为 <code>.zip</code> 或 <code>.7z</code>，在「资源管理 → 驱动管理」页面上传即可。</p>
        <ul>
          <li><strong>自动 INF 分类</strong>：后端自动解析每个 <code>.inf</code> 文件的 <code>[Version]</code> 段落，自动识别为 <strong>存储</strong>、<strong>网卡</strong>、<strong>显卡</strong> 或 <strong>其他</strong> 驱动。</li>
          <li><strong>分阶段注入</strong>：
            <ol>
              <li><strong>WinPE 阶段</strong>：仅打包并热加载<strong>存储与网卡</strong>驱动（在初始化网络与挂载 SMB 前完成加载，确保阵列卡、NVMe、VirtIO 磁盘与网卡即刻可用）。</li>
              <li><strong>目标系统阶段</strong>：WIM 展开完成后，自动通过 <code>DISM /Add-Driver /Recurse</code> 将驱动包内全部分类驱动离线注入目标 Windows 系统。</li>
            </ol>
          </li>
          <li><strong>多包隔离合并</strong>：多个驱动包会按独立目录（<code>pack-ID/</code>）隔离合并，不会互相覆盖同名文件。</li>
          <li><strong>机型匹配与手动指定</strong>：填写机型关键词（如 <code>QEMU,OptiPlex,PowerEdge</code>）可按客户端 SMBIOS 自动命中；也可在 Windows 自动安装方案的「WinPE / 目标驱动包」中多选指定具体驱动包。</li>
        </ul>
      </div>
    </template>

    <template v-else-if="section === 'doc-secureboot'">
      <div class="panel">
        <h2>UEFI 安全启动（Secure Boot）说明</h2>
        <a-alert type="success">
          PxeHub 已内置微软官方签名的 <code>shimx64.efi</code>、Ubuntu 官方签名的 <code>grubx64.efi</code> 与微软官方签名的 <code>wimboot v2.9.0</code>，全面支持在开启 Secure Boot 的设备上网络装机。
        </a-alert>
        <h3>Ubuntu（零配置直接启动）</h3>
        <p>选择 Ubuntu <code>[Original ISO]</code> 或 UEFI <code>[Auto]</code> 时，由 <code>shimx64.efi → grubx64.efi → Canonical 签名内核</code> 直接通过安全启动校验，<strong>无需导入任何证书</strong>。</p>
        <h3>Windows 与其他 Linux 发行版（启动自动生成本机 MOK，每台设备仅首次注册 1 次）</h3>
        <p>服务端首次启动会自动生成本机专属 MOK 密钥并完成相关签名；在 UEFI 安全启动下，Windows（<code>ipxe-signed.efi</code>）以及非 Ubuntu Linux 发行版（CentOS 9 / Debian / Kali / Arch / Deepin / UOS 的 MOK 签名内核）首次引导时，若目标机尚未信任本平台证书，系统会自动拉起内置免 U 盘网络注册器并在 5 秒后重启进入蓝色 <strong>Perform MOK management</strong> 界面，按顺序确认一次即可：</p>
        <ol>
          <li>选择 <strong>Enroll MOK</strong> → <strong>Continue</strong> → <strong>Yes</strong></li>
          <li>输入一次性确认密码（预编译镜像固定为 <code>12345678</code>，请使用主键盘区上方数字键；如需修改请按 <code>TECHNICAL.md</code> 重建 MOK initrd）</li>
          <li>选择 <strong>Reboot</strong></li>
        </ol>
        <p>导入完成后，该设备永久信任 PxeHub 签名；若所有设备已完成注册，也可在「启动配置 → PXE 引导菜单」中将 MOK 注册项隐藏。</p>
      </div>
    </template>

    <template v-else-if="section === 'doc-faq'">
      <div class="panel">
        <h2>常见问题与排错</h2>
        <a-collapse :default-active-key="['1','2']" style="margin-top: 8px">
          <a-collapse-item header="1. 大镜像上传中途断网怎么办？" key="1">
            PxeHub 支持最大 <strong>20 GiB</strong> 分片上传（每片 16 MiB，自动重试）。若断网或页面刷新，1 小时内在「资源管理 → 镜像管理」重新选择同一个文件并点击上传，系统会自动检测服务器已接收字节并从断点续传；超过 1 小时未继续的残留分片会自动清理释放磁盘空间。
          </a-collapse-item>
          <a-collapse-item header="2. 为什么 UEFI 菜单里看不到我建的配置，或想调整菜单顺序？" key="2">
            ① 平台启用了固件隔离：只有 <code>UEFI / GPT</code> 配置会出现在 UEFI 菜单，<code>BIOS / MBR</code> 仅在 BIOS 机器显示；② 如需调整先后顺序或隐藏不需要的镜像/配置项，请前往「启动配置 → PXE 引导菜单」操作并保存。
          </a-collapse-item>
          <a-collapse-item header="3. Windows 磁盘管理里为什么看不到 MSR 分区？" key="3">
            UEFI + GPT 模式下创建的 16 MB MSR（微软保留分区）默认在 Windows 图形界面隐藏，属于正常现象，可在管理员命令行执行 <code>diskpart → select disk 0 → list partition</code> 查看。
          </a-collapse-item>
          <a-collapse-item header="4. 忘记 Web 后台管理员密码怎么办？" key="4">
            在宿主机终端执行以下命令即可重置管理员密码（长度至少 12 位）：
            <pre class="code">docker compose -f /opt/ppp/compose.yaml exec generator python -m app.store reset-password</pre>
          </a-collapse-item>
          <a-collapse-item header="5. 客户端 PXE 找不到启动文件或超时？" key="5">
            请确认：①「部署概览」页 PXE 服务开关处于“运行中”；② 宿主机防火墙放行了 UDP 67/69/4011、TCP 8000/8090/445 以及 NFS 端口 TCP/UDP 111/2049/20048；③ 客户端与部署服务器在同一二层局域网内。
          </a-collapse-item>
        </a-collapse>
      </div>
    </template>
  </div>
</template>
