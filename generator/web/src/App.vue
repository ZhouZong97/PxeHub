<script setup>
import { onMounted, ref, computed } from 'vue'
import { Message, Modal } from '@arco-design/web-vue'
import PlanWorkspace from './PlanWorkspace.vue'
import TrafficChart from './TrafficChart.vue'
import DocsWorkspace from './DocsWorkspace.vue'
import ExpandCell from './ExpandCell.vue'

const docPages = ['doc-quickstart', 'doc-ubuntu', 'doc-windows', 'doc-drivers', 'doc-secureboot', 'doc-faq']
const validPages = ['overview', 'images', 'storage', 'drivers', 'profiles-windows', 'profiles-linux', 'pxe-menu', 'events', 'plans', 'plan-new', 'account', ...docPages]
const pageTitles = {
  overview: ['部署概览', '查看 PXE 服务状态、安全策略与宿主机实时资源监控'],
  images: ['镜像管理', '上传并自动解析 Ubuntu ISO、Windows ISO、WinPE ISO 与自定义 WIM/ESD（支持 20 GiB 分片断点续传）'],
  storage: ['存储管理', '扩容镜像存储空间，支持宿主机本地其他目录、SMB 与 NFS 网络共享挂载'],
  drivers: ['驱动管理', '上传 .zip/.7z 驱动包，自动识别 INF 分类并在 WinPE 与目标系统阶段注入'],
  'profiles-windows': ['启动配置 · Windows', '管理 Windows 原版图形安装、WinPE 引导与全自动 WIM 部署配置（BIOS / UEFI 固件隔离）'],
  'profiles-linux': ['启动配置 · Linux', '管理 Ubuntu / CentOS 9 / Debian / Kali / Arch / Deepin / UOS 原版启动与全自动部署绑定（BIOS / UEFI 安全启动）'],
  'pxe-menu': ['启动配置 · PXE 引导菜单', '自定义客户端进入 PXE 菜单时的显示顺序与隐藏项（同时作用于 BIOS iPXE 与 UEFI GRUB）'],
  events: ['任务与日志', '追踪部署任务状态、收集安装日志、查看客户端启动记录与系统审计'],
  plans: ['自动安装方案 · 方案列表', '管理 Linux（Ubuntu / CentOS 9 / Debian / Kali / Arch）与 Windows 无人值守方案及历史版本'],
  'plan-new': ['自动安装方案 · 新建方案', '创建新的 Linux 或 Windows 无人值守安装方案'],
  account: ['系统与账户设置', '配置访问 IP 白名单、日志保留策略并修改管理员登录密码'],
  'doc-quickstart': ['使用说明 · 快速上手', '4 步完成局域网 PXE 装机与 BIOS/UEFI 固件隔离说明'],
  'doc-ubuntu': ['使用说明 · Linux 部署指南', 'Ubuntu / CentOS 9 / Debian / Kali / Arch / Deepin / UOS 原版与无人值守要点'],
  'doc-windows': ['使用说明 · Windows 部署指南', 'Windows 原版图形安装、全自动 WIM 部署与封装恢复对比'],
  'doc-drivers': ['使用说明 · 驱动管理说明', '驱动包打包规范、自动 INF 分类、多包合并与机型匹配'],
  'doc-secureboot': ['使用说明 · UEFI 安全启动', 'Secure Boot 签名链路与 Windows 首次免 U 盘 MOK 注册步骤'],
  'doc-faq': ['使用说明 · 常见问题与排错', '磁盘分区、账户密码、网络连通与后台密码重置等常见解答'],
}

const isDark = ref(localStorage.getItem('ppp-theme') === 'dark')
function applyTheme(dark) {
  isDark.value = dark
  if (dark) document.body.setAttribute('arco-theme', 'dark')
  else document.body.removeAttribute('arco-theme')
  localStorage.setItem('ppp-theme', dark ? 'dark' : 'light')
}
function toggleTheme() { applyTheme(!isDark.value) }

const state = ref({ images: [], profiles: [], drivers: [], storage_pools: [], versions: [], windows_versions: [], csrf: '', public_url: '', smb_host: '', pxe_enabled: false, log_retention_days: 30 })
const uploadPoolId = ref(undefined)
const storageForm = ref({ name: '', kind: 'local', target: '', username: '', password: '', options: '', set_default: false })
const savingStorage = ref(false)
const storageKindNames = { builtin: '内置默认', local: '本地目录', smb: 'SMB 共享', nfs: 'NFS 挂载' }
const events = ref([])
const tasks = ref([])
const pxeMenuItems = ref([])
const savingMenu = ref(false)
const menuFirmwareNames = { both: 'BIOS / UEFI 通用', uefi: '仅 UEFI', bios: '仅 BIOS' }
const auditLogs = ref([])
const logRetentionDays = ref(30)
const savingRetention = ref(false)
const purgingLogs = ref(false)
const taskSearch = ref('')
const eventSearch = ref('')
const auditSearch = ref('')
const logDrawerVisible = ref(false)
const loadingLogs = ref(false)
const activeTask = ref(null)
const activeTaskLogs = ref([])
const pageFromHash = () => {
  const h = location.hash.slice(1)
  if (h === 'profiles') return 'profiles-windows'
  return validPages.includes(h) || /^plan-\d+$/.test(h) ? h : 'overview'
}
const selected = ref(pageFromHash())
const openMenuKeys = ref([
  ...(['images', 'storage', 'drivers'].includes(selected.value) ? ['resources-menu'] : []),
  ...((selected.value.startsWith('profiles-') || selected.value === 'pxe-menu') ? ['profiles-menu'] : []),
  ...((selected.value === 'plans' || selected.value === 'plan-new' || /^plan-\d+$/.test(selected.value)) ? ['plans-menu'] : []),
  ...(selected.value.startsWith('doc-') ? ['docs'] : []),
])
const menuSelectedKey = computed(() => /^plan-\d+$/.test(selected.value) ? 'plans' : selected.value)
const headerInfo = computed(() => pageTitles[selected.value] || ['编辑方案', '修改无人值守方案并生成新的配置版本'])

function navigate(page) {
  selected.value = page
  location.hash = page
  if (['images', 'storage', 'drivers'].includes(page) && !openMenuKeys.value.includes('resources-menu')) {
    openMenuKeys.value = [...openMenuKeys.value, 'resources-menu']
  }
  if ((page.startsWith('profiles-') || page === 'pxe-menu') && !openMenuKeys.value.includes('profiles-menu')) {
    openMenuKeys.value = [...openMenuKeys.value, 'profiles-menu']
  }
  if ((page === 'plans' || page === 'plan-new' || /^plan-\d+$/.test(page)) && !openMenuKeys.value.includes('plans-menu')) {
    openMenuKeys.value = [...openMenuKeys.value, 'plans-menu']
  }
  if (page.startsWith('doc-') && !openMenuKeys.value.includes('docs')) {
    openMenuKeys.value = [...openMenuKeys.value, 'docs']
  }
  if (['overview', 'images', 'storage', 'drivers', 'profiles-windows', 'profiles-linux', 'pxe-menu', 'events'].includes(page)) reload()
}

const uploading = ref(false)
const uploadPercent = ref(0)
const uploadSpeed = ref(0)
const processingIso = ref(false)
const imageFile = ref(null)
const driverFile = ref(null)
const driverForm = ref({ name: '', scope: 'both', target_os: 'all', model_match: '' })
const uploadingDriver = ref(false)
const driverPercent = ref(0)
const processingDriver = ref(false)
const driverScopeNames = { both: 'WinPE + 目标系统', winpe: '仅 WinPE', target: '仅目标系统' }
const driverOsNames = { all: '全部 Windows', windows10: 'Windows 10', windows11: 'Windows 11', windows_server: 'Windows Server' }
const profile = ref({ name: '', image_id: undefined, version_id: undefined })
const winProfile = ref({ name: '', image_id: undefined, winpe_image_id: undefined, version_id: undefined, firmware: 'uefi', wim_index: 1, disk_number: 0, windows_gb: 0 })
const metrics = ref(null)
const networkRate = ref({ rx: 0, tx: 0 })
const trafficSamples = ref([])
const switching = ref(false)
const bootPassword = ref({ password: '', confirm: '' })
const whitelistText = ref('')
const savingWhitelist = ref(false)
const passwordForm = ref({ old: '', new: '', confirm: '' })
let previousNetwork = null
let lastActivity = Date.now()
let lastTouch = Date.now()
let touchPending = false

async function recordActivity() {
  lastActivity = Date.now()
  if (lastActivity - lastTouch < 300000 || touchPending) return
  touchPending = true
  try { await api('/session/touch'); lastTouch = Date.now() } catch { location.replace('/login') }
  finally { touchPending = false }
}
const gib = value => (value / 1024 ** 3).toFixed(1)
const speed = value => value >= 1048576 ? `${(value / 1048576).toFixed(1)} MiB/s` : `${(value / 1024).toFixed(1)} KiB/s`

