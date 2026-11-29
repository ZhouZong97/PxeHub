<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { Message, Modal } from '@arco-design/web-vue'

const props = defineProps({ api: { type: Function, required: true }, startNew: Boolean, startId: Number })
const emit = defineEmits(['saved', 'deleted'])
const mode = ref(props.startNew || props.startId ? 'new' : 'list')
const rows = ref([])
const editor = ref(null)
const name = ref('')
const plan = ref({})
const planId = ref(null)
const versions = ref([])
const preview = ref(null)
const busy = ref(false)
const isUbuntu = computed(() => plan.value.system === 'ubuntu')
const isLinux = computed(() => ['ubuntu', 'centos', 'debian', 'kali', 'arch'].includes(plan.value.system))
const editions = computed(() => editor.value?.windows_catalog?.[plan.value.system] || [])
const availableDrivers = computed(() => editor.value?.drivers || [])
const commonPackages = computed(() => editor.value?.common_packages?.filter(x => x !== 'openssh-server') || [])
const applicationOptions = [
  ['Clipchamp.Clipchamp','Clipchamp'],['Microsoft.BingNews','新闻'],['Microsoft.GetHelp','获取帮助'],
  ['Microsoft.MicrosoftSolitaireCollection','纸牌'],['Microsoft.People','联系人'],
  ['Microsoft.WindowsFeedbackHub','反馈中心'],['MSTeams','Teams'],['Microsoft.XboxGamingOverlay','Xbox 游戏栏']
]
const selectFields = {
  system: [
    ['ubuntu','Ubuntu Server'],
    ['centos','CentOS 9 / RHEL 9 / UOS 服务器 (Kickstart)'],
    ['debian','Debian (Preseed)'],
    ['kali','Kali Linux (Preseed)'],
    ['arch','Arch Linux (安装脚本 · 需联网)'],
    ['windows10','Windows 10'],
    ['windows11','Windows 11'],
    ['windows_server','Windows Server'],
  ],
  firmware: [['uefi','UEFI / GPT'],['bios','Legacy BIOS / MBR']],
  disk_match: [['path','按设备路径'],['serial','按完整磁盘序列号']],
  storage_layout: [['direct','整个磁盘 / ext4'],['lvm','整个磁盘 / LVM'],['custom','自定义容量']],
  computer_name_mode: [
    ['manual','完全手动'],
    ['pure_random','完全随机（装机时自动生成）'],
    ['random','前缀 + 随机（装机时自动生成）'],
    ['time','前缀 + 安装时间 + 随机（装机时自动生成）']
  ],
  windows_image_mode: [['index','映像索引'],['name','映像名称']],
  windows_product_key_preset: [['auto','公开安装密钥（自动匹配 GVLK）'],['custom','手动填写'],['none','没有密钥（安装时需选择）']],
  windows_network_mode: [['dhcp','DHCP（自动获取）'],['static','静态 IPv4']],
  windows_locale: [['zh-CN','简体中文'],['en-US','English (US)'],['en-GB','English (UK)']],
  windows_keyboard: [['zh-CN','中文键盘'],['en-US','美式键盘'],['en-GB','英式键盘']],
  windows_account_group: [['Administrators','管理员'],['Users','普通用户']],
  windows_start_layout: [['default','系统默认'],['minimal','精简固定应用']],
  windows_taskbar_search: [['default','系统默认'],['hide','隐藏搜索']],
  windows_taskbar_align: [['default','系统默认'],['left','左对齐'],['center','居中']],
  windows_timezone: [['China Standard Time','中国标准时间'],['UTC','UTC'],['Pacific Standard Time','美国太平洋时间']],
  locale: [['zh_CN.UTF-8','简体中文'],['en_US.UTF-8','English (US)'],['en_GB.UTF-8','English (UK)']],
  keyboard: [['us','美式键盘'],['cn','中文键盘'],['gb','英式键盘']],
  ubuntu_timezone: [['Asia/Shanghai','上海 / 北京'],['UTC','UTC'],['Asia/Tokyo','东京'],['Europe/London','伦敦']],
  ubuntu_version: [['26.04','26.04 LTS'],['24.04','24.04 LTS'],['22.04','22.04 LTS']],
  ubuntu_source: [['default','ISO 标准安装源'],['minimal','精简安装源']],
  ubuntu_network_mode: [['dhcp','DHCP'],['static','静态地址']],
  mirror: [['tsinghua','清华 TUNA'],['aliyun','阿里云'],['tencent','腾讯云'],['official','Ubuntu 官方'],['custom','自定义']],
  ubuntu_shutdown: [['reboot','重启'],['poweroff','关机']]
}
const common = [
  ['system','目标系统','select'],['iso_name','适用 ISO 名称'],['firmware','启动方式','select'],
  ['notes','备注','textarea']
]
const disk = [
  ['disk_match','选盘方式','select'],['disk','目标磁盘'],
  ['storage_layout','分区方式','select'],['efi_mb','EFI 分区 MB','number'],
  ['msr_mb','MSR 分区 MB','number'],['system_mb','BIOS 系统保留 MB','number'],
  ['recovery_mb','恢复分区 MB（留空或 0 不创建）','number'],['windows_gb','Windows 分区 GB（0 为剩余）','number'],
  ['root_gb','根分区 GB（0 为剩余）','number'],['home_gb','/home GB（0 为不创建）','number'],
  ['swap_gb','swap GB','number']
]
const ubuntu = [
  ['hostname','主机名'],['username','安装账户'],['install_password','安装账户密码','password'],
  ['ubuntu_version','Ubuntu 版本','select'],['ubuntu_source','安装源','select'],
  ['locale','系统语言','select'],['keyboard','键盘布局','select'],['ubuntu_timezone','时区','select'],
  ['ubuntu_network_mode','网络方式','select'],['ubuntu_network_interface','网卡名'],
  ['ubuntu_static_address','静态 IP/CIDR'],['ubuntu_gateway','网关'],['ubuntu_dns','DNS（逗号分隔）'],
  ['mirror','APT 镜像源','select'],['mirror_custom','自定义源地址'],
  ['ubuntu_ssh_keys','SSH 公钥（每行一个）','textarea'],['packages_custom','其他软件包（逗号分隔）'],
  ['ubuntu_first_boot','安装后脚本（首次启动时执行）','textarea'],['ubuntu_shutdown','安装完成动作','select']
]
const windows = [
  ['username','安装账户'],['install_password','安装账户密码','password'],
  ['computer_name_mode','计算机命名方式','select'],['hostname','计算机名'],['computer_name_prefix','名称前缀'],
  ['windows_product_key_preset','安装密钥来源','select'],
  ['windows_edition','安装密钥对应版本（用于自动匹配 GVLK 密钥）','edition'],
  ['windows_product_key','自有产品密钥'],
  ['windows_locale','系统语言','select'],['windows_keyboard','键盘布局','select'],
  ['windows_timezone','时区','select'],
  ['windows_network_mode','网络方式','select'],['windows_static_address','静态 IPv4/CIDR'],
  ['windows_gateway','网关'],['windows_dns','DNS（逗号分隔）'],
  ['windows_driver_ids','WinPE / 目标驱动包（可多选，留空自动匹配全部）','drivers'],
  ['windows_full_name','注册姓名'],['windows_org','组织名称'],['windows_display_name','账户显示名称'],
  ['windows_account_group','账户类型','select'],
  ['windows_first_logon','首次登录命令（单行）'],
  ['windows_post_ps','安装后 PowerShell 脚本（首次登录执行）','textarea'],
  ['domain_name','AD 域名'],['domain_user','加域用户'],
  ['domain_password','加域密码','password'],['domain_ou','计算机 OU'],
  ['windows_start_layout','开始菜单','select'],['windows_taskbar_search','任务栏搜索','select'],
  ['windows_taskbar_align','任务栏对齐','select']
]
const examples = {
  notes:'例如：适用机型、部门、ISO 版本、维护人',
  efi_mb:'例如：512', msr_mb:'例如：16', system_mb:'例如：550', recovery_mb:'留空或 0 表示不创建；如需恢复分区填 500–4096',
  windows_gb:'例如：120；0 表示使用剩余空间', root_gb:'例如：80；0 表示使用剩余空间',
  home_gb:'例如：100；0 表示不创建', swap_gb:'例如：4；0 表示不创建',
  ubuntu_network_interface:'例如：ens18', ubuntu_static_address:'例如：10.10.10.120/24',
  ubuntu_gateway:'例如：10.10.10.1', ubuntu_dns:'例如：10.10.10.1,1.1.1.1',
  windows_static_address:'例如：10.10.10.120/24',
  windows_gateway:'例如：10.10.10.1', windows_dns:'例如：10.10.10.1,223.5.5.5',
  mirror_custom:'例如：https://mirror.example.org/ubuntu/',
  ubuntu_ssh_keys:'例如：ssh-ed25519 AAAA... admin@host（每行一条）',
  packages_custom:'例如：docker.io,net-tools,qemu-guest-agent',
  ubuntu_first_boot:'例如：systemctl enable --now qemu-guest-agent',
  computer_name_prefix:'前缀+随机最多 9 字符（如 WIN-）；前缀+时间+随机最多 3 字符（如 PC-）',
  windows_product_key:'例如：XXXXX-XXXXX-XXXXX-XXXXX-XXXXX',
  windows_full_name:'例如：IT Admin', windows_org:'例如：Example Corp',
  windows_display_name:'例如：管理员',
  windows_first_logon:'例如：cmd /c C:\\setup.cmd',
  windows_post_ps:'例如：Set-TimeZone -Id "China Standard Time"\nInstall-WindowsFeature ...',
  domain_name:'例如：corp.example.com', domain_user:'例如：join-account',
  domain_password:'例如：加域账户密码',
  domain_ou:'例如：OU=Computers,DC=corp,DC=example,DC=com'
}
const linuxSystemMirrors = {
  ubuntu: [['tsinghua','清华 TUNA'],['aliyun','阿里云'],['tencent','腾讯云'],['official','Ubuntu 官方'],['custom','自定义']],
  centos: [['tsinghua','清华 TUNA (Stream 9)'],['aliyun','阿里云 (Stream 9)'],['tencent','腾讯云 (Stream 9)'],['official','CentOS Stream 9 官方'],['custom','自定义']],
  debian: [['tsinghua','清华 TUNA'],['aliyun','阿里云'],['tencent','腾讯云'],['official','Debian 官方'],['custom','自定义']],
  kali: [['tsinghua','清华 TUNA'],['aliyun','阿里云'],['tencent','腾讯云'],['official','Kali 官方'],['custom','自定义']],
  arch: [['tsinghua','清华 TUNA'],['aliyun','阿里云'],['tencent','腾讯云'],['official','Arch 官方'],['custom','自定义']],
}
const linuxPanelTitle = computed(() => {
  const map = { ubuntu: 'Ubuntu 安装选项', centos: 'CentOS 9 / RHEL 9 (Kickstart) 安装选项', debian: 'Debian (Preseed) 安装选项', kali: 'Kali Linux (Preseed) 安装选项', arch: 'Arch Linux (自动安装脚本) 选项' }
  return map[plan.value.system] || 'Linux 安装选项'
})
function fieldLabel(key, fallback) {
  if (key === 'disk') return isLinux.value ? '目标磁盘路径 / 序列号' : '目标磁盘编号'
  return fallback
}
function example(key) {
  if (key === 'name') {
    const map = { ubuntu: '例如：财务部 Ubuntu 24.04 标准安装', centos: '例如：CentOS Stream 9 标准服务器', debian: '例如：Debian 12 最小化部署', kali: '例如：Kali Linux 标准渗透工作站', arch: '例如：Arch Linux 基础环境' }
    return map[plan.value.system] || '例如：研发部 Windows Server 2022 标准安装'
  }
  if (key === 'iso_name') {
    const map = { ubuntu: '例如：ubuntu-24.04.4-live-server-amd64.iso', centos: '例如：CentOS-Stream-9-latest-x86_64-dvd1.iso', debian: '例如：debian-12.10.0-amd64-netinst.iso', kali: '例如：kali-linux-2025.1-installer-amd64.iso', arch: '例如：archlinux-2025.03.01-x86_64.iso' }
    return map[plan.value.system] || '例如：windows_server_2022_x64.iso'
  }
  if (key === 'hostname') return isLinux.value ? '例如：linux-01' : '例如：win-01（最多 15 字符）'
  if (key === 'username') return isLinux.value ? '例如：admin 或 zhou' : '例如：zhou 或 administrator'
  if (key === 'install_password') return isLinux.value ? '例如：长度至少 8 位的登录密码' : 'Windows Server 需含大小写+数字，至少 8 位'
  if (key === 'disk') return isLinux.value ? (isUbuntu.value ? '例如：/dev/sda 或磁盘序列号' : '例如：/dev/sda 或 /dev/nvme0n1') : '例如：0'
  return examples[key] || '请选择适用选项'
}

const winHostPreview = computed(() => {
  if (isLinux.value) return ''
  const m = plan.value.computer_name_mode || 'manual'
  const prefix = (plan.value.computer_name_prefix || '').trim().toUpperCase()
  if (m === 'manual') return (plan.value.hostname || '').trim()
  if (m === 'pure_random') return 'K7M9P2X4Q8N3'
  if (m === 'time') return `${prefix || 'PC-'}1127081542A7`
  if (m === 'random') return `${prefix || 'WIN-'}A7K9M2`
  return ''
})
const rules = computed(() => editor.value?.rules || {
  computer_name_max: 15, random_prefix_max: 9, time_prefix_max: 3, first_logon_max: 259,
})
const winHostTooLong = computed(() => {
  if (isLinux.value) return false
  const m = plan.value.computer_name_mode || 'manual'
  const prefix = (plan.value.computer_name_prefix || '').trim()
  if (m === 'manual') return (plan.value.hostname || '').trim().length > rules.value.computer_name_max
  if (m === 'pure_random') return false
  if (m === 'time') return prefix.length > rules.value.time_prefix_max
  if (m === 'random') return prefix.length > rules.value.random_prefix_max
  return false
})

function isRequired(key) {
  if (['system','firmware','username','disk'].includes(key)) return true
  if (key === 'install_password') return !planId.value
  if (key === 'hostname') return isLinux.value || (plan.value.computer_name_mode || 'manual') === 'manual'
  if (['ubuntu_network_interface','ubuntu_static_address','ubuntu_gateway','ubuntu_dns'].includes(key)) return plan.value.ubuntu_network_mode === 'static'
  if (['windows_static_address','windows_gateway','windows_dns'].includes(key)) return plan.value.windows_network_mode === 'static'
  if (key === 'mirror_custom') return plan.value.mirror === 'custom'
  if (key === 'computer_name_prefix') return !isLinux.value && ['random','time'].includes(plan.value.computer_name_mode)
  if (key === 'windows_edition') return plan.value.windows_product_key_preset === 'auto'
  if (key === 'windows_product_key') return plan.value.windows_product_key_preset === 'custom'
  if (['domain_name','domain_user'].includes(key)) return !!plan.value.join_domain
  if (key === 'domain_password') return !!plan.value.join_domain && !planId.value
  return false
}