const linuxKinds = ['ubuntu', 'centos', 'debian', 'kali', 'arch', 'deepin', 'uos']
const linuxImages = computed(() => state.value.images.filter(x => linuxKinds.includes(x.kind)))
const autoLinuxImages = computed(() => linuxImages.value.filter(x => x.kind === 'ubuntu' || ['ubuntu', 'anaconda', 'netboot', 'arch'].includes(x.boot_mode)))
const winpeImages = computed(() => state.value.images.filter(x => (x.kind === 'winpe' || x.kind === 'windows_iso') && x.boot_dir))
const wimImages = computed(() => state.value.images.filter(x => (x.kind === 'wim' || x.kind === 'windows_iso') && x.wim_path))
const windowsProfiles = computed(() => state.value.profiles.filter(x => x.kind === 'windows'))
const linuxProfiles = computed(() => state.value.profiles.filter(x => x.kind !== 'windows'))
const chosenWimImage = computed(() => wimImages.value.find(x => x.id === winProfile.value.image_id))
const chosenWimIndexes = computed(() => chosenWimImage.value?.wim_indexes || [])
function onWimImageChange() {
  winProfile.value.winpe_image_id = undefined
  const list = chosenWimImage.value?.wim_indexes || []
  if (list.length) winProfile.value.wim_index = list[0].index
}
const imageBadges = {
  ubuntu: ['Ubuntu 原版 ISO', 'green'],
  centos: ['CentOS 9 / RHEL 9 ISO', 'blue'],
  debian: ['Debian 镜像', 'cyan'],
  kali: ['Kali Linux 镜像', 'purple'],
  arch: ['Arch Linux ISO', 'arcoblue'],
  deepin: ['Deepin Live (NFS)', 'green'],
  uos: ['统信 UOS 镜像', 'orangered'],
  winpe: ['WinPE（wimboot）', 'purple'],
  windows_iso: ['Windows ISO（WinPE + WIM）', 'arcoblue'],
  wim: ['自定义 WIM/ESD', 'cyan'],
}
const linuxBootModeLabels = {
  ubuntu: 'HTTP ISO 直启',
  anaconda: 'HTTP 解压树 (inst.repo)',
  netboot: 'Netboot 在线安装',
  arch: 'HTTP 解压树 (archiso)',
  live_nfs: 'NFS 只读根挂载',
}
function onWinVersionChange(versionId) {
  const v = (state.value.windows_versions || []).find(x => x.id === versionId)
  if (!v) return
  if (v.firmware) winProfile.value.firmware = v.firmware
  if (v.image_index && !Number.isNaN(Number(v.image_index))) winProfile.value.wim_index = Number(v.image_index)
  if (v.disk !== null && v.disk !== '' && !Number.isNaN(Number(v.disk))) winProfile.value.disk_number = Number(v.disk)
  if (v.windows_gb !== null && v.windows_gb !== '' && !Number.isNaN(Number(v.windows_gb))) winProfile.value.windows_gb = Number(v.windows_gb)
}
const taskStatus = {
  boot_requested: ['已请求启动', 'gray'], config_fetched: ['已获取配置', 'arcoblue'], installing: ['安装中', 'orange'],
  installed: ['安装完成，等待重启', 'green'], first_boot: ['已完成首次启动', 'green'], failed: ['安装失败', 'red'],
}
const stageNames = {
  menu_selected: '选择启动项', config_fetched: '获取配置', installing: '开始安装', installed: '安装完成',
  first_boot: '首次启动完成', failed: '安装失败',
}
const auditActionNames = {
  login: '管理员登录', logout: '退出登录', change_password: '修改后台密码',
  save_version: '保存方案版本', delete_plan: '删除方案', delete_version: '删除方案版本',
  pxe_switch: '开关 PXE 服务', pxe_password_set: '设置 PXE 启动密码', pxe_password_change: '修改 PXE 启动密码', pxe_password_switch: '开关 PXE 启动密码',
  pxe_login: 'PXE 客户端认证成功', pxe_login_failed: 'PXE 客户端认证失败',
  image_upload: '上传镜像', image_delete: '删除镜像',
  pxe_import_image: '导入镜像', pxe_import_image_failed: '导入镜像失败', pxe_delete_image: '删除镜像',
  driver_upload: '上传驱动包', driver_delete: '删除驱动包',
  pxe_import_driver: '导入驱动包', pxe_update_driver: '更新驱动状态', pxe_delete_driver: '删除驱动包',
  profile_create: '创建启动配置', profile_delete: '删除启动配置',
  pxe_create_profile: '创建启动配置', pxe_profile_state: '切换启动配置状态', pxe_delete_profile: '删除启动配置',
  pxe_menu_update: '更新 PXE 菜单配置', pxe_menu_reset: '重置 PXE 菜单配置',
  access_whitelist_update: '更新访问 IP 白名单', log_retention_update: '更新日志保留时间', logs_purged: '清理过期日志',
  storage_add: '新增存储池', storage_add_failed: '新增存储池失败', storage_default: '切换默认存储池', storage_remount: '重新挂载存储池', storage_delete: '删除存储池',
}
const filteredTasks = computed(() => {
  const q = taskSearch.value.trim().toLowerCase()
  if (!q) return tasks.value
  return tasks.value.filter(t => [t.client_mac, t.client_ip, t.computer_name, t.profile_name, t.status, t.last_error].some(v => String(v || '').toLowerCase().includes(q)))
})
const filteredEvents = computed(() => {
  const q = eventSearch.value.trim().toLowerCase()
  if (!q) return events.value
  return events.value.filter(e => [e.client_mac, e.profile_name, e.stage, stageNames[e.stage]].some(v => String(v || '').toLowerCase().includes(q)))
})
const filteredAudit = computed(() => {
  const q = auditSearch.value.trim().toLowerCase()
  if (!q) return auditLogs.value
  return auditLogs.value.filter(a => [a.action, auditActionNames[a.action], a.detail].some(v => String(v || '').toLowerCase().includes(q)))
})
const chosenImage = computed(() => autoLinuxImages.value.find(x => x.id === profile.value.image_id))
const compatibleVersions = computed(() => {
  if (!chosenImage.value) return []
  const img = chosenImage.value
  return state.value.versions.filter(v => {
    const sys = v.system || 'ubuntu'
    if (img.kind === 'ubuntu') return sys === 'ubuntu' && v.ubuntu_version && img.name.includes(v.ubuntu_version)
    if (img.boot_mode === 'anaconda') return sys === 'centos'
    return sys === img.kind
  })
})