function visible(key) {
  if (key === 'install_password') return true
  if (key === 'hostname') return isLinux.value || (plan.value.computer_name_mode || 'manual') === 'manual'
  if (key === 'ubuntu_version' || key === 'ubuntu_source') return isUbuntu.value
  if (key === 'disk_match') return isUbuntu.value
  if (key === 'storage_layout') return isLinux.value && plan.value.system !== 'arch'
  if (['root_gb','home_gb','swap_gb'].includes(key)) return isLinux.value && ['ubuntu','centos'].includes(plan.value.system) && plan.value.storage_layout === 'custom'
  if (['efi_mb','msr_mb','system_mb','recovery_mb','windows_gb'].includes(key)) {
    if (key === 'efi_mb') return plan.value.firmware === 'uefi' && (!isLinux.value || plan.value.system === 'arch' || plan.value.storage_layout === 'custom')
    if (isLinux.value) return false
    if (key === 'system_mb') return plan.value.firmware === 'bios'
    return plan.value.firmware === 'uefi' || key === 'windows_gb'
  }
  if (key === 'disk') return true
  if (['ubuntu_network_interface','ubuntu_static_address','ubuntu_gateway','ubuntu_dns'].includes(key)) return plan.value.ubuntu_network_mode === 'static'
  if (['windows_static_address','windows_gateway','windows_dns'].includes(key)) return plan.value.windows_network_mode === 'static'
  if (key === 'mirror_custom') return plan.value.mirror === 'custom'
  if (key === 'windows_edition') return plan.value.windows_product_key_preset === 'auto'
  if (key === 'windows_image_name') return plan.value.windows_image_mode === 'name'
  if (key === 'image_index') return plan.value.windows_image_mode === 'index'
  if (key === 'computer_name_prefix') return !isLinux.value && ['random','time'].includes(plan.value.computer_name_mode)
  if (key === 'windows_product_key') return plan.value.windows_product_key_preset === 'custom'
  if (['domain_name','domain_user','domain_password','domain_ou'].includes(key)) return plan.value.join_domain
  if (key === 'windows_taskbar_align' || key === 'windows_start_layout') return plan.value.system === 'windows11'
  return true
}
async function loadList() { rows.value = await props.api('/api/plans') }
async function open(id = null) {
  try {
    editor.value = await props.api(`/api/plans/editor${id ? '?plan_id='+id : ''}`)
    plan.value = editor.value.plan
    if (plan.value.computer_name_mode === 'serial') plan.value.computer_name_mode = 'time'
    if (!Array.isArray(plan.value.windows_driver_ids)) plan.value.windows_driver_ids = []
    if (!plan.value.windows_network_mode) plan.value.windows_network_mode = 'dhcp'
    plan.value.install_password = ''
    plan.value.ubuntu_timezone = isLinux.value ? plan.value.timezone || 'Asia/Shanghai' : 'Asia/Shanghai'
    plan.value.windows_timezone = !isLinux.value ? plan.value.timezone || 'China Standard Time' : 'China Standard Time'
    plan.value.packages_custom = (plan.value.packages || []).filter(x => !editor.value.common_packages.includes(x)).join(',')
    name.value = editor.value.name
    planId.value = id
    versions.value = editor.value.versions
    preview.value = null
    mode.value = 'edit'
  } catch (error) { Message.error(error.message) }
}
function list() { mode.value = 'list'; preview.value = null; loadList() }
async function save() {
  if (!name.value.trim()) return Message.warning('请填写方案名称')
  if (!isLinux.value) {
    const m = plan.value.computer_name_mode || 'manual'
    const host = (plan.value.hostname || '').trim()
    const prefix = (plan.value.computer_name_prefix || '').trim()
    if (m === 'manual' && !host) return Message.warning('请填写 Windows 计算机名')
    if ((m === 'random' || m === 'time') && !prefix) return Message.warning('请填写计算机名称前缀')
    if (winHostTooLong.value) {
      const tip = m === 'manual' ? `手动计算机名最多 ${rules.value.computer_name_max} 个字符`
        : m === 'random' ? `前缀 + 6 位随机总长度不能超过 ${rules.value.computer_name_max} 个字符（前缀最多 ${rules.value.random_prefix_max} 字符）`
        : `前缀 + 10 位时间 + 2 位随机总长度不能超过 ${rules.value.computer_name_max} 个字符（前缀最多 ${rules.value.time_prefix_max} 字符）`
      return Message.error(`计算机名超长：${tip}`)
    }
    if ((plan.value.windows_first_logon || '').trim().length > rules.value.first_logon_max) {
      return Message.error(`首次登录命令不能超过 ${rules.value.first_logon_max} 个字符，请改用「安装后 PowerShell 脚本」`)
    }
  }
  busy.value = true
  try {
    const body = { ...plan.value, name: name.value, plan_id: planId.value,
      ubuntu_efi_mb: plan.value.efi_mb,
      ubuntu_timezone: isLinux.value ? plan.value.ubuntu_timezone : 'Asia/Shanghai',
      windows_timezone: !isLinux.value ? plan.value.windows_timezone : 'China Standard Time' }
    for (const key of ['windows_hide_online','windows_hide_wifi','windows_auto_logon','windows_disable_ipv6','join_domain','ubuntu_ssh_install','ubuntu_source_enabled','ubuntu_security_mirror','ubuntu_proposed','ubuntu_disable_ipv6']) body[key] = body[key] ? 'on' : ''
    const result = await props.api('/api/plans', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body) })
    Message.success(`已保存版本 ${result.version_id}`)
    emit('saved', result)
    await open(result.id)
  } catch (error) { Message.error(error.message) }
  finally { busy.value = false }
}
async function showPreview(versionId) {
  try { preview.value = await props.api(`/api/plans/${planId.value}/versions/${versionId}/preview`) }
  catch (error) { Message.error(error.message) }
}
function confirmRemove(kind, row) {
  const label = kind === 'plan' ? `整个方案“${row.name}”及其全部版本` : `版本 ${row.id}`
  Modal.confirm({ title:'确认删除', content:`确定删除${label}？删除后无法恢复。`, okText:'删除', okButtonProps:{status:'danger'},
    async onOk() {
      try {
        const url = kind === 'plan' ? `/api/plans/${row.id}` : `/api/plans/${planId.value}/versions/${row.id}`
        await props.api(url,{method:'DELETE'})
        Message.success('已删除')
        emit('deleted')
        if (kind === 'plan') list(); else await open(planId.value)
      } catch (error) { Message.error(error.message) }
    } })
}
watch(() => props.startNew, value => { if (value) open(); else list() })
watch(() => plan.value.system, (value, old) => {
  if (!old) return
  const linuxList = ['ubuntu', 'centos', 'debian', 'kali', 'arch']
  if (linuxList.includes(value) && plan.value.username === 'administrator') plan.value.username = 'admin'
  if (!linuxList.includes(value) && plan.value.username === 'admin') plan.value.username = 'administrator'
  if (value !== 'ubuntu') plan.value.disk_match = 'path'
})
onMounted(() => props.startId ? open(props.startId) : props.startNew ? open() : loadList())
</script>