async function api(path, options = {}) {
  const response = await fetch(path, { credentials: 'same-origin', cache: 'no-store', ...options, headers: { 'X-CSRF-Token': state.value.csrf, ...(options.headers || {}) } })
  if (response.status === 401 || response.redirected) { location.replace('/login'); throw new Error('会话已失效') }
  if (!response.ok) { let detail = `请求失败 (${response.status})`; try { const data = await response.json(); detail = data.detail || detail } catch {} throw new Error(detail) }
  return response.headers.get('content-type')?.includes('application/json') ? response.json() : response.text()
}
async function reload() {
  try {
    state.value = await api('/api/platform/bootstrap')
    if (state.value.log_retention_days) logRetentionDays.value = Number(state.value.log_retention_days)
    whitelistText.value = (state.value.allowed_cidrs || []).join('\n')
    events.value = await api('/api/platform/events')
    tasks.value = await api('/api/platform/tasks')
    auditLogs.value = await api('/api/platform/audit')
    pxeMenuItems.value = await api('/api/platform/pxe-menu')
    await loadMetrics()
  }
  catch (error) { Message.error(String(error.message || error)) }
}
async function openTaskLogs(record) {
  activeTask.value = record
  logDrawerVisible.value = true
  loadingLogs.value = true
  try {
    const res = await api(`/api/platform/tasks/${record.id}/logs`)
    activeTask.value = { ...record, ...res.task }
    activeTaskLogs.value = res.logs || []
  } catch (error) { Message.error(String(error.message || error)) }
  finally { loadingLogs.value = false }
}
async function saveLogRetention() {
  const days = Number(logRetentionDays.value)
  if (!Number.isInteger(days) || days < 1 || days > 365) return Message.warning('日志保留天数须为 1–365 的整数')
  savingRetention.value = true
  try {
    const res = await api('/api/platform/log-retention', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ days }) })
    const total = (res.purged?.tasks || 0) + (res.purged?.task_logs || 0) + (res.purged?.events || 0) + (res.purged?.audit || 0)
    Message.success(`日志保留时间已更新为 ${res.days} 天${total ? `，并已清理 ${total} 条过期记录` : ''}`)
    await reload()
  } catch (error) { Message.error(String(error.message || error)) }
  finally { savingRetention.value = false }
}
async function purgeLogsNow() {
  purgingLogs.value = true
  try {
    const res = await api('/api/platform/logs/purge', { method: 'POST' })
    const total = (res.purged?.tasks || 0) + (res.purged?.task_logs || 0) + (res.purged?.events || 0) + (res.purged?.audit || 0)
    Message.success(total ? `已清理 ${total} 条超过 ${res.days} 天的过期记录` : `当前没有超过 ${res.days} 天的过期记录`)
    await reload()
  } catch (error) { Message.error(String(error.message || error)) }
  finally { purgingLogs.value = false }
}
async function loadMetrics() {
  const next = await api('/api/platform/metrics')
  if (previousNetwork && next.sampled_at > previousNetwork.sampled_at) {
    const elapsed = next.sampled_at - previousNetwork.sampled_at
    networkRate.value = { rx: Math.max(0, (next.rx_bytes - previousNetwork.rx_bytes) / elapsed), tx: Math.max(0, (next.tx_bytes - previousNetwork.tx_bytes) / elapsed) }
    trafficSamples.value = [...trafficSamples.value, { time: new Date().toLocaleTimeString('zh-CN', { hour12: false }), ...networkRate.value }].slice(-60)
  }
  previousNetwork = next
  metrics.value = next
}
async function setPxe(enabled) {
  switching.value = true
  try {
    await api('/api/platform/pxe', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled }) })
    Message.success(enabled ? '正在启动 PXE 服务' : '正在关闭 PXE 服务')
    await reload()
  } catch (error) { Message.error(String(error.message || error)) }
  finally { switching.value = false }
}
async function saveBootPassword() {
  if (bootPassword.value.password.length < 10) return Message.warning('PXE 密码至少 10 位')
  if (bootPassword.value.password !== bootPassword.value.confirm) return Message.warning('两次密码不一致')
  try {
    await api('/api/platform/boot-password', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ password: bootPassword.value.password }) })
    bootPassword.value = { password: '', confirm: '' }
    Message.success('PXE 启动密码已设置并开启；之前的启动授权已失效')
    await reload()
  } catch (error) { Message.error(String(error.message || error)) }
}
async function setBootPasswordEnabled(enabled) {
  try {
    await api('/api/platform/boot-password/switch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled }) })
    Message.success(enabled ? '已开启 PXE 启动密码保护' : '已关闭 PXE 启动密码（客户端可直接进入部署菜单）')
    await reload()
  } catch (error) { Message.error(String(error.message || error)) }
}
async function upload() {
  if (!imageFile.value) return Message.warning('先选择 ISO / WIM / ESD 镜像文件')
  const file = imageFile.value
  if (file.size > 20 * 1024 * 1024 * 1024) return Message.error('镜像超过 20 GiB 上限')
  uploading.value = true
  uploadPercent.value = 0
  uploadSpeed.value = 0
  processingIso.value = false
  try {
    const initRes = await api('/api/platform/images/uploads/init', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        filename: file.name,
        total_size: file.size,
        last_modified: file.lastModified || 0,
        pool_id: uploadPoolId.value ?? null,
      }),
    })
    let offset = initRes.offset || 0
    const chunkSize = initRes.chunk_size || (16 * 1024 * 1024)
    const poolHeader = String(initRes.pool_id ?? '')
    if (offset > 0 && offset < file.size) {
      Message.info(`检测到未完成上传，已从 ${(offset / 1024 / 1024).toFixed(1)} MiB 自动断点续传`)
      uploadPercent.value = Math.round(offset / file.size * 100)
    }
    let lastAt = performance.now()
    let lastBytes = offset
    while (offset < file.size) {
      const end = Math.min(offset + chunkSize, file.size)
      const slice = file.slice(offset, end)
      let attempt = 0
      while (true) {
        try {
          const res = await new Promise((resolve, reject) => {
            const xhr = new XMLHttpRequest()
            xhr.open('PUT', `/api/platform/images/uploads/${initRes.upload_id}`)
            xhr.setRequestHeader('X-CSRF-Token', state.value.csrf)
            xhr.setRequestHeader('X-Upload-Offset', String(offset))
            xhr.setRequestHeader('X-Storage-Pool', poolHeader)
            xhr.upload.onprogress = ev => {
              const totalLoaded = offset + ev.loaded
              const now = performance.now(), elapsed = (now - lastAt) / 1000
              if (elapsed > 0.3) {
                const instant = (totalLoaded - lastBytes) / elapsed
                uploadSpeed.value = uploadSpeed.value ? uploadSpeed.value * 0.7 + instant * 0.3 : instant
                lastBytes = totalLoaded
                lastAt = now
              }
              uploadPercent.value = Math.min(99, Math.round(totalLoaded / file.size * 100))
            }
            xhr.onerror = () => reject(new Error('分片上传网络中断'))
            xhr.onload = () => {
              let body; try { body = JSON.parse(xhr.responseText) } catch { body = {} }
              if (xhr.status >= 200 && xhr.status < 300) resolve(body)
              else reject(new Error(body.detail || `分片上传失败 (${xhr.status})`))
            }
            xhr.send(slice)
          })
          offset = res.offset
          break
        } catch (err) {
          attempt += 1
          if (attempt >= 3) throw err
          await new Promise(r => setTimeout(r, 1500))
        }
      }
    }
    uploadPercent.value = 100
    processingIso.value = true
    const result = await api(`/api/platform/images/uploads/${initRes.upload_id}/complete`, {
      method: 'POST',
      headers: { 'X-Storage-Pool': poolHeader },
    })
    const label = (imageBadges[result.kind] || [result.kind])[0]
    if (result.deduplicated) {
      Message.info(`${label} 已存在（SHA-256 相同），已直接复用现有记录`)
    } else {
      Message.success(`${label} 已保存到 ${result.host_path}`)
    }
    imageFile.value = null
    await reload()
  }
  catch (error) { Message.error(String(error.message || error)) }
  finally { uploading.value = false; processingIso.value = false }
}
async function createProfile() {
  if (!profile.value.name.trim()) return Message.warning('请填写启动项名称')
  if (!profile.value.image_id) return Message.warning('请先选择 Linux 镜像')
  if (!profile.value.version_id) return Message.warning('请选择对应的自动安装方案')
  const ver = state.value.versions.find(v => v.id === profile.value.version_id)
  const kind = ver?.system || 'ubuntu'
  try { await api('/api/platform/profiles', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...profile.value, kind }) }); Message.success('Linux 自动安装配置已创建'); profile.value = { name: '', image_id: undefined, version_id: undefined }; await reload() }
  catch (error) { Message.error(String(error.message || error)) }
}
async function createWinProfile() {
  if (!winProfile.value.name.trim()) return Message.warning('请填写启动项名称（例如 Win2022-GUI）')
  if (!winProfile.value.image_id) return Message.warning('请先选择 WIM/ESD 镜像或原版 Windows ISO')
  if (!chosenWimImage.value?.boot_dir && !winProfile.value.winpe_image_id) return Message.warning('部署独立 WIM/ESD 镜像时，请选择启动用 WinPE ISO')
  try {
    const body = { ...winProfile.value, kind: 'windows', version_id: winProfile.value.version_id || null, winpe_image_id: winProfile.value.winpe_image_id || null }
    await api('/api/platform/profiles', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    Message.success('Windows WIM 部署配置已创建')
    winProfile.value = { name: '', image_id: undefined, winpe_image_id: undefined, version_id: undefined, firmware: 'uefi', wim_index: 1, disk_number: 0, windows_gb: 0 }
    await reload()
  } catch (error) { Message.error(String(error.message || error)) }
}
async function toggleProfile(record) {
  try { await api(`/api/platform/profiles/${record.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled: !record.enabled }) }); await reload() }
  catch (error) { Message.error(String(error.message || error)) }
}
function deleteImage(record) {
  Modal.confirm({ title: '删除镜像', content: `确定删除“${record.name}”及服务器上的 ISO 和提取的引导文件？`, okText: '删除', okButtonProps: { status: 'danger' }, async onOk() {
    try { await api(`/api/platform/images/${record.id}`, { method: 'DELETE' }); Message.success('镜像已删除'); await reload() }
    catch (error) { Message.error(String(error.message || error)) }
  } })
}
function deleteProfile(record) {
  Modal.confirm({ title: '删除自动安装配置', content: `确定删除“${record.name}”的绑定？历史启动记录会保留。`, okText: '删除', okButtonProps: { status: 'danger' }, async onOk() {
    try { await api(`/api/platform/profiles/${record.id}`, { method: 'DELETE' }); Message.success('绑定已删除'); await reload() }
    catch (error) { Message.error(String(error.message || error)) }
  } })
}
async function uploadDriver() {
  if (!driverFile.value) return Message.warning('先选择 .zip 或 .7z 驱动压缩包')
  uploadingDriver.value = true
  driverPercent.value = 0
  processingDriver.value = false
  try {
    const result = await new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest()
      xhr.open('PUT', '/api/platform/drivers/raw')
      xhr.setRequestHeader('X-CSRF-Token', state.value.csrf)
      xhr.setRequestHeader('X-File-Name', encodeURIComponent(driverFile.value.name))
      xhr.setRequestHeader('X-Driver-Name', encodeURIComponent(driverForm.value.name || ''))
      xhr.setRequestHeader('X-Driver-Scope', driverForm.value.scope)
      xhr.setRequestHeader('X-Driver-OS', driverForm.value.target_os)
      xhr.setRequestHeader('X-Driver-Model', encodeURIComponent(driverForm.value.model_match || ''))
      xhr.upload.onprogress = e => { if (e.lengthComputable) driverPercent.value = Math.round(e.loaded / e.total * 100); if (driverPercent.value === 100) processingDriver.value = true }
      xhr.onerror = () => reject(new Error('驱动上传连接中断，请重试'))
      xhr.onload = () => { let body; try { body = JSON.parse(xhr.responseText) } catch { body = {} } if (xhr.status >= 200 && xhr.status < 300) resolve(body); else reject(new Error(body.detail || `上传失败 (${xhr.status})`)) }
      xhr.send(driverFile.value)
    })
    Message.success(`驱动包“${result.name}”已导入，自动识别 ${result.inf_total} 个 INF（存储 ${result.storage} / 网卡 ${result.network} / 显卡 ${result.graphics} / 其他 ${result.other}）`)
    driverFile.value = null
    driverForm.value = { name: '', scope: 'both', target_os: 'all', model_match: '' }
    await reload()
  } catch (error) { Message.error(String(error.message || error)) }
  finally { uploadingDriver.value = false; processingDriver.value = false }
}
async function toggleDriver(record) {
  try { await api(`/api/platform/drivers/${record.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled: !record.enabled }) }); await reload() }
  catch (error) { Message.error(String(error.message || error)) }
}
function deleteDriver(record) {
  Modal.confirm({ title: '删除驱动包', content: `确定删除驱动包“${record.name}”及其服务器文件？`, okText: '删除', okButtonProps: { status: 'danger' }, async onOk() {
    try { await api(`/api/platform/drivers/${record.id}`, { method: 'DELETE' }); Message.success('驱动包已删除'); await reload() }
    catch (error) { Message.error(String(error.message || error)) }
  } })
}
async function addStorage() {
  if (!storageForm.value.name.trim()) return Message.warning('请填写存储名称')
  if (!storageForm.value.target.trim()) return Message.warning('请填写存储路径或共享地址')
  savingStorage.value = true
  try {
    await api('/api/platform/storage', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(storageForm.value) })
    Message.success('存储池已挂载并添加成功')
    storageForm.value = { name: '', kind: 'local', target: '', username: '', password: '', options: '', set_default: false }
    await reload()
  } catch (error) { Message.error(String(error.message || error)) }
  finally { savingStorage.value = false }
}
async function setDefaultStorage(poolId) {
  try { await api(`/api/platform/storage/${poolId}/default`, { method: 'POST' }); Message.success('默认上传存储已更新'); await reload() }
  catch (error) { Message.error(String(error.message || error)) }
}
async function remountStorage(poolId) {
  try { await api(`/api/platform/storage/${poolId}/remount`, { method: 'POST' }); Message.success('存储池重新挂载成功'); await reload() }
  catch (error) { Message.error(String(error.message || error)) }
}
function deleteStorage(record) {
  Modal.confirm({
    title: '移除存储池',
    content: `确定卸载并移除存储池“${record.name}”（${record.target}）？不会删除外部磁盘上的原始数据。`,
    okText: '确认移除',
    okButtonProps: { status: 'danger' },
    async onOk() {
      try { await api(`/api/platform/storage/${record.id}`, { method: 'DELETE' }); Message.success('存储池已移除'); await reload() }
      catch (error) { Message.error(String(error.message || error)) }
    },
  })
}
function onPxeMenuChange(_data) {
  if (Array.isArray(_data)) pxeMenuItems.value = _data
}
async function savePxeMenu() {
  savingMenu.value = true
  try {
    const order = pxeMenuItems.value.map(x => x.key)
    const hidden = pxeMenuItems.value.filter(x => x.hidden).map(x => x.key)
    pxeMenuItems.value = await api('/api/platform/pxe-menu', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ order, hidden }),
    })
    Message.success('PXE 引导菜单配置已保存，客户端下次 PXE 启动立即生效')
  } catch (error) { Message.error(String(error.message || error)) }
  finally { savingMenu.value = false }
}
async function resetPxeMenu() {
  savingMenu.value = true
  try {
    pxeMenuItems.value = await api('/api/platform/pxe-menu/reset', { method: 'POST' })
    Message.success('已恢复默认 PXE 菜单顺序并显示全部项目')
  } catch (error) { Message.error(String(error.message || error)) }
  finally { savingMenu.value = false }
}
async function saveWhitelist() {
  savingWhitelist.value = true
  try {
    const res = await api('/api/platform/access-whitelist', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ cidrs: whitelistText.value }),
    })
    whitelistText.value = (res.cidrs || []).join('\n')
    Message.success(res.cidrs.length ? `IP 白名单已生效（${res.cidrs.length} 条网段）` : '已清空 IP 白名单（允许全部内网访问）')
    await reload()
  } catch (error) { Message.error(String(error.message || error)) }
  finally { savingWhitelist.value = false }
}
async function changePassword() {
  if (passwordForm.value.new !== passwordForm.value.confirm) return Message.warning('两次新密码不一致')
  try { await api('/api/account/password', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(passwordForm.value) }); Message.success('密码已修改，请重新登录'); location.replace('/login') }
  catch (error) { Message.error(String(error.message || error)) }
}