<template>
  <div v-if="mode==='list'" class="panel">
    <div class="section-bar"><h2>方案列表</h2><a-button type="primary" @click="open()">新建方案</a-button></div>
    <a-table :data="rows" row-key="id" :pagination="{pageSize:15}">
      <template #columns>
        <a-table-column title="名称" data-index="name"/><a-table-column title="版本数" data-index="version_count"/>
        <a-table-column title="更新时间"><template #cell="{record}">{{new Date(record.updated_at*1000).toLocaleString('zh-CN')}}</template></a-table-column>
        <a-table-column title="操作"><template #cell="{record}"><a-space><a-button size="small" @click="open(record.id)">编辑 / 版本</a-button><a-button size="small" status="danger" @click="confirmRemove('plan',record)">删除</a-button></a-space></template></a-table-column>
      </template>
    </a-table>
  </div>
  <div v-else-if="editor">
    <div class="section-bar"><a-button @click="list">返回列表</a-button></div>
    <a-form layout="vertical" @submit.prevent="save">
    <div class="panel"><h2>基本信息</h2><div class="plan-grid"><a-form-item label="方案名称" required><a-input v-model="name" maxlength="100" :placeholder="example('name')"/></a-form-item>
      <template v-for="[key,label,type] in common" :key="key"><a-form-item :label="label" :required="isRequired(key)" v-if="visible(key)">
        <a-select v-if="type==='select'" v-model="plan[key]" :placeholder="example(key)"><a-option v-for="[value,text] in selectFields[key]" :key="value" :value="value">{{text}}</a-option></a-select>
        <a-textarea v-else-if="type==='textarea'" v-model="plan[key]" :placeholder="example(key)" :max-length="key==='windows_post_ps'?8000:4000" :auto-size="{minRows:3,maxRows:8}"/>
        <a-input-password v-else-if="type==='password'" v-model="plan[key]" :placeholder="planId?'留空保留原密码':example(key)"/>
        <a-input v-else v-model="plan[key]" :placeholder="example(key)"/>
      </a-form-item></template></div>
    </div>
    <div class="panel"><h2>磁盘与分区</h2><a-alert type="warning">{{ isLinux ? '自动清盘前请核对目标设备上的磁盘路径或序列号，错误选择会清除数据。' : '自动清盘前请核对目标设备上的磁盘编号（例如 0），错误选择会清除数据。' }}</a-alert><div class="plan-grid" style="margin-top:20px">
      <template v-for="[key,label,type] in disk" :key="key"><a-form-item :label="fieldLabel(key, label)" :required="isRequired(key)" v-if="visible(key)">
        <a-select v-if="type==='select'" v-model="plan[key]" :placeholder="example(key)"><a-option v-for="[value,text] in selectFields[key]" :key="value" :value="value">{{text}}</a-option></a-select>
        <a-input-number v-else-if="type==='number'" v-model="plan[key]" :min="0" :placeholder="example(key)"/>
        <a-input v-else v-model="plan[key]" :placeholder="example(key)"/>
      </a-form-item></template></div>
      <a-alert v-if="!isLinux && plan.firmware==='uefi' && (!plan.recovery_mb || Number(plan.recovery_mb)===0)" type="info" style="margin-top:12px">当前未填写恢复分区（留空或为 0），部署时将<strong>不创建</strong>恢复分区，仅创建 EFI + MSR + Windows 分区；如需恢复分区，请填写 500–4096 MB。</a-alert>
    </div>
    <div v-if="isLinux" class="panel"><h2>{{ linuxPanelTitle }}</h2>
      <a-alert v-if="plan.system==='arch'" type="warning" style="margin-bottom:16px">Arch Linux 无人值守安装需目标机联网访问镜像源（<code>pacstrap</code> 在线拉取基础系统包），请确保装机网段可访问所选镜像站或内网源。</a-alert>
      <div class="plan-grid">
      <template v-for="[key,label,type] in ubuntu" :key="key"><a-form-item :label="label" :required="isRequired(key)" v-if="visible(key)">
        <a-select v-if="type==='select'" v-model="plan[key]" :placeholder="example(key)"><a-option v-for="[value,text] in (key==='mirror' ? (linuxSystemMirrors[plan.system] || selectFields.mirror) : selectFields[key])" :key="value" :value="value">{{text}}</a-option></a-select>
        <a-textarea v-else-if="type==='textarea'" v-model="plan[key]" :placeholder="example(key)" :auto-size="{minRows:2,maxRows:5}"/>
        <a-input-password v-else-if="type==='password'" v-model="plan[key]" :placeholder="planId?'留空保留原密码':example(key)"/>
        <a-input v-else v-model="plan[key]" :placeholder="example(key)"/>
      </a-form-item></template></div>
      <a-space wrap>
        <template v-if="isUbuntu"><a-checkbox v-model="plan.ubuntu_source_enabled">启用源码源</a-checkbox><a-checkbox v-model="plan.ubuntu_security_mirror">安全更新使用镜像</a-checkbox><a-checkbox v-model="plan.ubuntu_proposed">启用 proposed</a-checkbox></template>
        <a-checkbox v-model="plan.ubuntu_ssh_install">安装 OpenSSH Server</a-checkbox>
        <a-checkbox v-model="plan.ubuntu_disable_ipv6">关闭 IPv6</a-checkbox>
      </a-space>
      <h3>首次开机可选软件</h3><a-checkbox-group v-model="plan.packages"><a-space wrap><a-checkbox v-for="item in commonPackages" :key="item" :value="item">{{item}}</a-checkbox></a-space></a-checkbox-group>
      <p class="hint">Ubuntu 在首次开机联网后安装（离线跳过）；CentOS / Debian / Kali / Arch 在安装阶段直接安装。</p>
    </div>
    <div v-else class="panel"><h2>Windows 安装选项</h2>
      <a-alert v-if="winHostTooLong" type="error" style="margin-bottom:16px">计算机名超长！Windows NetBIOS 名称最多 15 个字符（完全手动最多 15 字符；前缀+随机前缀最多 9 字符；前缀+时间+随机前缀最多 3 字符）。</a-alert>
      <a-alert v-else-if="winHostPreview" type="info" style="margin-bottom:16px">计算机名示例：<strong>{{winHostPreview}}</strong>（{{winHostPreview.length}} / 15 字符{{plan.computer_name_mode!=='manual'?' · 每次 PXE 部署时动态生成，避免并发重名':''}}）</a-alert>
      <div class="plan-grid">
      <template v-for="[key,label,type] in windows" :key="key"><a-form-item :label="label" :required="isRequired(key)" v-if="visible(key)">
        <a-select v-if="type==='edition'" v-model="plan[key]" allow-search placeholder="例如：Windows Server 2022 Standard"><a-option v-for="item in editions" :key="item.id" :value="item.id">{{item.label}}</a-option></a-select>
        <a-select v-else-if="type==='drivers'" v-model="plan[key]" multiple allow-clear placeholder="留空表示自动匹配全部已启用驱动包"><a-option v-for="d in availableDrivers" :key="d.id" :value="d.id">{{d.name}}（存储 {{d.storage_count}} / 网卡 {{d.network_count}}）</a-option></a-select>
        <a-select v-else-if="type==='select'" v-model="plan[key]" :placeholder="example(key)"><a-option v-for="[value,text] in selectFields[key]" :key="value" :value="value">{{text}}</a-option></a-select>
        <a-textarea v-else-if="type==='textarea'" v-model="plan[key]" :placeholder="example(key)" :max-length="8000" :auto-size="{minRows:3,maxRows:8}"/>
        <a-input-number v-else-if="type==='number'" v-model="plan[key]" :min="1" :placeholder="example(key)"/>
        <a-input-password v-else-if="type==='password'" v-model="plan[key]" :placeholder="planId?'留空保留原密码':example(key)"/>
        <a-input v-else v-model="plan[key]" :placeholder="example(key)"/>
      </a-form-item></template></div>
      <p class="hint" style="margin-bottom:14px">• 安装账户填写自定义名称（如 <code>zhou</code>）时，会同时创建该本地账户并设置内置 <code>Administrator</code> 密码；Windows Server 密码须满足复杂度要求（大小写+数字/符号，至少 8 位），否则 OOBE 会跳过创建账户。</p>
      <a-space wrap><a-checkbox v-model="plan.windows_hide_online">跳过在线账户页面</a-checkbox><a-checkbox v-model="plan.windows_hide_wifi">跳过无线网络选择</a-checkbox><a-checkbox v-model="plan.windows_auto_logon">首次自动登录</a-checkbox><a-checkbox v-model="plan.windows_disable_ipv6">禁用 IPv6</a-checkbox><a-checkbox v-model="plan.join_domain">自动加域</a-checkbox></a-space>
      <template v-if="plan.system!=='windows_server'"><h3>不预置的系统应用</h3><a-checkbox-group v-model="plan.windows_remove_apps"><a-space wrap><a-checkbox v-for="[value,label] in applicationOptions" :key="value" :value="value">{{label}}</a-checkbox></a-space></a-checkbox-group></template>
    </div>
    <div class="section-bar" style="margin-top:20px;justify-content:flex-end;gap:12px">
      <a-button @click="list">返回列表</a-button>
      <a-button type="primary" size="large" :loading="busy" @click="save">保存并生成版本</a-button>
    </div>
    <div v-if="planId" class="panel"><h2>历史版本</h2><a-table :data="versions" row-key="id" :pagination="false"><template #columns>
      <a-table-column title="版本" data-index="id"/><a-table-column title="生成文件" data-index="filename"/><a-table-column title="SHA-256"><template #cell="{record}">{{record.sha256.slice(0,20)}}…</template></a-table-column>
      <a-table-column title="操作"><template #cell="{record}"><a-space><a-button size="small" @click="showPreview(record.id)">预览</a-button><a-link :href="`/plans/${planId}/versions/${record.id}/download`">下载</a-link><a-button size="small" status="danger" @click="confirmRemove('version',record)">删除</a-button></a-space></template></a-table-column>
    </template></a-table><div v-if="preview" style="margin-top:20px"><h3>{{preview.filename}}</h3><p class="hint">SHA-256：{{preview.sha256}}</p><pre class="code">{{preview.content}}</pre></div></div>
    </a-form>
  </div>
</template>