onMounted(() => {
  applyTheme(isDark.value)
  reload()
  setInterval(async () => { try { await loadMetrics(); if (selected.value === 'overview') state.value = await api('/api/platform/bootstrap') } catch {} }, 5000)
  addEventListener('hashchange', () => { selected.value = pageFromHash() })
  for (const event of ['pointerdown', 'keydown', 'scroll']) addEventListener(event, recordActivity, { passive: true })
  setInterval(() => { if (Date.now() - lastActivity >= 3600000) location.replace('/login') }, 30000)
  addEventListener('visibilitychange', () => { if (!document.hidden && Date.now() - lastActivity >= 3600000) location.replace('/login') })
})
</script>

<template>
  <a-layout class="app-shell">
    <a-layout-sider :width="244" class="app-sidebar">
      <div class="brand">
        <span class="brand-mark">◇</span>
        <span>PxeHub</span>
        <a-tag size="small" color="arcoblue" style="margin-left:auto">v0.0.2</a-tag>
      </div>
      <a-menu
        class="sidebar-menu"
        :selected-keys="[menuSelectedKey]"
        v-model:open-keys="openMenuKeys"
        @menu-item-click="navigate"
      >
        <a-menu-item key="overview"><template #icon><icon-dashboard /></template>部署概览</a-menu-item>
        <a-sub-menu key="resources-menu">
          <template #icon><icon-storage /></template>
          <template #title>资源管理</template>
          <a-menu-item key="images">镜像管理</a-menu-item>
          <a-menu-item key="storage">存储管理</a-menu-item>
          <a-menu-item key="drivers">驱动管理</a-menu-item>
        </a-sub-menu>
        <a-sub-menu key="profiles-menu">
          <template #icon><icon-apps /></template>
          <template #title>启动配置</template>
          <a-menu-item key="profiles-windows">Windows 启动配置</a-menu-item>
          <a-menu-item key="profiles-linux">Linux 启动配置</a-menu-item>
          <a-menu-item key="pxe-menu">PXE 引导菜单</a-menu-item>
        </a-sub-menu>
        <a-sub-menu key="plans-menu">
          <template #icon><icon-file /></template>
          <template #title>自动安装方案</template>
          <a-menu-item key="plans">方案列表</a-menu-item>
          <a-menu-item key="plan-new">新建方案</a-menu-item>
        </a-sub-menu>
        <a-menu-item key="events"><template #icon><icon-history /></template>任务与日志</a-menu-item>
        <a-sub-menu key="docs">
          <template #icon><icon-book /></template>
          <template #title>使用说明</template>
          <a-menu-item key="doc-quickstart">快速上手</a-menu-item>
          <a-menu-item key="doc-ubuntu">Linux 部署指南</a-menu-item>
          <a-menu-item key="doc-windows">Windows 部署指南</a-menu-item>
          <a-menu-item key="doc-drivers">驱动管理说明</a-menu-item>
          <a-menu-item key="doc-secureboot">UEFI 安全启动</a-menu-item>
          <a-menu-item key="doc-faq">常见问题与排错</a-menu-item>
        </a-sub-menu>
        <a-menu-item key="account"><template #icon><icon-settings /></template>系统与账户设置</a-menu-item>
      </a-menu>
      <div class="sidebar-footer">
        <form method="post" action="/logout">
          <input type="hidden" name="csrf" :value="state.csrf">
          <button class="side-logout" type="submit">
            <icon-poweroff /><span>退出登录</span>
          </button>
        </form>
      </div>
    </a-layout-sider>

    <a-layout-content>
      <div class="main-content">
        <div class="page-header">
          <div>
            <h1 class="page-title">{{ headerInfo[0] }}</h1>
            <div class="subtle">{{ headerInfo[1] }}</div>
          </div>
          <a-space>
            <a-tooltip :content="isDark ? '切换为白天模式' : '切换为黑夜模式'">
              <a-button @click="toggleTheme">
                <template #icon>
                  <icon-sun-fill v-if="isDark" />
                  <icon-moon-fill v-else />
                </template>
                {{ isDark ? '白天模式' : '黑夜模式' }}
              </a-button>
            </a-tooltip>
            <a-button @click="reload">
              <template #icon><icon-refresh /></template>
              刷新
            </a-button>
          </a-space>
        </div>

        <template v-if="selected==='overview'">
          <div class="stat-grid">
            <div class="stat">已导入镜像<strong>{{ state.images.length }}</strong></div>
            <div class="stat">启动配置<strong>{{ state.profiles.length }}</strong></div>
            <div class="stat">PXE 网络服务<strong>{{ state.pxe_active ? '运行中' : state.pxe_enabled ? '启动中' : '已关闭' }}</strong></div>
          </div>
          <div class="panel">
            <h2>PXE 服务开关</h2>
            <div class="pxe-switch-row">
              <a-switch :model-value="state.pxe_enabled" :loading="switching" @change="setPxe" />
              <span>{{ state.pxe_active ? 'ProxyDHCP / TFTP 正在监听' : state.pxe_enabled ? '正在等待服务启动' : 'ProxyDHCP / TFTP 已停止' }}</span>
            </div>
            <p class="hint">采用 ProxyDHCP + TFTP 模式，不影响现有路由器 DHCP 分配 IP；同时兼容 Legacy BIOS 与 UEFI（含安全启动 Secure Boot）。上传 Ubuntu / Windows / WinPE 镜像后即可直接从 PXE 菜单启动。</p>
          </div>
          <div class="panel">
            <div class="section-bar">
              <h2>PXE 启动密码</h2>
              <a-space>
                <a-switch :model-value="state.pxe_password_enabled" @change="setBootPasswordEnabled" />
                <a-tag :color="state.pxe_password_enabled ? 'green' : state.pxe_password_set ? 'gray' : 'orange'">{{ state.pxe_password_enabled ? '已开启' : state.pxe_password_set ? '已关闭' : '尚未设置' }}</a-tag>
              </a-space>
            </div>
            <p class="hint">可按需开关。开启后进入 Legacy BIOS（iPXE）与 UEFI Secure Boot（GRUB）部署菜单均需输入用户名 <code>admin</code> 与下方密码（至少 10 位）；本地硬盘启动无需密码。修改密码会使先前的启动授权立即失效。</p>
            <a-alert v-if="state.pxe_password_enabled && !state.pxe_grub_auth_ready" type="warning" style="margin-bottom:12px">检测到旧版 PXE 密码尚未生成 UEFI GRUB 校验哈希，请重新保存一次密码以启用 UEFI 安全启动菜单密码保护。</a-alert>
            <div class="inline-form">
              <a-input-password v-model="bootPassword.password" placeholder="设置新密码，至少 10 位" style="width:260px" />
              <a-input-password v-model="bootPassword.confirm" placeholder="再次输入新密码" style="width:260px" />
              <a-button type="primary" @click="saveBootPassword">保存并开启</a-button>
            </div>
          </div>
          <div v-if="metrics" class="resource-grid">
            <div class="panel resource"><h2>CPU</h2><strong>{{ metrics.cpu_percent.toFixed(1) }}%</strong><a-progress :percent="metrics.cpu_percent / 100" :show-text="false" /><p class="hint">{{ metrics.cpu_count }} 逻辑核心</p></div>
            <div class="panel resource"><h2>内存</h2><strong>{{ (metrics.memory_used / metrics.memory_total * 100).toFixed(1) }}%</strong><a-progress :percent="metrics.memory_used / metrics.memory_total" :show-text="false" /><p class="hint">{{ gib(metrics.memory_used) }} / {{ gib(metrics.memory_total) }} GiB</p></div>
            <div class="panel resource"><h2>数据盘</h2><strong>{{ (metrics.disk_used / metrics.disk_total * 100).toFixed(1) }}%</strong><a-progress :percent="metrics.disk_used / metrics.disk_total" :show-text="false" /><p class="hint">{{ gib(metrics.disk_used) }} / {{ gib(metrics.disk_total) }} GiB · /opt/ppp 数据卷</p></div>
            <div class="panel resource"><h2>网络 · {{ metrics.network_interface }}</h2><strong>{{ speed(networkRate.rx) }} ↓</strong><p class="hint">上传 {{ speed(networkRate.tx) }} ↑</p><p class="hint">累计接收 {{ gib(metrics.rx_bytes) }} GiB · 发送 {{ gib(metrics.tx_bytes) }} GiB</p></div>
          </div>
          <TrafficChart v-if="metrics" :samples="trafficSamples" :interface-name="metrics.network_interface" :dark="isDark" />
        </template>

        <template v-if="selected==='images'">
          <div class="panel">
            <h2>导入系统镜像</h2>
            <div class="inline-form">
              <input class="file-input" type="file" accept=".iso,.wim,.esd" @change="imageFile=$event.target.files?.[0] || null">
              <a-select v-model="uploadPoolId" placeholder="上传存储位置（默认）" allow-clear style="width:280px">
                <a-option v-for="p in (state.storage_pools || []).filter(x => x.mounted)" :key="p.id" :value="p.id">
                  {{ p.name }}{{ p.is_default ? '（默认）' : '' }} · 可用 {{ gib(p.free_bytes) }} GiB
                </a-option>
              </a-select>
              <a-button type="primary" :loading="uploading" @click="upload">上传并处理镜像</a-button>
            </div>
            <div v-if="uploading" style="margin-top:16px">
              <a-progress :percent="uploadPercent/100" />
              <p class="hint">{{ processingIso ? '上传完成，正在校验并提取引导文件…' : `正在上传 ${uploadPercent}% · ${speed(uploadSpeed)}` }}</p>
            </div>
            <p class="hint">• <strong>Ubuntu Server ISO</strong>（含 <code>ubuntu-XX.XX…live-server</code>）：自动提取内核与 initrd，立即可用于原版或自动安装。<br>• <strong>原版 Windows ISO</strong>（含 <code>boot.wim</code> 与 <code>install.wim/esd</code>）：自动提取 WinPE 引导文件与系统版本列表。<br>• <strong>自定义 WIM / ESD</strong>：上传后除可用于一键自动部署外，还自动通过只读 SMB 共享 <code>\\{{ state.smb_host || '服务器IP' }}\wim</code> 暴露原始文件名（账号 <code>pxe</code>），方便在微 PE / DISM++ 中直接挂载释放。</p>
          </div>
          <div class="panel">
            <h2>镜像列表</h2>
            <a-table :data="state.images" :pagination="false" :scroll="{ x: 'max-content' }" table-layout-fixed row-key="id">
              <template #columns>
                <a-table-column title="文件名" :width="280"><template #cell="{record}"><ExpandCell :text="record.name" /></template></a-table-column>
                <a-table-column title="类型" :width="195"><template #cell="{record}"><a-tag class="cell-nowrap" :color="(imageBadges[record.kind]||[])[1]||'gray'">{{ (imageBadges[record.kind]||[record.kind])[0] }}</a-tag></template></a-table-column>
                <a-table-column title="存储位置" :width="140"><template #cell="{record}"><a-tag class="cell-nowrap">{{ record.storage_pool_name || '默认本地存储' }}</a-tag></template></a-table-column>
                <a-table-column title="大小" :width="100"><template #cell="{record}"><span class="cell-nowrap">{{ (record.size/1024/1024/1024).toFixed(2) }} GiB</span></template></a-table-column>
                <a-table-column title="服务器保存路径" :width="280"><template #cell="{record}"><ExpandCell :text="record.host_path" /></template></a-table-column>
                <a-table-column title="SHA-256" :width="170"><template #cell="{record}"><a-typography-text class="cell-nowrap" :copyable="true">{{ record.sha256.slice(0,16) }}…</a-typography-text></template></a-table-column>
                <a-table-column title="操作" :width="85"><template #cell="{record}"><a-button size="small" status="danger" @click="deleteImage(record)">删除</a-button></template></a-table-column>
              </template>
            </a-table>
          </div>
        </template>

        <template v-if="selected==='storage'">
          <div class="panel">
            <h2>新增扩展存储（宿主机本地目录 / SMB / NFS）</h2>
            <a-form layout="vertical" :model="storageForm">
              <div class="plan-grid">
                <a-form-item label="存储名称" required><a-input v-model="storageForm.name" placeholder="例如：数据盘2 / 群晖NAS-ISO" maxlength="60" /></a-form-item>
                <a-form-item label="存储类型" required>
                  <a-select v-model="storageForm.kind">
                    <a-option value="local">宿主机本地目录（如额外硬盘挂载点）</a-option>
                    <a-option value="smb">SMB / CIFS 网络共享（Windows / NAS）</a-option>
                    <a-option value="nfs">NFS 网络共享（Linux / NAS）</a-option>
                  </a-select>
                </a-form-item>
                <a-form-item :label="storageForm.kind==='local'?'宿主机绝对路径':storageForm.kind==='smb'?'SMB 共享地址':'NFS 导出地址'" required>
                  <a-input v-model="storageForm.target" :placeholder="storageForm.kind==='local'?'例如：/data 或 /mnt/disk2/ppp':storageForm.kind==='smb'?'例如：//10.10.10.20/isos':'例如：10.10.10.20:/export/isos'" />
                </a-form-item>
                <a-form-item v-if="storageForm.kind==='smb'" label="SMB 用户名（匿名共享可留空）"><a-input v-model="storageForm.username" placeholder="例如：nasuser" /></a-form-item>
                <a-form-item v-if="storageForm.kind==='smb'" label="SMB 密码"><a-input-password v-model="storageForm.password" placeholder="SMB 访问密码" /></a-form-item>
                <a-form-item v-if="storageForm.kind!=='local'" label="附加挂载选项（可选）"><a-input v-model="storageForm.options" :placeholder="storageForm.kind==='smb'?'例如：vers=3.0,domain=WORKGROUP':'例如：vers=4'" /></a-form-item>
              </div>
              <a-space>
                <a-checkbox v-model="storageForm.set_default">设为默认上传存储</a-checkbox>
                <a-button type="primary" :loading="savingStorage" @click="addStorage">挂载并添加存储</a-button>
              </a-space>
            </a-form>
            <p class="hint">• 添加后立即生效，无需重启服务；容器重启后也会自动重新挂载。<br>• 挂载的存储池会自动同步到 HTTP 文件服务与只读 SMB（<code>\\{{ state.smb_host || '服务器IP' }}\wim</code>），可直接用于 PXE 装机与 WinPE 释放。</p>
          </div>
          <div class="panel">
            <h2>存储池列表</h2>
            <a-table :data="state.storage_pools" :pagination="false" :scroll="{ x: 'max-content' }" table-layout-fixed row-key="id">
              <template #columns>
                <a-table-column title="名称" :width="150"><template #cell="{record}"><a-space class="cell-nowrap"><span>{{ record.name }}</span><a-tag v-if="record.is_default" size="small" color="arcoblue">默认</a-tag></a-space></template></a-table-column>
                <a-table-column title="类型" :width="105"><template #cell="{record}"><a-tag class="cell-nowrap">{{ storageKindNames[record.kind] || record.kind }}</a-tag></template></a-table-column>
                <a-table-column title="路径 / 地址" :width="280"><template #cell="{record}"><ExpandCell :text="record.target" /></template></a-table-column>
                <a-table-column title="状态" :width="95"><template #cell="{record}"><a-tag class="cell-nowrap" :color="record.mounted?'green':'red'">{{ record.mounted ? '已挂载' : '未挂载' }}</a-tag></template></a-table-column>
                <a-table-column title="容量使用" :width="210">
                  <template #cell="{record}">
                    <div v-if="record.mounted && record.total_bytes > 0" style="min-width:170px">
                      <a-progress :percent="record.used_bytes / record.total_bytes" size="small" :show-text="false" />
                      <div class="subtle" style="font-size:12px">可用 {{ gib(record.free_bytes) }} / 总 {{ gib(record.total_bytes) }} GiB</div>
                    </div>
                    <span v-else class="subtle">-</span>
                  </template>
                </a-table-column>
                <a-table-column title="镜像数" :width="80"><template #cell="{record}"><span class="cell-nowrap">{{ record.image_count || 0 }}</span></template></a-table-column>
                <a-table-column title="操作" :width="220">
                  <template #cell="{record}">
                    <a-space class="cell-nowrap">
                      <a-button v-if="!record.is_default && record.mounted" size="small" @click="setDefaultStorage(record.id)">设为默认</a-button>
                      <a-button v-if="record.id !== 0 && !record.mounted" size="small" type="outline" @click="remountStorage(record.id)">重新挂载</a-button>
                      <a-button v-if="record.id !== 0" size="small" status="danger" @click="deleteStorage(record)">移除</a-button>
                    </a-space>
                  </template>
                </a-table-column>
              </template>
            </a-table>
          </div>
        </template>

        <template v-if="selected==='drivers'">
          <div class="panel">
            <h2>上传驱动包（.zip / .7z，自动识别 INF 分类）</h2>
            <div class="inline-form">
              <input class="file-input" type="file" accept=".zip,.7z" @change="driverFile=$event.target.files?.[0] || null">
              <a-input v-model="driverForm.name" placeholder="驱动包名称（留空使用文件名）" style="width:220px" />
              <a-select v-model="driverForm.scope" style="width:170px">
                <a-option value="both">WinPE + 目标系统</a-option>
                <a-option value="winpe">仅 WinPE</a-option>
                <a-option value="target">仅目标系统</a-option>
              </a-select>
              <a-select v-model="driverForm.target_os" style="width:160px">
                <a-option value="all">全部 Windows</a-option>
                <a-option value="windows10">Windows 10</a-option>
                <a-option value="windows11">Windows 11</a-option>
                <a-option value="windows_server">Windows Server</a-option>
              </a-select>
              <a-input v-model="driverForm.model_match" placeholder="机型匹配关键词（可选，如 QEMU,OptiPlex）" style="width:280px" />
              <a-button type="primary" :loading="uploadingDriver" @click="uploadDriver">上传并解析驱动</a-button>
            </div>
            <div v-if="uploadingDriver" style="margin-top:16px">
              <a-progress :percent="driverPercent/100" />
              <p class="hint">{{ processingDriver ? '上传完成，正在扫描 INF 并自动分类…' : `正在上传 ${driverPercent}%` }}</p>
            </div>
            <p class="hint">• 将所需驱动（存储、网卡、显卡、芯片组等）打包为 <code>.zip</code> 或 <code>.7z</code> 上传，默认对所有匹配机器生效，也可在 Windows 方案中按需多选指定。<br>• WinPE 阶段自动热加载<strong>存储与网卡</strong>驱动；目标系统阶段使用 <code>DISM /Add-Driver /Recurse</code> 离线注入全部分类驱动，多包独立目录隔离互不覆盖。</p>
          </div>
          <div class="panel">
            <h2>驱动包列表</h2>
            <a-table :data="state.drivers" :pagination="false" row-key="id">
              <template #columns>
                <a-table-column title="名称" data-index="name" />
                <a-table-column title="自动识别驱动"><template #cell="{record}"><a-space wrap>
                  <a-tag v-if="record.storage_count" color="arcoblue">存储 {{ record.storage_count }}</a-tag>
                  <a-tag v-if="record.network_count" color="green">网卡 {{ record.network_count }}</a-tag>
                  <a-tag v-if="record.graphics_count" color="purple">显卡 {{ record.graphics_count }}</a-tag>
                  <a-tag v-if="record.other_count" color="gray">其他 {{ record.other_count }}</a-tag>
                </a-space></template></a-table-column>
                <a-table-column title="作用阶段"><template #cell="{record}">{{ driverScopeNames[record.scope]||record.scope }}</template></a-table-column>
                <a-table-column title="适用系统"><template #cell="{record}">{{ driverOsNames[record.target_os]||record.target_os }}</template></a-table-column>
                <a-table-column title="机型匹配"><template #cell="{record}">{{ record.model_match || '不限机型' }}</template></a-table-column>
                <a-table-column title="大小"><template #cell="{record}">{{ (record.size/1024/1024).toFixed(1) }} MiB</template></a-table-column>
                <a-table-column title="状态"><template #cell="{record}"><a-tag :color="record.enabled?'green':'gray'">{{ record.enabled?'启用':'停用' }}</a-tag></template></a-table-column>
                <a-table-column title="操作"><template #cell="{record}"><a-space><a-button size="small" @click="toggleDriver(record)">{{ record.enabled?'停用':'启用' }}</a-button><a-button size="small" status="danger" @click="deleteDriver(record)">删除</a-button></a-space></template></a-table-column>
              </template>
            </a-table>
          </div>
        </template>

        <template v-if="selected==='profiles-windows'">
          <div class="panel">
            <h2>Windows 原版 / WinPE 直接启动（手动交互）</h2>
            <a-alert type="success">上传原版 Windows ISO 后自动出现 <code>[Windows Original]</code>（只读 SMB 挂载 + 自动加载驱动，进入原版蓝色图形安装界面）；上传纯 WinPE ISO 后自动出现 <code>[WinPE]</code>。在 BIOS 与 UEFI（含安全启动）下均可直接启动。</a-alert>
            <a-table :data="winpeImages" :pagination="false" :scroll="{ x: 'max-content' }" table-layout-fixed row-key="id" style="margin-top:16px">
              <template #columns>
                <a-table-column title="ISO 文件" :width="340"><template #cell="{record}"><ExpandCell :text="record.name" /></template></a-table-column>
                <a-table-column title="包含版本" :width="380"><template #cell="{record}"><ExpandCell :text="(record.wim_indexes||[]).length ? record.wim_indexes.map(x=>`${x.index}:${x.name}`).join(' / ') : '-'" /></template></a-table-column>
                <a-table-column title="启动方式" :width="230"><template #cell="{record}"><a-tag class="cell-nowrap" :color="record.kind==='windows_iso'?'arcoblue':'purple'">{{ record.kind==='windows_iso'?'原版图形安装（SMB + 自动驱动）':'wimboot · WinPE' }}</a-tag></template></a-table-column>
              </template>
            </a-table>
          </div>

          <div class="panel">
            <h2>创建 Windows 全自动部署配置（一键清盘 + WIM 展开）</h2>
            <div class="inline-form">
              <a-input v-model="winProfile.name" placeholder="* 启动项名称，如 Win2022-UEFI" style="width:220px" />
              <a-select v-model="winProfile.image_id" placeholder="* 选择 WIM/ESD 或原版 Windows ISO" style="width:280px" @change="onWimImageChange">
                <a-option v-for="i in wimImages" :key="i.id" :value="i.id">{{ i.name }}</a-option>
              </a-select>
              <a-select v-model="winProfile.winpe_image_id" :placeholder="chosenWimImage?.boot_dir?'WinPE（留空使用自身）':'* 选择启动用 WinPE ISO'" allow-clear style="width:240px">
                <a-option v-for="w in winpeImages" :key="w.id" :value="w.id">{{ w.name }}</a-option>
              </a-select>
              <a-select v-model="winProfile.version_id" placeholder="可选：绑定 Windows 无人值守方案" allow-clear style="width:260px" @change="onWinVersionChange">
                <a-option v-for="v in state.windows_versions" :key="v.id" :value="v.id">{{ v.plan_name }} · {{ v.system }} · v{{ v.id }}</a-option>
              </a-select>
              <a-select v-if="chosenWimIndexes.length" v-model="winProfile.wim_index" placeholder="* 选择映像版本" style="width:320px">
                <a-option v-for="item in chosenWimIndexes" :key="item.index" :value="item.index">{{ item.index }} · {{ item.name || ('Index ' + item.index) }}</a-option>
              </a-select>
              <a-input-number v-else v-model="winProfile.wim_index" :min="1" :max="99" style="width:130px" placeholder="映像索引"><template #prefix>Index</template></a-input-number>
              <template v-if="!winProfile.version_id">
                <a-select v-model="winProfile.firmware" style="width:130px">
                  <a-option value="uefi">UEFI / GPT</a-option>
                  <a-option value="bios">BIOS / MBR</a-option>
                </a-select>
                <a-input-number v-model="winProfile.disk_number" :min="0" :max="99" style="width:130px" placeholder="磁盘号"><template #prefix>Disk</template></a-input-number>
                <a-input-number v-model="winProfile.windows_gb" :min="0" :max="2048" style="width:160px" placeholder="0=整盘"><template #prefix>C盘GB</template></a-input-number>
              </template>
              <a-tag v-else color="arcoblue" style="height:32px;line-height:30px">跟随方案：{{ (winProfile.firmware||'uefi').toUpperCase() }} · Disk {{ winProfile.disk_number }} · {{ winProfile.windows_gb > 0 ? `C:${winProfile.windows_gb}G+D` : '整盘 C:' }}</a-tag>
              <a-tooltip :content="!winProfile.name.trim() ? '请先填写启动项名称' : !winProfile.image_id ? '请先选择目标镜像' : '创建 Windows 部署配置'">
                <a-button type="primary" @click="createWinProfile">创建</a-button>
              </a-tooltip>
            </div>
            <p class="hint">带 <span style="color:rgb(var(--danger-6))">*</span> 为必填项；自动配置按固件隔离显示（UEFI 仅显示 UEFI 配置，BIOS 仅显示 BIOS 配置）。<br>• <strong>无人值守方案留空</strong>：一键清盘恢复模式，保留镜像内原有应答文件（适合 Easy Sysprep 等封装镜像）。<br>• <strong>绑定 Windows 方案</strong>：全自动无人值守，写入动态计算机名、账户密码、静态/DHCP 网络、禁用 IPv6、加域与安装后 PowerShell 脚本。<br>• <strong>C 盘 GB &gt; 0</strong> 时剩余空间自动划分为 D 盘；设为 <code>0</code> 时整盘给 C 盘。</p>
          </div>

          <div class="panel">
            <h2>Windows 自动部署启动项</h2>
            <a-table :data="windowsProfiles" :pagination="false" :scroll="{ x: 'max-content' }" table-layout-fixed row-key="id">
              <template #columns>
                <a-table-column title="名称" :width="140"><template #cell="{record}"><ExpandCell :text="record.name" /></template></a-table-column>
                <a-table-column title="类型" :width="135"><template #cell="{record}"><a-tag class="cell-nowrap" :color="record.version_id?'arcoblue':'cyan'">{{ record.version_id?'Windows Auto':'Windows WIM' }}</a-tag></template></a-table-column>
                <a-table-column title="固件" :width="85"><template #cell="{record}"><a-tag class="cell-nowrap">{{ (record.firmware||'uefi').toUpperCase() }}</a-tag></template></a-table-column>
                <a-table-column title="镜像" :width="300"><template #cell="{record}"><ExpandCell :text="record.image_name" /></template></a-table-column>
                <a-table-column title="方案 / 参数" :width="230"><template #cell="{record}"><ExpandCell :text="(record.version_id?`方案 v${record.version_id}`:'保留原封装') + ` · Index ${record.wim_index} · Disk ${record.disk_number}` + (record.windows_gb?` · C:${record.windows_gb}G+D`:'')" /></template></a-table-column>
                <a-table-column title="状态" :width="85"><template #cell="{record}"><a-tag class="cell-nowrap" :color="record.enabled?'green':'gray'">{{ record.enabled?'启用':'停用' }}</a-tag></template></a-table-column>
                <a-table-column title="操作" :width="145"><template #cell="{record}"><a-space class="cell-nowrap"><a-button size="small" @click="toggleProfile(record)">{{ record.enabled?'停用':'启用' }}</a-button><a-button size="small" status="danger" @click="deleteProfile(record)">删除</a-button></a-space></template></a-table-column>
              </template>
            </a-table>
          </div>
        </template>

        <template v-if="selected==='profiles-linux'">
          <div class="panel">
            <h2>Linux 原版镜像直接启动（手动交互）</h2>
            <a-alert type="success">支持 Ubuntu、CentOS 9+、Debian、Kali、Arch、Deepin 与统信 UOS。非 Ubuntu 内核已在导入时自动使用 PxeHub MOK 密钥签名；Deepin / UOS Live 镜像自动通过只读 NFS 挂载启动。</a-alert>
            <a-table :data="linuxImages" :pagination="false" :scroll="{ x: 'max-content' }" table-layout-fixed row-key="id" style="margin-top:16px">
              <template #columns>
                <a-table-column title="镜像文件名" :width="380"><template #cell="{record}"><ExpandCell :text="record.name" /></template></a-table-column>
                <a-table-column title="发行版" :width="175"><template #cell="{record}"><a-tag class="cell-nowrap" :color="(imageBadges[record.kind]||[])[1]||'green'">{{ (imageBadges[record.kind]||[record.kind])[0] }}</a-tag></template></a-table-column>
                <a-table-column title="引导模式" :width="190"><template #cell="{record}"><a-tag class="cell-nowrap">{{ linuxBootModeLabels[record.boot_mode] || '原版安装' }}</a-tag></template></a-table-column>
              </template>
            </a-table>
          </div>

          <div class="panel">
            <h2>创建 Linux 全自动无人值守绑定</h2>
            <div class="inline-form">
              <a-input v-model="profile.name" placeholder="* 启动项名称，如 CentOS9-UEFI" style="width:260px" />
              <a-select v-model="profile.image_id" placeholder="* 选择 Linux 镜像" style="width:300px" @change="profile.version_id=undefined">
                <a-option v-for="i in autoLinuxImages" :key="i.id" :value="i.id">{{ i.name }}</a-option>
              </a-select>
              <a-select v-model="profile.version_id" placeholder="* 选择匹配方案" style="width:300px">
                <a-option v-for="v in compatibleVersions" :key="v.id" :value="v.id">{{ v.plan_name }} · {{ v.ubuntu_version || v.system }} · 版本 {{ v.id }}</a-option>
              </a-select>
              <a-tooltip :content="!profile.name.trim() ? '请先填写启动项名称' : !profile.image_id ? '请先选择 Linux 镜像' : !profile.version_id ? '请先选择匹配方案' : '创建 Linux 自动安装配置'">
                <a-button type="primary" @click="createProfile">创建</a-button>
              </a-tooltip>
            </div>
            <a-alert v-if="chosenImage && !compatibleVersions.length" type="warning" style="margin-top:16px">该镜像暂无匹配的自动安装方案，请先到「自动安装方案 → 新建方案」创建对应系统方案。</a-alert>
            <p class="hint">带 <span style="color:rgb(var(--danger-6))">*</span> 为必填项；支持 Ubuntu (Autoinstall)、CentOS 9 / UOS 服务器版 (Kickstart)、Debian / Kali (Preseed) 与 Arch (自动脚本，需联网)。Deepin / UOS 桌面版通过上方原版交互（NFS）直接启动。</p>
          </div>

          <div class="panel">
            <h2>Linux 自动部署启动项</h2>
            <a-table :data="linuxProfiles" :pagination="false" :scroll="{ x: 'max-content' }" table-layout-fixed row-key="id">
              <template #columns>
                <a-table-column title="名称" :width="140"><template #cell="{record}"><ExpandCell :text="record.name" /></template></a-table-column>
                <a-table-column title="类型" :width="140"><template #cell="{record}"><a-tag class="cell-nowrap" color="green">{{ (record.kind||'ubuntu').toUpperCase() }} Auto</a-tag></template></a-table-column>
                <a-table-column title="固件" :width="85"><template #cell="{record}"><a-tag class="cell-nowrap">{{ (record.firmware||'uefi').toUpperCase() }}</a-tag></template></a-table-column>
                <a-table-column title="镜像" :width="340"><template #cell="{record}"><ExpandCell :text="record.image_name" /></template></a-table-column>
                <a-table-column title="方案版本" :width="110"><template #cell="{record}"><span class="cell-nowrap">版本 {{ record.version_id }}</span></template></a-table-column>
                <a-table-column title="状态" :width="85"><template #cell="{record}"><a-tag class="cell-nowrap" :color="record.enabled?'green':'gray'">{{ record.enabled?'启用':'停用' }}</a-tag></template></a-table-column>
                <a-table-column title="操作" :width="145"><template #cell="{record}"><a-space class="cell-nowrap"><a-button size="small" @click="toggleProfile(record)">{{ record.enabled?'停用':'启用' }}</a-button><a-button size="small" status="danger" @click="deleteProfile(record)">删除</a-button></a-space></template></a-table-column>
              </template>
            </a-table>
          </div>
        </template>

        <template v-if="selected==='pxe-menu'">
          <div class="panel">
            <div class="section-bar" style="margin-bottom: 12px">
              <h2>PXE 引导菜单编排</h2>
              <a-space>
                <a-button :loading="savingMenu" @click="resetPxeMenu">恢复默认</a-button>
                <a-button type="primary" :loading="savingMenu" @click="savePxeMenu">保存菜单配置</a-button>
              </a-space>
            </div>
            <a-alert type="info" style="margin-bottom: 16px">
              按住每行左侧的拖拽手柄即可自由拖拽调整 PXE 菜单展示顺序，或通过开关隐藏暂不希望暴露的镜像/配置项。点击「保存菜单配置」后立即作用于 BIOS (iPXE) 与 UEFI (GRUB)；固件隔离规则与“默认启动本地硬盘”安全保护保持生效。
            </a-alert>
            <a-table
              :data="pxeMenuItems"
              row-key="key"
              :pagination="false"
              :table-layout-fixed="true"
              :draggable="{ type: 'handle', width: 46 }"
              :scroll="{ x: 860 }"
              @change="onPxeMenuChange"
            >
              <template #columns>
                <a-table-column title="顺序" :width="70">
                  <template #cell="{ rowIndex }"><span class="cell-nowrap">#{{ rowIndex + 1 }}</span></template>
                </a-table-column>
                <a-table-column title="菜单显示名称" :width="380">
                  <template #cell="{ record }"><ExpandCell :text="`${record.label} ${record.tag}`" /></template>
                </a-table-column>
                <a-table-column title="标签" :width="155">
                  <template #cell="{ record }"><a-tag class="cell-nowrap" color="arcoblue">{{ record.tag }}</a-tag></template>
                </a-table-column>
                <a-table-column title="适用固件" :width="145">
                  <template #cell="{ record }">
                    <a-tag class="cell-nowrap" :color="record.firmware==='both'?'green':record.firmware==='uefi'?'purple':'orange'">
                      {{ menuFirmwareNames[record.firmware] || record.firmware }}
                    </a-tag>
                  </template>
                </a-table-column>
                <a-table-column title="是否显示" :width="110">
                  <template #cell="{ record }">
                    <a-switch :model-value="!record.hidden" @change="v => { record.hidden = !v }" checked-text="显示" unchecked-text="隐藏" />
                  </template>
                </a-table-column>
              </template>
            </a-table>
          </div>
        </template>

        <template v-if="selected==='events'">
          <div class="panel">
            <div class="section-bar">
              <h2>日志保留策略</h2>
              <a-space>
                <a-input-number v-model="logRetentionDays" :min="1" :max="365" style="width:160px">
                  <template #prefix>保留</template>
                  <template #suffix>天</template>
                </a-input-number>
                <a-button type="primary" :loading="savingRetention" @click="saveLogRetention">保存策略</a-button>
                <a-button :loading="purgingLogs" @click="purgeLogsNow">立即清理过期日志</a-button>
              </a-space>
            </div>
            <p class="hint" style="margin-top:0">系统每小时自动清理早于 <strong>{{ state.log_retention_days || 30 }} 天</strong> 的部署任务、任务日志、客户端启动记录与审计记录（支持手动设置 1–365 天，防止数据库无限增长）。</p>
          </div>

          <div class="panel">
            <a-tabs default-active-key="tasks">
              <a-tab-pane key="tasks" :title="`部署任务与日志 (${tasks.length})`">
                <div class="section-bar" style="margin-top:8px">
                  <a-input v-model="taskSearch" allow-clear placeholder="搜索 MAC / IP / 计算机名 / 配置 / 状态" style="width:340px" />
                </div>
                <a-table :data="filteredTasks" :pagination="{pageSize:20}" :scroll="{ x: 'max-content' }" table-layout-fixed row-key="id">
                  <template #columns>
                    <a-table-column title="开始时间" :width="175"><template #cell="{record}"><span class="cell-nowrap">{{ new Date(record.started_at*1000).toLocaleString('zh-CN') }}</span></template></a-table-column>
                    <a-table-column title="配置" :width="130"><template #cell="{record}"><ExpandCell :text="record.profile_name || '-'" /></template></a-table-column>
                    <a-table-column title="计算机名" :width="150"><template #cell="{record}"><span class="cell-nowrap">{{ record.computer_name || '-' }}</span></template></a-table-column>
                    <a-table-column title="机型" :width="220"><template #cell="{record}"><ExpandCell :text="record.client_model || '-'" /></template></a-table-column>
                    <a-table-column title="MAC" :width="155"><template #cell="{record}"><span class="cell-nowrap">{{ record.client_mac }}</span></template></a-table-column>
                    <a-table-column title="客户端 IP" :width="130"><template #cell="{record}"><span class="cell-nowrap">{{ record.client_ip || '-' }}</span></template></a-table-column>
                    <a-table-column title="状态" :width="135"><template #cell="{record}">
                      <a-tooltip v-if="record.last_error" :content="record.last_error">
                        <a-tag class="cell-nowrap" :color="(taskStatus[record.status]||[])[1]||'gray'">{{ (taskStatus[record.status]||[record.status])[0] }}</a-tag>
                      </a-tooltip>
                      <a-tag v-else class="cell-nowrap" :color="(taskStatus[record.status]||[])[1]||'gray'">{{ (taskStatus[record.status]||[record.status])[0] }}</a-tag>
                    </template></a-table-column>
                    <a-table-column title="操作" :width="105"><template #cell="{record}">
                      <a-button size="small" class="cell-nowrap" @click="openTaskLogs(record)">日志 ({{ record.log_count || 0 }})</a-button>
                    </template></a-table-column>
                  </template>
                </a-table>
                <p class="hint">WinPE 下载镜像与驱动时会自动重试最多 3 次并上报步骤日志；点击「日志」可查看该任务完整执行时间线。</p>
              </a-tab-pane>

              <a-tab-pane key="boot" :title="`客户端启动记录 (${events.length})`">
                <div class="section-bar" style="margin-top:8px">
                  <a-input v-model="eventSearch" allow-clear placeholder="搜索 MAC / 配置 / 阶段" style="width:300px" />
                </div>
                <a-table :data="filteredEvents" :pagination="{pageSize:20}" :scroll="{ x: 'max-content' }" row-key="id">
                  <template #columns>
                    <a-table-column title="时间"><template #cell="{record}"><span class="cell-nowrap">{{ new Date(record.created_at*1000).toLocaleString('zh-CN') }}</span></template></a-table-column>
                    <a-table-column title="MAC"><template #cell="{record}"><span class="cell-nowrap">{{ record.client_mac }}</span></template></a-table-column>
                    <a-table-column title="配置"><template #cell="{record}"><span class="cell-nowrap">{{ record.profile_name || '-' }}</span></template></a-table-column>
                    <a-table-column title="阶段"><template #cell="{record}"><a-tag class="cell-nowrap" :color="record.stage==='failed'?'red':record.stage==='retry_requested'?'orange':'arcoblue'">{{ stageNames[record.stage]||record.stage }}</a-tag></template></a-table-column>
                  </template>
                </a-table>
              </a-tab-pane>

              <a-tab-pane key="audit" :title="`系统审计记录 (${auditLogs.length})`">
                <div class="section-bar" style="margin-top:8px">
                  <a-input v-model="auditSearch" allow-clear placeholder="搜索操作类型或详情" style="width:300px" />
                </div>
                <a-table :data="filteredAudit" :pagination="{pageSize:20}" :scroll="{ x: 'max-content' }" table-layout-fixed row-key="id">
                  <template #columns>
                    <a-table-column title="时间" :width="180"><template #cell="{record}"><span class="cell-nowrap">{{ new Date(record.created_at*1000).toLocaleString('zh-CN') }}</span></template></a-table-column>
                    <a-table-column title="操作" :width="170"><template #cell="{record}"><a-tag class="cell-nowrap">{{ auditActionNames[record.action] || record.action }}</a-tag></template></a-table-column>
                    <a-table-column title="详情" :width="480"><template #cell="{record}"><ExpandCell :text="record.detail" /></template></a-table-column>
                  </template>
                </a-table>
              </a-tab-pane>
            </a-tabs>
          </div>

          <a-drawer v-model:visible="logDrawerVisible" :width="680" :title="activeTask ? `任务 #${activeTask.id} 日志 · ${activeTask.client_mac}` : '任务日志'" :footer="false">
            <div v-if="activeTask" style="margin-bottom:16px">
              <a-space wrap>
                <a-tag :color="(taskStatus[activeTask.status]||[])[1]||'gray'">{{ (taskStatus[activeTask.status]||[activeTask.status])[0] }}</a-tag>
                <a-tag v-if="activeTask.computer_name">主机名：{{ activeTask.computer_name }}</a-tag>
                <a-button size="small" :loading="loadingLogs" @click="openTaskLogs(activeTask)">刷新日志</a-button>
              </a-space>
              <a-alert v-if="activeTask.last_error" type="error" style="margin-top:12px">最近错误：{{ activeTask.last_error }}</a-alert>
            </div>
            <a-table :data="activeTaskLogs" :loading="loadingLogs" :pagination="false" :scroll="{ x: 'max-content' }" table-layout-fixed row-key="id" size="small">
              <template #columns>
                <a-table-column title="时间" :width="165"><template #cell="{record}"><span class="cell-nowrap">{{ new Date(record.created_at*1000).toLocaleString('zh-CN') }}</span></template></a-table-column>
                <a-table-column title="级别" :width="72"><template #cell="{record}"><a-tag class="cell-nowrap" size="small" :color="record.level==='error'?'red':record.level==='warn'?'orange':'green'">{{ record.level }}</a-tag></template></a-table-column>
                <a-table-column title="来源" :width="90"><template #cell="{record}"><span class="cell-nowrap">{{ record.source }}</span></template></a-table-column>
                <a-table-column title="内容" :width="300"><template #cell="{record}"><ExpandCell :text="record.message" /></template></a-table-column>
              </template>
            </a-table>
          </a-drawer>
        </template>

        <PlanWorkspace
          v-if="selected==='plans'||selected==='plan-new'||/^plan-\d+$/.test(selected)"
          :key="selected"
          :api="api"
          :start-new="selected==='plan-new'"
          :start-id="/^plan-\d+$/.test(selected)?Number(selected.slice(5)):null"
          @saved="reload"
          @deleted="reload"
        />

        <DocsWorkspace v-if="selected.startsWith('doc-')" :section="selected" />

        <template v-if="selected==='account'">
          <div class="panel" style="max-width:620px">
            <h2>文件与共享 IP 网段白名单</h2>
            <a-textarea v-model="whitelistText" :auto-size="{ minRows: 3, maxRows: 8 }" placeholder="每行一个 IP 或网段（留空表示不限制），例如：&#10;192.168.1.0/24&#10;10.10.0.0/16" />
            <div style="margin-top:12px">
              <a-button type="primary" :loading="savingWhitelist" @click="saveWhitelist">保存并热生效</a-button>
            </div>
            <p class="hint">同时作用于 HTTP 文件服务（8000 端口）、只读 SMB 共享（445 端口）与只读 NFS 共享（2049 端口），保存后 2 秒内自动热生效，无需重启容器；本机回环地址始终放行。</p>
          </div>
          <div class="panel" style="max-width:620px">
            <h2>日志保留时间设置</h2>
            <div class="inline-form">
              <a-input-number v-model="logRetentionDays" :min="1" :max="365" style="width:180px">
                <template #prefix>保留</template>
                <template #suffix>天</template>
              </a-input-number>
              <a-button type="primary" :loading="savingRetention" @click="saveLogRetention">保存保留策略</a-button>
              <a-button :loading="purgingLogs" @click="purgeLogsNow">立即清理过期日志</a-button>
            </div>
            <p class="hint">超过设定天数的部署任务、任务日志、客户端启动记录与审计记录会自动清理（范围 1–365 天，默认 30 天），避免日志无限堆积。</p>
          </div>
          <div class="panel" style="max-width:620px">
            <h2>修改管理员密码</h2>
            <a-form layout="vertical" :model="passwordForm">
              <a-form-item label="当前密码" required><a-input-password v-model="passwordForm.old" autocomplete="current-password" /></a-form-item>
              <a-form-item label="新密码" required><a-input-password v-model="passwordForm.new" autocomplete="new-password" /></a-form-item>
              <a-form-item label="确认新密码" required><a-input-password v-model="passwordForm.confirm" autocomplete="new-password" /></a-form-item>
              <a-button type="primary" @click="changePassword">修改密码</a-button>
            </a-form>
            <p class="hint">修改成功后需要重新登录。忘记密码可在「使用说明 → 常见问题与排错」查看宿主机重置命令。</p>
          </div>
        </template>
      </div>
    </a-layout-content>
  </a-layout>
</template>
