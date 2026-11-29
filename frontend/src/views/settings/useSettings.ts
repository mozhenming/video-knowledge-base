/**
 * 设置页状态与逻辑 composable（2026-11-19 自 SettingsView.vue 按 tab 拆分——脚本原文搬入，零逻辑改写）。
 * - useSettingsState()：单例状态——全部 ref/computed/function 原文搬入，五个 tab 共享一份；
 * - useSettingsLifecycle()：返回 onMounted/onUnmounted 钩子体，由壳组件 SettingsView.vue 注册
 *   （不在本文件直接调用生命周期钩子，避免绑定到 tab 子组件实例）；
 * - 单例保护：每个挂载周期加载/清理各执行一次。
 */
/**
 * 设置页（bug4/bug5/建议4/建议5 重构版）：
 * - 基础设置：多套模型配置下拉切换 + 一键保存并测试（配置好即可用）
 * - 高级设置：温度/max_tokens 独立展示（修覆盖）、推荐值标注、深度思考开关、权重等
 * - Prompt 模板、账号安全 + 自定义存储路径
 */
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import QRCode from 'qrcode'
import request from '../../api/request'
import { safePrompt, safeConfirm } from '../../utils/ask'
import { downloadFile } from '../../utils/download'

function buildState() {
const s = reactive<any>({})
const tempNum = ref(0.3)
const maxTokNum = ref(2048)
const w = reactive({ intent: 40, quality: 25, fresh: 20, completeness: 15 })
const topN = ref(25)
const delayMin = ref(1.5)
const delayMax = ref(3.5)
const dailyLimit = ref(300)
const webSearch = ref(false)

// 1.4 搜索源五开关（AnySearch 联网=webSearch、GitHub=ghEnabled 复用；此处补其余三个）
const srcLocal = ref(true)
const srcCard = ref(true)  // v1.6.3：本地身份证源（标题/简介/作者关键词直查）
const srcBili = ref(true)
const srcDouyin = ref(true)
const ytKeep = ref(true)  // YouTube 不在五开关内，保存时保留原状态
const advForm = ref<any>({ tavilyKey: '', anysearchUrl: 'https://api.anysearch.com', anysearchKey: '', githubToken: '', networkProxy: '' })
// P1-0d：外网连通性体检（VPN 可视化）
const probingExternal = ref(false)
const externalResult = ref('')
const externalDetails = ref<any[]>([])

async function testExternal() {
  probingExternal.value = true
  externalResult.value = ''
  externalDetails.value = []
  try {
    const res: any = await request.post('/settings/test-external', {})
    externalDetails.value = res?.data?.results || []
    externalResult.value = res?.msg || ''
  } catch (e: any) {
    externalResult.value = e?.msg || '体检失败'
  } finally {
    probingExternal.value = false
  }
}
const ghEnabled = ref(true)
const localEmbed = ref(false)
const deepThinkQa = ref(false)
const deepThinkSearch = ref(false)
const testing = ref(false)
const saving = ref(false)
const pwd = reactive({ old: '', new: '' })
const weightSum = computed(() => w.intent + w.quality + w.fresh + w.completeness)
const testResult = ref<any>(null) // 单条测试结果（bug2）

// 多套模型配置（bug5）
const profiles = ref<any[]>([])
const activeProfile = ref('')

// 自定义存储路径（建议4）：①视频身份证（data_root，重启生效） ②视频文件（三平台目录，即时生效）
const dataRoot = ref<any>({})
const newDataRoot = ref('')
const savingRoot = ref(false)
const videoStore = ref<Record<string, string>>({})   // 各平台实际生效目录（只读展示）
const videoDirs = reactive<Record<string, string>>({ douyin: '', bilibili: '', youtube: '' })
const savingVideoStore = ref(false)
const migrating = ref(false)

// 0.1 产物路径一览（10 项：路径/大小/自定义）
const storageItems = ref<any[]>([])
const EDITABLE_PATH_KEYS = ['exports', 'logs', 'covers', 'asr_models', 'temp', 'cache']
const clearingCache = ref(false)

async function clearCache() {
  try {
    await ElMessageBox.confirm(
      '将清空缓存目录（yt-dlp 元数据、分词缓存等可再生数据）。这些数据删了会在需要时自动重建，不影响任何用户数据/模型/密钥。确定清理？',
      '清理缓存',
      { type: 'warning', confirmButtonText: '清理', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  clearingCache.value = true
  try {
    const res: any = await request.post('/settings/clear-cache')
    if (res?.code === 0) {
      ElMessage.success(res.msg || '缓存已清理')
      await loadStoragePaths()  // 刷新大小显示
    } else {
      ElMessage.error(res?.msg || '清理失败')
    }
  } finally {
    clearingCache.value = false
  }
}

// 0.3：Cookie 过期红标（与顶部横幅同源 /accounts/health）
const cookieExpired = ref<string[]>([])

// 0.6b：备份/换机
const backupIncludeVideos = ref(false)
const backupLoading = ref(false)
const restoring = ref(false)
const backupFile = ref<any>(null)

async function exportBackup() {
  backupLoading.value = true
  try {
    const res: any = await request.post('/settings/backup/export',
      { include_videos: backupIncludeVideos.value })
    // 复审修：先判 filename 再 success+open（旧版缺字段时 success 后打开 'undefined'）
    if (!res?.data?.filename) {
      ElMessage.warning(res?.msg || '导出未返回文件名')
      return
    }
    ElMessage.success(res.msg)
    // 自动下载（/api/export/download?path=文件名，仅 exports/ 内合法）——BUG-12 修：fetch+blob 带登录态
    await downloadFile(`/api/export/download?path=${encodeURIComponent(res.data.filename)}`, res.data.filename)
  } catch { /* 已提示 */ } finally { backupLoading.value = false }
}
function onBackupFile(file: any) {
  backupFile.value = file?.raw || null
}
async function importBackup() {
  if (!backupFile.value) return
  // N2 修复：导入会覆盖全库数据（DB+身份证+设置）——前置确认展示文件名与大小
  const f = backupFile.value as File
  const mb = (f.size / 1048576).toFixed(1)
  try {
    await ElMessageBox.confirm(
      `导入「${f.name}」（${mb} MB）将覆盖当前全部数据（数据库/视频身份证/设置），且不可撤销。确定继续？`,
      '导入备份包', { confirmButtonText: '确认导入并覆盖', cancelButtonText: '取消', type: 'warning' })
  } catch { return }
  restoring.value = true
  try {
    const fd = new FormData()
    fd.append('file', backupFile.value)
    const res: any = await request.post('/settings/backup/import', fd,
      { headers: { 'Content-Type': 'multipart/form-data' } })
    ElMessage.success(res.msg)
    ElMessageBox.alert('数据包已就位。请重启服务完成恢复（自动重建向量索引）。',
      '导入成功', { confirmButtonText: '知道了' })
  } catch { /* 已提示 */ } finally { restoring.value = false }
}

// 2.10 AI 可读导出
const aiExporting = ref(false)
async function exportAiReadable() {
  aiExporting.value = true
  try {
    const res: any = await request.post('/export/ai-readable', {})
    // 复审修：先判 filename 再 success+open（同 exportBackup 口径）
    if (!res?.data?.filename) {
      ElMessage.warning(res?.msg || '导出未返回文件名')
      return
    }
    ElMessage.success(res.msg)
    // BUG-12 修：同 exportBackup 改 fetch+blob
    await downloadFile(`/api/export/download?path=${encodeURIComponent(res.data.filename)}`, res.data.filename)
  } catch { /* 已提示 */ } finally { aiExporting.value = false }
}

// 2.1 知识图谱轻展示
const kgStat = ref<any>({ available: false, nodes: 0, edges: 0, top_entities: [] })
async function loadKg() {
  const res: any = await request.get('/settings/kg/graph', { headers: { 'X-Quiet': '1' } }).catch(() => null)
  if (res?.data) kgStat.value = res.data
}

// 4.5 检查更新
const appVersion = ref('')
const checkingUpdate = ref(false)
const updateHint = ref('')
async function loadVersion() {
  // 版本号从后端 /api/version 读，避免前端硬编码随发版漂移
  const res: any = await request.get('/version', { headers: { 'X-Quiet': '1' } }).catch(() => null)
  if (res?.data?.version) appVersion.value = res.data.version
}
async function checkUpdate() {
  checkingUpdate.value = true
  try {
    const res: any = await request.post('/check-update', {})
    // 审查#9：data 缺失防御（无 catch 且直接读 res.data.hint 会 TypeError）
    const d = res?.data
    if (!d?.hint) { updateHint.value = '检查失败，请稍后再试'; return }
    updateHint.value = d.hint
    if (d.latest && d.latest !== d.version) {
      ElMessage.warning(d.hint)
    } else {
      ElMessage.success(d.hint)
    }
  } catch { /* 已提示 */ } finally { checkingUpdate.value = false }
}

// 3.1/3.4 MCP 管理
const mcpStat = ref<any>({ token_set: false, token: '', token_masked: '', dangerous_enabled: false })
const mcpDangerous = ref(false)
// v1.8.4 懒人助手三档权限（strict/standard/auto）——get 兜底 standard（键缺失=默认档）
const agentPermMode = computed({
  get: () => s.agent_permission_mode || 'standard',
  set: (v: string) => { s.agent_permission_mode = v },
})
async function loadMcp() {
  const res: any = await request.get('/settings/mcp/status', { headers: { 'X-Quiet': '1' } }).catch(() => null)
  if (res?.data) {
    mcpStat.value = res.data
    mcpDangerous.value = !!res.data.dangerous_enabled
  }
}
/** U5（P1-9）：一键复制 MCP 客户端配置 JSON（Claude Code 等即插即用）
 *  20261111 修复：直接含真实连接令牌——原先写死 <令牌见上方> 占位符，而界面只有
 *  脱敏值（xxxxx****），用户永远拿不到完整令牌，配置死链。 */
function copyMcpConfig() {
  const token = mcpStat.value.token || ''
  if (!token) {
    ElMessage.warning('还没有连接令牌——先点「生成新令牌」')
    return
  }
  const payload = {
    mcpServers: {
      vkb: {
        url: 'http://127.0.0.1:8766/mcp',
        headers: { Authorization: 'Bearer ' + token },
      },
    },
  }
  navigator.clipboard?.writeText(JSON.stringify(payload, null, 2))
  ElMessage.success('MCP 配置已复制（含连接令牌，直接粘贴到客户端即可用）')
}

/** 20261111：单独复制连接令牌（客户端只要令牌时用） */
function copyMcpToken() {
  const token = mcpStat.value.token || ''
  if (!token) {
    ElMessage.warning('还没有连接令牌——先点「生成新令牌」')
    return
  }
  navigator.clipboard?.writeText(token)
  ElMessage.success('连接令牌已复制')
}

async function genMcpToken() {
  // 20261111 安全修复：改走独立 gen-token 端点——原先借用一次性确认令牌
  // （issue-confirm），导致 confirm 与连接令牌同值，危险工具两步确认被击穿。
  const res: any = await request.post('/settings/mcp/gen-token').catch(() => null)
  if (res?.data?.token) {
    ElMessage.success('MCP 连接令牌已生成并保存')
    await loadMcp()
    copyMcpConfig() // 生成后直接把可用配置放剪贴板
  }
}
async function saveMcpDangerous() {
  const prev = !mcpDangerous.value
  try {
    await request.put('/settings', { mcp_dangerous_enabled: mcpDangerous.value ? '1' : '0' })
    ElMessage.success(mcpDangerous.value ? '危险工具已开启（仍需确认令牌）' : '危险工具已禁用')
  } catch {
    // 复审修：保存失败回滚开关（同 saveGpuEnabled 口径——防状态劈叉）
    mcpDangerous.value = prev
    return
  }
  loadMcp()
}
// v1.8.4：懒人助手三档权限保存（strict/standard/auto）
async function saveAgentPermMode(v: string | number | boolean | undefined) {
  const mode = String(v || 'standard')
  try {
    await request.put('/settings', { agent_permission_mode: mode })
    const label = mode === 'strict' ? '严格（改动就问）' : mode === 'auto' ? '完全放行' : '标准（高风险才问）'
    ElMessage.success(`懒人助手权限已切换为「${label}」，立即生效`)
  } catch {
    await load()  // 失败回读后端口径（防状态劈叉）
  }
}
async function loadCookieHealth() {
  const res: any = await request.get('/accounts/health', { headers: { 'X-Quiet': '1' } }).catch(() => null)
  const h = res?.data || {}
  cookieExpired.value = Object.entries(h)
    .filter(([, v]: any) => v.configured && v.status === 'invalid')
    .map(([k]) => (k === 'douyin' ? '抖音' : 'B站'))
}

function editablePath(key: string) {
  return EDITABLE_PATH_KEYS.includes(key)
}
function formatSize(bytes: number) {
  if (!bytes) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0
  let v = bytes
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++ }
  return `${v.toFixed(v >= 100 || i === 0 ? 0 : 1)} ${units[i]}`
}
async function loadStoragePaths() {
  const res: any = await request.get('/settings/storage-paths').catch(() => null)
  storageItems.value = res?.data?.items || []
}
async function saveStoragePath(row: any) {
  const body: any = {}
  body[row.key] = (row.custom_value || '').trim()
  const res: any = await request.post('/settings/storage-paths', body).catch(() => null)
  if (res) {
    if (res.data?.warnings?.length) ElMessage.warning(res.data.warnings[0])
    // BUG-14（20261129 拍板）：保存成功回显实际生效的绝对路径（防「填了不知道落哪」）
    else if (res.data?.applied?.[row.key]) {
      ElMessage.success(`路径已保存（即时生效）：实际位置 ${res.data.applied[row.key]}`)
    } else ElMessage.success('路径已保存（即时生效）')
    loadStoragePaths()
  }
}
// BUG-14（20261129 拍板）：产物路径行「选择目录…」——复用系统文件夹选择框（browse-native）
async function pickStoragePath(row: any) {
  ElMessage.info('正在打开系统文件夹选择框…（请在弹出的窗口中操作）')
  const res: any = await request.post('/settings/browse-native', {}, { headers: { 'X-Quiet': '1' } }).catch(() => null)
  if (res?.data?.chosen) {
    row.custom_value = res.data.path
    ElMessage.success('已选择：' + res.data.path + '——记得点「保存」')
  } else if (res) {
    ElMessage.warning('未选择目录')
  }
}
async function restoreStoragePath(row: any) {
  const body: any = {}
  body[row.key] = ''
  const res: any = await request.post('/settings/storage-paths', body).catch(() => null)
  // 复审修：失败不再假成功（同 saveStoragePath 的 if(res) 口径）
  if (res) {
    ElMessage.success('已恢复默认路径')
    loadStoragePaths()
  }
}
const videoPolicy = ref('extract_only')
const videoQuality = ref('480p')  // 0.6：下载画质（仅模式三生效）
const staleDays = ref(540)  // 1.3：古早阈值（天）

// 2.7 定时增量采集
const collectAuto = reactive({ enabled: false, hours: 24, targets: '' })

// 2.3 评论抓取
const commentsCfg = reactive({ enabled: false, count: 20, filter: 'likes' })

// 1.1 ASR 引擎管理（v1.6.3 radio 二选一 → v1.7.1 四档转写方式 asr_engine_chain：
//     cloud_first 云优先（新默认）/local_first 本地优先/cloud_only 仅云/local_only 仅本地——
//     官方字幕永远在转写之前；off 态仅作「未检测到引擎」展示）
// v1.7.0 J1：云 ASR 多厂商模板（选模板自动填 provider/base_url/model）
const asrEngine = ref('sensevoice')
const asrMode = ref<'local' | 'cloud' | 'off'>('local')
const asrChain = ref<'cloud_first' | 'local_first' | 'cloud_only' | 'local_only'>('cloud_first')
// BUG-10（20261129）：字幕入库策略（subIngest/saveSubIngest）随「字幕退出索引」口径重构撤除
// v1.8.0 GPU：检测状态+开关
const gpuEnabled = ref(false)
const gpuState = ref<any>({ ready: false, msg: '', runtime_dml: false, runtime_cuda: false })
async function loadGpu() {
  const res: any = await request.get('/settings/gpu/status', { headers: { 'X-Quiet': '1' } }).catch(() => null)
  if (res?.data) {
    gpuState.value = res.data
    gpuEnabled.value = !!res.data.enabled && !!res.data.ready
  }
}
async function saveGpuEnabled(v: boolean) {
  // N1 修复：ref 在 script 区不自动解包，旧代码 gpuState.ready 恒 undefined→开启点击静默 return 零反馈
  if (v && !gpuState.value.ready) {
    gpuEnabled.value = false
    ElMessage.warning('无法开启 GPU 加速：' + (gpuState.value.msg || '未检测到达标显卡（需显存 ≥2GB）'))
    return
  }
  try {
    await request.put('/settings', { local_gpu_enabled: v ? '1' : '0' })
    ElMessage.success(v ? 'GPU 加速已开启（本地推理走显卡）' : 'GPU 加速已关闭（本地推理走 CPU）')
    await loadGpu() // 回显当前生效状态（开关只影响本地推理）
  } catch {
    gpuEnabled.value = !v
    ElMessage.error('GPU 设置保存失败，请检查后端日志后重试')
  }
}
const asrState = ref<any>({ ready: {}, hint: '' })
const asrDownloading = ref(false)
const asrCloud = reactive({ enabled: false, api_key: '', model: '', provider: 'aliyun', base_url: '' })
const asrTemplates = ref<any[]>([])
const asrCloudTpl = ref('')
const asrTplHint = ref('')

async function loadAsr() {
  const res: any = await request.get('/settings/asr/status', { headers: { 'X-Quiet': '1' } }).catch(() => null)
  if (res?.data) {
    asrState.value = res.data
    asrEngine.value = res.data.engine || 'sensevoice'
    asrMode.value = res.data.asr_mode === 'cloud' ? 'cloud' : (res.data.asr_mode === 'off' ? 'off' : 'local')
    asrChain.value = (res.data.chain as any) || 'cloud_first'
    asrCloud.enabled = !!res.data.cloud_enabled
    asrCloud.model = ''
  }
  const st: any = await request.get('/settings', { headers: { 'X-Quiet': '1' } }).catch(() => null)
  if (st?.data) {
    asrCloud.provider = st.data.asr_cloud_provider || 'aliyun'
    asrCloud.base_url = st.data.asr_cloud_base_url || ''
  }
}
async function loadAsrTemplates() {
  const res: any = await request.get('/settings/asr-templates', { headers: { 'X-Quiet': '1' } }).catch(() => null)
  asrTemplates.value = res?.data || []
}
function applyAsrTpl(name: string) {
  // B-23：自定义选项——清空三要素引导手填（任意 OpenAI 兼容/自建服务）
  if (name === '__custom__') {
    asrCloud.provider = 'openai_compat'
    asrCloud.base_url = ''
    asrCloud.model = ''
    asrTplHint.value = '自定义：填任意 OpenAI 兼容接口的地址/Key/模型名，保存后可另存为配置'
    return
  }
  const t = (asrTemplates.value || []).find((x) => x.name === name)
  if (!t) return
  asrCloud.provider = t.provider
  asrCloud.base_url = t.base_url || ''
  asrCloud.model = t.model
  asrTplHint.value = t.hint || ''
}
// 条9：隐私告知确认框公共化——切档与「保存云配置」共用一条通路。
// 此前只有切档路径弹框且置 ack，「保存云配置」按钮永远 privacy_ack=false 被
// 后端 1003 拒（toast 反复堆叠=截图两条告警）且无任何就地确认入口=死锁。
async function confirmCloudPrivacy(): Promise<boolean> {
  try {
    await ElMessageBox.confirm(
      '开启云 ASR 后，需要转写的视频音频将发送到你配置的云服务商处理。' +
      '默认全部转写在本机完成、音频不出本机。确认开启？',
      '隐私告知', { confirmButtonText: '我已知悉，开启', cancelButtonText: '取消', type: 'warning' })
    auditPrivacyAck.value = true
    return true
  } catch {
    return false
  }
}

async function onAsrChainChange(v: string) {
  // v1.7.1：四档转写方式切换。云参与的模式（cloud_first/local_first/cloud_only）
  // 需云已启用——未启用时弹隐私告知（音频出域），取消则回退原档；
  // local_only 强承诺音频不出本机 → 自动关闭云 ASR。
  // 审核修：@change 时 v-model 已更新（prev≡v 恒真）——回退一律以 loadAsr()
  // 重读后端口径；put 失败 try/catch 回显（旧版静默劈叉）。
  if (v === 'local_only') {
    if (asrCloud.enabled) {
      asrCloud.enabled = false
      const saved = await saveAsrCloud(false)
      if (!saved) { loadAsr(); return }  // 关云失败=「音频不出本机」承诺不能落，中断
    }
    try {
      await request.put('/settings', { asr_engine_chain: 'local_only' })
      ElMessage.success('已切换：仅本地模型（音频不出本机）')
    } catch { /* 拦截器已提示 */ }
    loadAsr()
    return
  }
  // 云参与的三档：确认云已启用（含隐私告知）
  if (!asrCloud.enabled) {
    if (!(await confirmCloudPrivacy())) {
      loadAsr()  // 取消=回退后端原档（旧版 prev≡v 回退恒落 local_only）
      return
    }
    asrCloud.enabled = true
    const saved = await saveAsrCloud(true)
    if (!saved) { loadAsr(); return }  // 开云失败不落新档
  }
  try {
    await request.put('/settings', { asr_engine_chain: v })
    ElMessage.success('转写顺序已更新（官方字幕仍最优先）')
  } catch { /* 拦截器已提示 */ }
  loadAsr()
}
// ---- bug#1 转写进度（前端）：GET /settings/asr/download-status 契约轮询（2s）----
// 契约：{"state":"downloading|done|error|idle","received":N,"total":M,"source":"..."}
// 接口 404/未就绪时静默降级：不显示进度条、不报错，交由旧状态轮询结束下载态
const asrDl = reactive({ visible: false, status: 'idle', received: 0, total: 0, source: '', err: '' })
let asrDlTimer: any = null
let asrReadyTimer: any = null  // 复审修：模型下载就绪轮询（模块级防卸载泄漏）
function fmtMb(n: number) {
  const mb = (Number(n) || 0) / (1024 * 1024)
  return `${mb >= 100 ? Math.round(mb) : mb.toFixed(1)}MB`
}
const asrDlPercent = computed(() => {
  if (asrDl.status === 'done') return 100
  if (!asrDl.total) return 0
  return Math.min(100, Math.round((asrDl.received / asrDl.total) * 100))
})
const asrDlText = computed(() =>
  asrDl.total ? `已下载 ${fmtMb(asrDl.received)} / 共 ${fmtMb(asrDl.total)}` : `已下载 ${fmtMb(asrDl.received)}`)
function stopAsrDlPoll() {
  if (asrDlTimer) { clearInterval(asrDlTimer); asrDlTimer = null }
}
function startAsrDlPoll() {
  stopAsrDlPoll()
  asrDlTimer = setInterval(async () => {
    const st: any = await request.get('/settings/asr/download-status', { headers: { 'X-Quiet': '1' } }).catch(() => null)
    if (!st?.data || typeof st.data.state !== 'string') {
      stopAsrDlPoll()
      asrDl.visible = false // 接口未就绪：不显示进度条不报错
      return
    }
    const d = st.data
    asrDl.visible = true
    asrDl.status = String(d.state || 'idle')
    asrDl.received = Number(d.received) || 0
    asrDl.total = Number(d.total) || 0
    asrDl.source = String(d.source || '')
    if (asrDl.status === 'done' || asrDl.status === 'error') {
      stopAsrDlPoll()
      asrDownloading.value = false
      asrDl.err = asrDl.status === 'error' ? String(d.message || d.msg || '') : ''
      loadAsr() // 刷新安装状态（完成后按钮变「已安装」）
    }
  }, 2000)
}
async function downloadAsrModel() {
  asrDownloading.value = true
  asrDl.visible = false; asrDl.status = 'downloading'; asrDl.received = 0; asrDl.total = 0; asrDl.source = ''; asrDl.err = ''
  try {
    const res: any = await request.post('/settings/asr/download-model')
    ElMessage.success(res.msg || '下载已开始')
    startAsrDlPoll() // 2s 进度轮询（接口未就绪自动静默降级）
    // 复审修：timer 提为模块级并纳入 onUnmounted——旧版局部变量下载中离开页面泄漏 3s 轮询
    if (asrReadyTimer) clearInterval(asrReadyTimer)
    asrReadyTimer = setInterval(async () => {
      const s: any = await request.get('/settings/asr/status', { headers: { 'X-Quiet': '1' } }).catch(() => null)
      if (s?.data?.ready?.sensevoice || s?.data?.hint?.includes('失败')) {
        clearInterval(asrReadyTimer); asrReadyTimer = null
        asrDownloading.value = false
        if (asrDl.status !== 'error') asrDl.visible = false
        loadAsr()
      }
    }, 3000)
  } catch {
    asrDownloading.value = false
    stopAsrDlPoll()
    asrDl.status = 'idle'; asrDl.visible = false
  }
}
const auditPrivacyAck = ref(false)
async function saveAsrCloud(open: boolean): Promise<boolean> {
  // 条9：开启云 ASR 且本页会话未过隐私告知 → 先弹确认框（取消=不保存）
  if (open && !auditPrivacyAck.value) {
    if (!(await confirmCloudPrivacy())) return false
  }
  // open=true：开启云 ASR（含隐私告知确认）；open=false：关闭并回本地
  const res: any = await request.post('/settings/asr/cloud-config', {
    enabled: open, provider: asrCloud.provider || 'aliyun',
    base_url: asrCloud.base_url || '',
    model: asrCloud.model, api_key: asrCloud.api_key,
    privacy_ack: auditPrivacyAck.value || !open,
  }).catch(() => null)
  if (res) {
    ElMessage.success((res.msg || '云 ASR 配置已生效') + ' ✓ 已即时生效')
    // BUG-2（20261129 拍板）：保存成功引导取名另存——防「没取名感觉没生效」的认知断层
    const name = await safePrompt('云配置已生效。要另存为命名配置吗？（取名后可在配置库一键切换）',
      '另存为命名配置', { inputValue: asrCloud.model || '云 ASR 配置', confirmButtonText: '保存到配置库', cancelButtonText: '暂不保存' })
    if (name && name.trim()) {
      await request.post('/settings/asr/cloud-profiles', {
        name: name.trim(), provider: asrCloud.provider || 'aliyun',
        base_url: asrCloud.base_url || '', model: asrCloud.model,
        api_key: asrCloud.api_key || '',
      }).catch(() => null)
      loadAsrProfiles()
    }
    asrCloud.api_key = ''
    if (!open) auditPrivacyAck.value = false  // 关闭时重置；开启态本会话记住不重复弹框
    loadAsr()
    return true
  }
  return false  // 审核修：调用方据成败决定是否继续落 chain（失败不再假成功）
}

// ---- 条5：云 ASR 多配置库（快切版：多套保存+单配置生效+快速切换）----
const asrProfiles = ref<any[]>([])
const asrProfilesActive = ref('')
const newProfileName = ref('')
async function loadAsrProfiles() {
  const res: any = await request.get('/settings/asr/cloud-profiles', { headers: { 'X-Quiet': '1' } }).catch(() => null)
  if (res?.data) {
    asrProfiles.value = res.data.profiles || []
    asrProfilesActive.value = res.data.active || ''
  }
}
async function saveAsrProfile() {
  const name = newProfileName.value.trim()
  if (!name) { ElMessage.warning('请先填配置名（如：硅基流动免费档）'); return }
  const res: any = await request.post('/settings/asr/cloud-profiles', {
    name, provider: asrCloud.provider || 'aliyun',
    base_url: asrCloud.base_url || '', model: asrCloud.model,
    api_key: asrCloud.api_key || '',
  }).catch(() => null)
  if (res) {
    ElMessage.success(res.msg)
    newProfileName.value = ''
    asrCloud.api_key = ''
    loadAsrProfiles()
    loadAsr()
  }
}
// O1：配置行内测试连接（候选配置切之前验证 key 好坏——真转写 1 秒音频）
const profileTesting = ref('')
const profileTestMsg = ref<Record<string, string>>({})
// v1.8.5 UI 治理：测试结果结构化存档（原用 emoji 判色——耦合逻辑，bug 级依赖已解除）
const profileTestOk = ref<Record<string, boolean>>({})
async function testAsrProfile(name: string) {
  profileTesting.value = name
  try {
    const res: any = await request.post('/settings/asr/test-cloud', { profile_name: name }, { timeout: 60000 })
    const d = res?.data || {}
    profileTestOk.value[name] = !!d.ok
    profileTestMsg.value[name] = d.ok ? `连接正常${d.text ? '：' + String(d.text).slice(0, 30) : ''}` : `${d.msg || '测试失败'}`
  } catch {
    profileTestOk.value[name] = false
    profileTestMsg.value[name] = '测试失败（请检查 Key/网络后重试）'
  } finally {
    profileTesting.value = ''
  }
}
async function activateAsrProfile(name: string) {
  const res: any = await request.post('/settings/asr/cloud-profiles/activate', { name }).catch(() => null)
  if (res) {
    ElMessage.success(res.msg)
    loadAsrProfiles()
    loadAsr()
  }
}
async function deleteAsrProfile(name: string) {
  // 审核修：删除类操作补二次确认（与分类/项目删除口径一致——误点丢配置不可恢复）
  try {
    await ElMessageBox.confirm(`删除云 ASR 配置「${name}」？删除后不可恢复（不影响当前生效的转写设置）。`,
      '删除确认', { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' })
  } catch { return }
  const res: any = await request.delete(`/settings/asr/cloud-profiles?name=${encodeURIComponent(name)}`).catch(() => null)
  if (res) { ElMessage.success(res.msg); loadAsrProfiles() }
}

// ---- BUG-2/5（20261129）：Embedding 云配置库 + 找料四档（照抄云 ASR 形态）----
const embProfiles = ref<any[]>([])
const embProfilesActive = ref('')
const newEmbProfileName = ref('')
const embChain = ref<'cloud_first' | 'local_first' | 'cloud_only' | 'local_only'>('cloud_first')
// BUG-5（拍板）：维度变化重建确认提示（维度改动与当前生效维度不同时显示）
const dimsRebuildHint = ref('')
const savingEmbBlock = ref(false)

async function loadEmbProfiles() {
  const res: any = await request.get('/settings/emb/cloud-profiles', { headers: { 'X-Quiet': '1' } }).catch(() => null)
  if (res?.data) {
    embProfiles.value = res.data.profiles || []
    embProfilesActive.value = res.data.active || ''
  }
}

async function saveEmbProfile() {
  const name = newEmbProfileName.value.trim()
  if (!name) { ElMessage.warning('请先填配置名（如：硅基 bge-m3）'); return }
  const res: any = await request.post('/settings/emb/cloud-profiles', {
    name, base_url: s.emb_base_url || '', model: s.emb_model || '',
    api_key: s.emb_api_key || '', dims: s.emb_dims || '',
  }).catch(() => null)
  if (res) {
    ElMessage.success(res.msg)
    newEmbProfileName.value = ''
    s.emb_api_key = ''
    loadEmbProfiles()
    loadLocalModels()
  }
}

async function activateEmbProfile(name: string) {
  const p = (embProfiles.value || []).find((x: any) => x.name === name) || {}
  const curDims = String(s.emb_dims || '')
  const newDims = String(p.dims || '')
  if (newDims && curDims && newDims !== curDims) {
    // BUG-5（拍板）：维度不同切换弹重建确认——维度变了向量空间必须重建
    try {
      await ElMessageBox.confirm(
        `该配置维度（${newDims} 维）与当前（${curDims} 维）不同——切换后必须「重建向量库（身份证+知识库全量）」，否则语义检索不可用。继续切换？`,
        '维度变化确认', { type: 'warning', confirmButtonText: '切换并同步维度', cancelButtonText: '取消' })
    } catch { return }
    await request.post('/settings/emb/cloud-profiles/activate', { name, apply_dims: true }).catch(() => null)
    s.emb_dims = newDims
  } else {
    const res: any = await request.post('/settings/emb/cloud-profiles/activate', { name }).catch(() => null)
    if (res) ElMessage.success(res.msg)
  }
  loadEmbProfiles()
  loadLocalModels()
}

async function deleteEmbProfile(name: string) {
  try {
    await ElMessageBox.confirm(`删除 Embedding 配置「${name}」？删除后不可恢复（不影响当前生效的找料设置）。`,
      '删除确认', { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' })
  } catch { return }
  const res: any = await request.delete(`/settings/emb/cloud-profiles?name=${encodeURIComponent(name)}`).catch(() => null)
  if (res) { ElMessage.success(res.msg); loadEmbProfiles() }
}

async function onEmbChainChange(v: string) {
  // BUG-5：找料四档切换（云优先失败回本地/本地优先失败回云/仅云/仅本地）
  try {
    await request.put('/settings', { emb_chain: v })
    ElMessage.success('找料档位已生效——如换了不同维度的模型，请重建向量库')
  } catch {
    embChain.value = 'cloud_first'
    ElMessage.error('档位保存失败，请重试')
  }
}

function onEmbDimsChange(v: string | number) {
  // BUG-5（拍板）：维度变化重建确认提示（与当前生效维度对比）
  const cur = embTarget.value?.dims
  const nv = String(v || '')
  dimsRebuildHint.value = (cur && nv && String(cur) !== nv)
    ? `当前生效 ${cur} 维 → 改为 ${nv} 维` : ''
}

// BUG-1（20261129 拍板）：模块级保存——只保存本区块（照抄 saveCollectSection 部分载荷先例）
async function saveEmbBlock() {
  savingEmbBlock.value = true
  try {
    await request.put('/settings', {
      emb_base_url: s.emb_base_url, emb_api_key: s.emb_api_key,
      emb_model: s.emb_model, emb_dims: s.emb_dims, emb_chain: embChain.value,
    })
    ElMessage.success('Embedding 区块已保存（即时生效）——维度变化时请重建向量库')
    loadLocalModels()
  } finally { savingEmbBlock.value = false }
}

const savingParamsBlock = ref(false)
async function saveParamsBlock() {
  // 生成参数区块（温度/max_tokens/深度思考/打分权重）
  savingParamsBlock.value = true
  try {
    await request.put('/settings', {
      llm_temperature: String(tempNum.value), llm_max_tokens: String(maxTokNum.value),
      deep_think_qa: deepThinkQa.value ? '1' : '0',
      deep_think_search: deepThinkSearch.value ? '1' : '0',
      score_weight_intent: String(w.intent), score_weight_quality: String(w.quality),
      score_weight_fresh: String(w.fresh), score_weight_completeness: String(w.completeness),
    })
    ElMessage.success('生成参数区块已保存（即时生效）')
  } finally { savingParamsBlock.value = false }
}

const savingLlmBlock = ref(false)
async function saveLlmBlock() {
  // 对话模型区块（Base URL/Key/模型名）——保存不带测试（测试走「保存并测试连接」）
  savingLlmBlock.value = true
  try {
    await request.put('/settings', {
      llm_base_url: s.llm_base_url, llm_api_key: s.llm_api_key, llm_model: s.llm_model,
    })
    ElMessage.success('对话模型区块已保存（即时生效）')
  } finally { savingLlmBlock.value = false }
}

const savingAsrBlock = ref(false)
async function saveAsrBlock() {
  // ASR 区块（转写四档——云配置有自己的「保存云配置」按钮）
  savingAsrBlock.value = true
  try {
    await request.put('/settings', { asr_engine_chain: asrChain.value })
    ElMessage.success('转写方式区块已保存（即时生效）')
  } finally { savingAsrBlock.value = false }
}

// ---- 条6：ASR 测试连接（云=1 秒测试音频真转写；本地=就绪检查零费用）----
const testingCloud = ref(false)
const testCloudMsg = ref('')
const testingLocal = ref(false)
const testLocalMsg = ref('')
async function testCloud() {
  testingCloud.value = true
  testCloudMsg.value = '测试中…（发送 1 秒测试音频真转写一次）'
  const res: any = await request.post('/settings/asr/test-cloud').catch(() => null)
  testingCloud.value = false
  const d = res?.data
  testCloudMsg.value = d
    ? (d.ok ? `${d.msg}｜识别返回：${d.text || '（空）'}` : `${d.msg}`)
    : '请求失败——请查看 logs/ 日志'
}
async function testLocal() {
  testingLocal.value = true
  testLocalMsg.value = ''
  const res: any = await request.post('/settings/asr/test-local').catch(() => null)
  testingLocal.value = false
  const d = res?.data
  testLocalMsg.value = d ? `${d.msg}` : '请求失败'
}
// 条4/条8：当前转写顺序本地是否打头（决定双模型 tag 谁标「先用」谁标「后备」+分色）
const chainPutsLocalFirst = computed(() => asrChain.value === 'local_first' || asrChain.value === 'local_only')
const videoPlatforms: Array<{ key: 'douyin' | 'bilibili' | 'youtube'; label: string }> = [
  { key: 'douyin', label: '抖音目录' },
  { key: 'bilibili', label: 'B站目录' },
  { key: 'youtube', label: 'YouTube目录' },
]

// 可视化目录选择（图3：浏览器无法弹系统原生框且拿绝对路径 → 服务端列目录+弹窗逐级选）
const pickerVisible = ref(false)
const pickerCurrent = ref('')
const pickerParent = ref<string | null>(null)
const pickerDirs = ref<string[]>([])
const pickerTarget = ref<'identity' | 'douyin' | 'bilibili' | 'youtube'>('identity')

async function browseTo(path: string) {
  const res: any = await request.get('/settings/browse-dir', { params: { path } }).catch(() => null)
  if (res) {
    pickerCurrent.value = res.data.current
    pickerParent.value = res.data.parent
    pickerDirs.value = res.data.dirs
  }
}
function openPicker(target: 'identity' | 'douyin' | 'bilibili' | 'youtube') {
  pickerTarget.value = target
  pickerVisible.value = true
  browseTo('') // 从磁盘根开始
}
function pickCurrent() {
  if (!pickerCurrent.value) return ElMessage.warning('请先进入某个目录')
  if (pickerTarget.value === 'identity') newDataRoot.value = pickerCurrent.value
  else videoDirs[pickerTarget.value] = pickerCurrent.value
  pickerVisible.value = false
}

async function loadVideoDirs() {
  const res: any = await request.get('/settings/video-dirs').catch(() => null)
  if (res) {
    videoPolicy.value = res.data.policy || 'extract_only'
    videoQuality.value = res.data.quality || '480p'
    for (const p of videoPlatforms) {
      videoDirs[p.key] = res.data.dirs[p.key]?.custom_dir || ''
      videoStore[p.key] = res.data.dirs[p.key]?.effective_dir || ''
    }
  }
}
async function saveVideoDirs() {
  savingVideoStore.value = true
  try {
    const res: any = await request.post('/settings/video-dirs', { ...videoDirs })
    for (const [k, v] of Object.entries(res.data?.effective || {})) videoStore[k] = String(v)
    ElMessage.success(res.msg || '已保存')
    loadVideoDirs()
  } catch { /* 已提示 */ } finally { savingVideoStore.value = false }
}
function restoreVideoDir(key: string) {
  videoDirs[key] = ''
  saveVideoDirs()
}
async function migrateVideos() {
  migrating.value = true
  try {
    const res: any = await request.post('/settings/migrate-videos', {})
    const d = res.data || {}
    ElMessageBox.alert(
      (d.moved || []).map((m: any) => `${m.from}\n   → ${m.to}`)
        .concat((d.skipped || []).map((s: any) => `[跳过] ${s.file}\n   原因：${s.reason}`))
        .join('\n') || '没有发现需要迁移的历史视频文件',
      `迁移完成（扫描 ${d.scanned ?? 0} / 移动 ${(d.moved || []).length} / 跳过 ${(d.skipped || []).length}）`,
      // 复审修：customStyle 非 ElMessageBox API——customClass+全局 CSS
      { customClass: 'msg-pre-wrap', confirmButtonText: '知道了' },
    )
    loadVideoDirs()
  } catch { /* 已提示 */ } finally { migrating.value = false }
}

// 模型参数模板（v3 建议5）
const templates = ref<any[]>([])
const tplName = ref('')

async function loadTemplates() {
  const res: any = await request.get('/settings/model-templates').catch(() => null)
  templates.value = res?.data || []
}
const builtinTemplates = computed(() => templates.value.filter((t: any) => !t.custom))
const customTemplates = computed(() => templates.value.filter((t: any) => t.custom))
function isCustomTpl(name: string) {
  return templates.value.some((t: any) => t.name === name && t.custom)
}
async function saveTemplate() {
  let name = ''
  try { const r = await ElMessageBox.prompt('模板名称（同名覆盖）', '存为自定义模板', { inputValue: `我的模板${customTemplates.value.length + 1}` }); name = r.value } catch { return }
  if (!name?.trim()) return
  let caps: any = { json_mode: true, thinking_fields: [] }
  try { caps = JSON.parse(s.model_capabilities || '{}') } catch { /* 用默认 */ }
  const res: any = await request.post('/settings/model-templates/save', {
    name: name.trim(), base_url: s.llm_base_url, model: s.llm_model,
    temperature: String(tempNum.value), max_tokens: String(maxTokNum.value), capabilities: caps,
  }).catch(() => null)
  if (res) { ElMessage.success(res.msg); tplName.value = name.trim(); await loadTemplates() }
}
async function deleteTemplate(name: string) {
  try { await ElMessageBox.confirm(`删除自定义模板「${name}」？`, '删除模板', { type: 'warning' }) } catch { return }
  const res: any = await request.delete(`/settings/model-templates/${encodeURIComponent(name)}`).catch(() => null)
  if (res) { ElMessage.success(res.msg); tplName.value = ''; await loadTemplates() }
}
async function applyTemplate(name: string) {
  const res: any = await request.post('/settings/model-templates/apply', { name }).catch(() => null)
  if (res) {
    await load()
    ElMessage.success(res.msg)
  }
}

// Windows 系统文件夹选择器（v3 建议1）
async function openNativePicker(target: 'identity' | 'douyin' | 'bilibili' | 'youtube') {
  pickerTarget.value = target
  ElMessage.info('正在打开系统文件夹选择框…（请在弹出的窗口中操作）')
  const res: any = await request.post('/settings/browse-native', {}, { headers: { 'X-Quiet': '1' } }).catch(() => null)
  if (res?.data?.chosen) {
    if (target === 'identity') newDataRoot.value = res.data.path
    else videoDirs[target] = res.data.path
    ElMessage.success('已选择：' + res.data.path)
  } else if (res) {
    ElMessage.info(res.msg || '未选择目录')
  } else {
    ElMessage.warning('系统选择框打开失败，请使用上方网页版「浏览…」')
  }
}

// 登录方式（建议4）
const autoLogin = ref(false)
const securityQuestion = ref('')
const securityAnswer = ref('')

async function saveAutoLogin() {
  const prev = !autoLogin.value
  try {
    await request.put('/settings', { local_auto_login: autoLogin.value ? '1' : '0' }, { headers: { 'X-Quiet': '1' } })
    ElMessage.success(autoLogin.value ? '已开启免密登录（下次启动自动进入）' : '已关闭免密登录')
  } catch {
    // 复审修：失败回滚开关（X-Quiet 静默+状态劈叉——同 saveMcpDangerous 口径）
    autoLogin.value = prev
    ElMessage.error('免密登录设置保存失败')
  }
}
async function saveSecurity() {
  if (securityQuestion.value && !securityAnswer.value) return ElMessage.warning('请填写密保答案')
  const res: any = await request.put('/settings', {
    security_question: securityQuestion.value,
    security_answer: securityAnswer.value, // 传脱敏串时后端自动跳过未修改
  }).catch(() => null)
  if (!res) return
  ElMessage.success('登录方式设置已保存')
  securityAnswer.value = '' // 不留明文在页面
  load()
}

async function load() {
  const res: any = await request.get('/settings').catch(() => null)
  if (!res) return
  Object.assign(s, res.data)
  tempNum.value = parseFloat(s.llm_temperature || '0.3')
  maxTokNum.value = parseInt(s.llm_max_tokens || '2048')
  w.intent = parseInt(s.score_weight_intent || '40')
  w.quality = parseInt(s.score_weight_quality || '25')
  w.fresh = parseInt(s.score_weight_fresh || '20')
  w.completeness = parseInt(s.score_weight_completeness || '15')
  topN.value = parseInt(s.search_top_n || '25')
  delayMin.value = parseFloat(s.collect_delay_min || '1.5')
  delayMax.value = parseFloat(s.collect_delay_max || '3.5')
  dailyLimit.value = parseInt(s.collect_daily_limit || '300')
  webSearch.value = s.web_search_enabled === '1'
  collectAuto.enabled = s.collect_auto_enabled === '1'
  collectAuto.hours = parseInt(s.collect_auto_hours || '24') || 24
  collectAuto.targets = s.collect_auto_targets || ''
  commentsCfg.enabled = s.comments_enabled === '1'
  commentsCfg.count = parseInt(s.comments_count || '20') || 20
  commentsCfg.filter = s.comments_filter || 'likes'
  srcLocal.value = s.search_local_enabled !== '0'
  srcCard.value = s.search_card_enabled !== '0'  // v1.6.3 本地身份证源
  const plats = (s.search_platforms || 'douyin,bilibili,youtube').split(',')
  srcBili.value = plats.includes('bilibili')
  srcDouyin.value = plats.includes('douyin')
  ytKeep.value = plats.includes('youtube')
  staleDays.value = parseInt(s.stale_days || '540') || 540
  advForm.value.tavilyKey = s.tavily_api_key || ''
  advForm.value.anysearchUrl = s.anysearch_base_url || 'https://api.anysearch.com'
  advForm.value.anysearchKey = s.anysearch_api_key || ''
  advForm.value.githubToken = s.github_token || ''
  advForm.value.networkProxy = s.network_proxy || ''
  ghEnabled.value = s.search_github_enabled !== '0'
  localEmbed.value = s.local_embed_enabled === '1'
  deepThinkQa.value = s.deep_think_qa === '1'
  deepThinkSearch.value = s.deep_think_search === '1'
  // BUG-5（20261129）：找料四档回读（默认 cloud_first）
  embChain.value = ((s.emb_chain as any) || 'cloud_first') === 'local_first' ? 'local_first'
    : (s.emb_chain as any) === 'cloud_only' ? 'cloud_only'
    : (s.emb_chain as any) === 'local_only' ? 'local_only' : 'cloud_first'
  activeProfile.value = s.active_llm_profile || ''
  autoLogin.value = s.local_auto_login === '1'
  securityQuestion.value = s.security_question || ''
  loadVideoDirs()
}

function collectPayload() {
  return {
    llm_base_url: s.llm_base_url, llm_api_key: s.llm_api_key, llm_model: s.llm_model,
    llm_temperature: String(tempNum.value), llm_max_tokens: String(maxTokNum.value),
    emb_base_url: s.emb_base_url, emb_api_key: s.emb_api_key, emb_model: s.emb_model, emb_dims: s.emb_dims,
    score_weight_intent: String(w.intent), score_weight_quality: String(w.quality),
    score_weight_fresh: String(w.fresh), score_weight_completeness: String(w.completeness),
    search_top_n: String(topN.value), collect_delay_min: String(delayMin.value),
    collect_delay_max: String(delayMax.value), collect_daily_limit: String(dailyLimit.value),
    default_ai_level: s.default_ai_level,
    deep_think_qa: deepThinkQa.value ? '1' : '0',
    deep_think_search: deepThinkSearch.value ? '1' : '0',
    web_search_enabled: webSearch.value ? '1' : '0',
    search_local_enabled: srcLocal.value ? '1' : '0',
    search_card_enabled: srcCard.value ? '1' : '0',
    search_platforms: [srcBili.value ? 'bilibili' : '', srcDouyin.value ? 'douyin' : '',
      ytKeep.value ? 'youtube' : ''].filter(Boolean).join(','),
    tavily_api_key: advForm.value.tavilyKey,
    anysearch_base_url: advForm.value.anysearchUrl,
    anysearch_api_key: advForm.value.anysearchKey,
    github_token: advForm.value.githubToken,
    network_proxy: advForm.value.networkProxy,
    search_github_enabled: ghEnabled.value ? '1' : '0',
    local_embed_enabled: localEmbed.value ? '1' : '0',
    video_download_policy: videoPolicy.value,
    video_quality: videoQuality.value,
    stale_days: String(staleDays.value),
    collect_auto_enabled: collectAuto.enabled ? '1' : '0',
    collect_auto_hours: String(collectAuto.hours),
    collect_auto_targets: collectAuto.targets,
    comments_enabled: commentsCfg.enabled ? '1' : '0',
    comments_count: String(commentsCfg.count),
    comments_filter: commentsCfg.filter,
  }
}

async function save() {
  // BUG-1（20261129 拍板）：页底全局保存弹确认框明示全局语义（防只改了一处误存全部）
  try {
    await ElMessageBox.confirm(
      '这是全局保存：将保存模型/生成参数/搜索源/采集/高级等**全部设置**（含其他区块的未保存修改）。只想保存某一区块，请用各区块的「保存（只保存本区块）」按钮。继续全局保存？',
      '全局保存确认', { type: 'warning', confirmButtonText: '保存全部设置', cancelButtonText: '取消' })
  } catch { return }
  if (weightSum.value !== 100) return ElMessage.error(`四项权重总和必须为 100，当前 ${weightSum.value}`)
  // 1.4 + v1.6.3：搜索源六开关至少勾一个
  if (!srcLocal.value && !srcCard.value && !webSearch.value && !ghEnabled.value && !srcBili.value && !srcDouyin.value) {
    return ElMessage.error('搜索源至少勾选一个（只勾本地两源=零外网检索）')
  }
  const res: any = await request.put('/settings', collectPayload()).catch(() => null)
  if (!res) return
  ElMessage.success('已保存，即时生效')
  loadLocalModels()  // B-28：保存后刷新「当前生效」徽标（此前不刷新需切页才更新）
}

// v1.6.3 K3：采集与下载卡独立保存（此前该卡无保存按钮——改了不生效）
const savingCollectSection = ref(false)
async function saveCollectSection() {
  savingCollectSection.value = true
  try {
    await request.put('/settings', {
      search_top_n: String(topN.value),
      collect_delay_min: String(delayMin.value),
      collect_delay_max: String(delayMax.value),
      collect_daily_limit: String(dailyLimit.value),
      default_ai_level: s.default_ai_level,
      video_download_policy: videoPolicy.value,
      video_quality: videoQuality.value,
      stale_days: String(staleDays.value),
      collect_auto_enabled: collectAuto.enabled ? '1' : '0',
      collect_auto_hours: String(collectAuto.hours),
      collect_auto_targets: collectAuto.targets,
      comments_enabled: commentsCfg.enabled ? '1' : '0',
      comments_count: String(commentsCfg.count),
      comments_filter: commentsCfg.filter,
    })
    ElMessage.success('采集与下载设置已保存（即时生效）')
  } catch {
    // 审查#9：失败提示（拦截器已 toast 具体原因，这里补按钮可复位的确定性）
  } finally { savingCollectSection.value = false }
}

async function test(kind: 'llm' | 'emb') {
  testing.value = true
  testResult.value = null // bug2：结果互斥（只保留最新一条）
  try {
    if (kind === 'llm') {
      // v11 bug#15 修复：先用表单值试连（Key 为脱敏串时后端回退库值），
      // 成功才落库——错 Key 不再覆盖已存配置；失败只提示不保存
      const res: any = await request.post('/settings/test-llm',
        { base_url: s.llm_base_url, api_key: s.llm_api_key, model: s.llm_model },
        { headers: { 'X-Quiet': '1' } }).catch((err) => err)
      testResult.value = res?.data || { ok: false, message: '测试失败，请检查网络与配置' }
      if (testResult.value?.ok && weightSum.value === 100) {
        await save()
        // 报告⑩：测试成功此前静默生效——引导另存为命名配置（问答页模型下拉才可选）
        try {
          await ElMessageBox.confirm(
            '连接成功，已保存为当前生效配置。要再另存为一套命名配置吗？（知识库问答页可按名切换）',
            '保存为新配置', { type: 'success', confirmButtonText: '另存为新配置', cancelButtonText: '不用了' },
          )
          await saveAsProfile()
        } catch { /* 用户选择不另存 */ }
      }
    } else {
      if (weightSum.value === 100) await save() // 测试前静默保存（权重合法时）
      const res: any = await request.post('/settings/test-embedding',
        {}, { headers: { 'X-Quiet': '1' } }).catch((err) => err)
      testResult.value = res?.data || { ok: false, message: '测试失败，请检查网络与配置' }
    }
  } finally { testing.value = false }
}

function restoreDefaults() {
  // 恢复推荐默认值（用户建议5）——BUG-1：全局语义确认（恢复的是全页表单值）
  ElMessageBox.confirm(
    '将把本页全部表单（模型/生成参数/搜索源/采集等）填回推荐默认值（还未保存，需点保存才会生效）。继续？',
    '恢复推荐默认值', { type: 'warning', confirmButtonText: '恢复默认值', cancelButtonText: '取消' },
  ).then(() => {
    tempNum.value = 0.3; maxTokNum.value = 2048
    w.intent = 40; w.quality = 25; w.fresh = 20; w.completeness = 15
    topN.value = 25; delayMin.value = 1.5; delayMax.value = 3.5; dailyLimit.value = 300
    deepThinkQa.value = false; deepThinkSearch.value = false
    ElMessage.success('已填入推荐默认值，记得点保存')
  }).catch(() => { /* 取消 */ })
}

// ---- 多套模型配置 ----
async function loadProfiles() {
  const res: any = await request.get('/settings/profiles').catch(() => null)
  profiles.value = res?.data || []
}
async function saveAsProfile() {
  const value = await safePrompt('给这套配置起个名字（如：DeepSeek / 本地Ollama）', '保存为新配置',
    { inputValue: activeProfile.value || `${s.llm_model || '默认配置'}` })
  if (!value) return
  if (weightSum.value !== 100) return ElMessage.error('请先到高级设置把打分权重修正为总和 100')
  const res: any = await request.post('/settings/profiles', {
    name: value, base_url: s.llm_base_url, api_key: s.llm_api_key, model: s.llm_model,
  }).catch(() => null)
  if (!res) return
  profiles.value = res.data
  activeProfile.value = value
  ElMessage.success('已保存并切换到该配置')
}
async function switchProfile(name: string) {
  const res: any = await request.post('/settings/profiles/switch', { name }).catch(() => null)
  if (res) {
    await load()
    ElMessage.success(`已切换到「${name}」`)
  } else {
    activeProfile.value = s.active_llm_profile || ''
  }
}
async function deleteProfile() {
  if (!activeProfile.value) return ElMessage.warning('请先选择要删除的配置')
  const res: any = await request.delete(`/settings/profiles/${encodeURIComponent(activeProfile.value)}`).catch(() => null)
  if (!res?.data) return  // 审查#9：失败不置空 activeProfile（拦截器已 toast）
  profiles.value = res.data
  activeProfile.value = ''
  ElMessage.success('配置已删除')
}

// ---- 存储路径 ----
async function loadDataRoot() {
  const res: any = await request.get('/settings/data-root').catch(() => null)
  if (res) {
    dataRoot.value = res.data
    newDataRoot.value = res.data.custom_root || ''
  }
}
async function saveDataRoot() {
  savingRoot.value = true
  try {
    const res: any = await request.post('/settings/data-root', { data_root: newDataRoot.value })
    ElMessage.success(res.msg)
    loadDataRoot()
  } catch { /* 已提示 */ } finally { savingRoot.value = false }
}

// v4 条3：一键清除演示资料
async function clearDemo() {
  if (!(await safeConfirm('将删除全部演示视频与演示项目（带「演示」角标的），确定？', '清除演示资料', { type: 'warning' }))) return
  const res: any = await request.post('/settings/clear-demo', {}).catch(() => null)
  if (!res) return
  ElMessage.success(res.msg)
}

async function changePwd() {
  const res: any = await request.post('/auth/password', { old_password: pwd.old, new_password: pwd.new }).catch(() => null)
  if (!res) return
  ElMessage.success('密码已修改')
  pwd.old = ''; pwd.new = ''
}

// ---- Prompt 模板 ----
const prompts = ref<any[]>([])
const currentPrompt = ref<any>(null)
const TITLES: Record<string, string> = {
  video_enrich: '视频身份证增强', qa_intent: '问答意图分流', qa_answer: '问知识回答契约',
  search_clarify: '搜索意图澄清', search_keywords: '多方向关键词', search_score: '搜索精打分',
  wiki_compile: '知识页编译', note_draft: 'AI 辅助创作',
  // 报告#31：补齐其余 7 个模板的中文映射（此前中英文混排无规律）
  ai_analysis: 'AI 视频分析', ai_chapters: '章节自动标记', folder_checkup: '分类体检与修复',
  qa_answer_expand: '知识扩展重答', qa_verify_hits: '问答命中校验', search_synthesize: '搜索综合答案',
  study_teacher: '学习老师教学',
}
function promptTitle(name: string) { return TITLES[name] || name }
async function loadPrompts() {
  const res: any = await request.get('/settings/prompts').catch(() => null)
  prompts.value = res?.data || []
}
async function openPrompt(name: string) {
  const res: any = await request.get(`/settings/prompts/${name}`).catch(() => null)
  currentPrompt.value = res?.data
}
async function savePrompt() {
  const res: any = await request.put(`/settings/prompts/${currentPrompt.value.name}`, { content: currentPrompt.value.content }).catch(() => null)
  if (!res) return
  ElMessage.success('模板已保存，下次 AI 调用生效')
  loadPrompts()
}
async function resetPrompt() {
  const res: any = await request.post(`/settings/prompts/${currentPrompt.value.name}/reset`).catch(() => null)
  if (!res) return
  ElMessage.success('已恢复默认')
  openPrompt(currentPrompt.value.name)
  loadPrompts()
}

// ---- v1.5 扫码登录（抖音） ----
const qrStarting = ref(false)
const qrState = ref('idle')
const qrMsg = ref('')
let qrTimer: any = null

async function startDouyinQr() {
  qrStarting.value = true
  try {
    const res: any = await request.post('/accounts/qr-login/start')
    qrState.value = res?.data?.state || 'opening'
    qrMsg.value = res?.msg || '登录窗口已打开，请用抖音 App 扫码'
    pollQr()
  } catch (e: any) {
    // 拦截器 reject 的是 body {code,data,msg}（修：e?.response 取不到值恒显「启动失败」）
    qrMsg.value = e?.msg || e?.response?.data?.msg || '启动失败'
    qrState.value = 'failed'
  } finally {
    qrStarting.value = false
  }
}
function pollQr() {
  if (qrTimer) clearInterval(qrTimer)
  qrTimer = setInterval(async () => {
    const res: any = await request.get('/accounts/qr-login/status').catch(() => null)
    if (!res?.data) return
    qrState.value = res.data.state
    qrMsg.value = res.data.msg || ''
    if (['logged_in', 'timeout', 'cancelled', 'failed'].includes(res.data.state)) {
      clearInterval(qrTimer); qrTimer = null
      if (res.data.state === 'logged_in') ElMessage.success('扫码成功，请点「保存登录态」')
    }
  }, 2000)
}
async function cancelQr() {
  await request.post('/accounts/qr-login/cancel').catch(() => null)
  if (qrTimer) { clearInterval(qrTimer); qrTimer = null }
  qrState.value = 'cancelled'; qrMsg.value = '已取消登录'
}
async function commitDouyinQr() {
  const res: any = await request.post('/accounts/qr-login/commit').catch(() => null)
  if (!res) return
  ElMessage.success(res.msg)
  qrState.value = 'idle'; qrMsg.value = ''
}
async function clearDouyinLogin() {
  if (!(await safeConfirm('将清除抖音登录态（历史数据保留），确定？', '清空登录态', { type: 'warning' }))) return
  await request.post('/accounts/qr-login/cancel').catch(() => null)
  // 删除 active 账号记录
  const list: any = await request.get('/accounts').catch(() => null)
  if (!list) return
  for (const a of list?.data || []) {
    if (a.is_active) await request.delete(`/accounts/${a.id}`).catch(() => null)
  }
  ElMessage.success('已清空抖音登录态')
}

// 报告#7：B站清空登录态（后端置空 bili_cookie；与抖音卡同构）
async function clearBiliLogin() {
  if (!(await safeConfirm('将清除 B站登录态（历史数据保留），确定？', '清空登录态', { type: 'warning' }))) return
  cancelBiliQr()  // 停掉进行中的扫码轮询（纯前端状态复位）
  const res: any = await request.post('/accounts/bili/clear').catch(() => null)
  if (res) ElMessage.success(res.msg || '已清空 B站登录态')
  loadCookieHealth()
}

// ---- D2 恢复：抖音 Cookie 登录（旧版四通道，与扫码并存可切换）----
const douyinLoginMode = ref<'qr' | 'cookie'>('qr')
const manualCookie = ref('')
const cookieLoading = ref(false)
const parsing = ref(false)
const parsed = ref<any>(null) // Cookie 智能识别结果
const forceAvailable = ref(false)

async function cdpCookie() {
  cookieLoading.value = true
  try {
    await request.post('/accounts/cdp-cookie')
    ElMessage.success('Cookie 读取成功')
    loadCookieHealth()
  } catch { /* 已提示（含引导一键脚本） */ } finally { cookieLoading.value = false }
}
async function autoCookie() {
  cookieLoading.value = true
  try {
    await request.post('/accounts/auto-cookie', { browser: 'chrome' })
    ElMessage.success('Cookie 读取成功')
    loadCookieHealth()
  } catch { /* 拦截器已提示（失败引导手动粘贴） */ } finally { cookieLoading.value = false }
}
function copyCookieScript() {
  const script = 'copy(document.cookie)'
  try {
    navigator.clipboard?.writeText(script)
    ElMessage.success('脚本已复制！去抖音网页版 F12 → 控制台 → 粘贴回车，Cookie 已在剪贴板，回来点「保存并校验」')
  } catch {
    ElMessage.info('复制失败，请手动复制：copy(document.cookie)')
  }
}
async function parseCookie() {
  if (!manualCookie.value.trim()) return ElMessage.warning('请先把抓包内容粘贴进来')
  parsing.value = true
  try {
    const res: any = await request.post('/accounts/parse-cookie', { text: manualCookie.value })
    parsed.value = res.data
    // 识别成功后把提取出的 Cookie 回填输入框（保存直接可用）
    if (res.data.ok) manualCookie.value = res.data.cookie
    forceAvailable.value = !!res.data.ok
  } catch { /* 已提示 */ } finally { parsing.value = false }
}
async function saveManualCookie(force = false) {
  if (!manualCookie.value.trim()) return ElMessage.warning('请先粘贴 Cookie 内容')
  cookieLoading.value = true
  try {
    const res: any = await request.post('/accounts/manual',
      { cookie: manualCookie.value, force })
    ElMessage.success(res.msg || '登录态已保存且校验有效')
    parsed.value = null
    forceAvailable.value = false
    loadCookieHealth()
  } catch (e: any) {
    // 校验失败：凭证键齐全时给出「强制保存」出口（拦截器 reject 的是 body {code,data,msg}）
    forceAvailable.value = !!e?.data?.force_available
  } finally { cookieLoading.value = false }
}

// ---- v1.5 B站扫码 ----
const biliQrLoading = ref(false)
const biliQrKey = ref('')
const biliQrUrl = ref('')
const biliQrDataUrl = ref('')  // D1：真二维码图片（qrcode 库渲染）
const biliQrFailed = ref(false)  // 渲染失败标志（评审：避免永久显示「生成中」）
const biliQrMsg = ref('')
let biliQrTimer: any = null

// D2：B站 Cookie 登录通道（与扫码并存可切换）
const biliLoginMode = ref<'qr' | 'cookie'>('qr')
const biliManualCookie = ref('')
const biliCookieLoading = ref(false)

/** 扫码失败分类文案（网络/风控/过期/其他——给用户可操作的下一步）。 */
function classifyBiliQrError(msg: string): string {
  const m = msg || ''
  if (/轮询失败|网络|timeout|超时|连接|Connection/i.test(m)) {
    return '网络异常：扫码状态获取失败，请检查网络后重试'
  }
  if (/code=-|风控|拒绝|forbid|ban/i.test(m)) {
    return '触发 B站风控：请稍后再试，或改用「Cookie 登录」方式'
  }
  return m ? `扫码失败：${m}` : '扫码失败，请重新生成二维码'
}

async function startBiliQr() {
  biliQrLoading.value = true
  try {
    const res: any = await request.post('/accounts/bili-qr/start')
    biliQrKey.value = res?.data?.qrcode_key || ''
    biliQrUrl.value = res?.data?.qr_url || ''
    biliQrMsg.value = '等待扫码…'
    biliQrDataUrl.value = ''
    biliQrFailed.value = false
    if (biliQrUrl.value) {
      QRCode.toDataURL(biliQrUrl.value, { width: 180, margin: 1 }).then((u: string) => {
        biliQrDataUrl.value = u
      }).catch(() => { biliQrFailed.value = true })
    }
    if (biliQrTimer) clearInterval(biliQrTimer)
    biliQrTimer = setInterval(async () => {
      const st: any = await request.post('/accounts/bili-qr/poll', { qrcode_key: biliQrKey.value }).catch(() => null)
      if (!st?.data) return
      biliQrMsg.value = st.data.msg || st.data.status
      if (st.data.status === 'ok') {
        clearInterval(biliQrTimer); biliQrTimer = null
        try {
          await request.post('/accounts/bili-qr/commit', { cookie: st.data.cookie })
          // 修复：扫码成功明确 toast + 登录态即时刷新（横幅/红标同源 /accounts/health）
          ElMessage.success('B站登录成功')
          biliQrMsg.value = '登录成功，已保存'
          await loadCookieHealth()
        } catch { /* 拦截器已提示（如 Cookie 缺 SESSDATA） */ }
        biliQrKey.value = ''
      } else if (st.data.status === 'expired') {
        clearInterval(biliQrTimer); biliQrTimer = null
        biliQrMsg.value = '二维码已过期，请重新生成'
        ElMessage.warning('二维码已过期，请重新生成二维码')
      } else if (st.data.status === 'failed') {
        clearInterval(biliQrTimer); biliQrTimer = null
        const tip = classifyBiliQrError(st.data.msg || '')
        biliQrMsg.value = tip
        ElMessage.error(tip)
      }
    }, 2500)
  } finally {
    biliQrLoading.value = false
  }
}
function cancelBiliQr() {
  if (biliQrTimer) { clearInterval(biliQrTimer); biliQrTimer = null }
  biliQrKey.value = ''; biliQrUrl.value = ''; biliQrMsg.value = ''; biliQrDataUrl.value = ''; biliQrFailed.value = false
}

// ---- D2 恢复：B站 Cookie 登录（自动读取浏览器 / 手动粘贴）----
async function saveBiliCookieAuto() {
  biliCookieLoading.value = true
  try {
    const res: any = await request.post('/imports/bili-cookie', {}, { timeout: 60000 })
    ElMessage.success(res.msg || 'B站登录态已保存且有效')
    await loadCookieHealth()
  } catch { /* 拦截器已提示（引导手动粘贴） */ } finally { biliCookieLoading.value = false }
}
async function saveBiliCookieManual() {
  if (!biliManualCookie.value.trim()) return ElMessage.warning('请先粘贴 B站 Cookie')
  biliCookieLoading.value = true
  try {
    const res: any = await request.post('/imports/bili-cookie', { cookie: biliManualCookie.value.trim() })
    ElMessage.success(res.msg || 'B站登录态已保存且有效')
    biliManualCookie.value = ''
    await loadCookieHealth()
  } catch { /* 拦截器已提示 */ } finally { biliCookieLoading.value = false }
}

// ---- v1.5 零摩擦入库书签 ----
const inboxLoading = ref(false)
const inboxBookmark = ref('')

async function genInboxToken() {
  inboxLoading.value = true
  try {
    const token = Array.from(crypto.getRandomValues(new Uint8Array(16)))
      .map((b) => b.toString(16).padStart(2, '0')).join('')
    // D7 修复：/settings 路由只注册 GET/PUT——POST 会 405（曾被全局兜底吞成 500）
    await request.put('/settings', { inbox_token: token })
    const base = location.origin
    inboxBookmark.value =
      `javascript:(function(){var u=encodeURIComponent(location.href);var t=encodeURIComponent(document.title);` +
      `window.open('${base}/api/inbox-page?url='+u+'&title='+t+'&token=${token}','_blank')})()`
    ElMessage.success('口令已生成（旧口令已作废）')
  } catch {
    // 审查#9：失败提示（finally 清 loading，但旧版静默吞错=点了没反应）
    ElMessage.error('口令生成失败，请稍后再试')
  } finally {
    inboxLoading.value = false
  }
}
function copyBookmark() {
  navigator.clipboard?.writeText(inboxBookmark.value)
  ElMessage.success('书签脚本已复制，粘贴到浏览器书签栏即可')
}

// ---- 模型设置 UI（第一轮 C 组，对接 B 组契约接口）----
// 契约：GET /settings/models → {asr:[{name,path,dims?}], embedding:[{name,path,dims}]}
//      POST /settings/test-embedding（body 可带 {model_path}）
//      POST /settings/rebuild-vectors + GET /settings/rebuild-progress
//      retrieval_tier ∈ vector/keyword/lite；模型/维度与已有向量不一致时带「需重建」状态
const localModels = ref<{ asr: any[]; embedding: any[] }>({ asr: [], embedding: [] })
const formatWarnings = ref<string[]>([])  // 不支持格式中文拦截提示（T48.5 配套修①）
const scanningModels = ref(false)
const selectedAsrModel = ref('')
const selectedEmbModel = ref('')
const testingEmb = ref(false)
const embTestResult = ref<any>(null)
const savingModelSel = ref(false)
const retrievalTier = ref('')
// v1.6.3：Embedding「当前生效」徽标（本地/云/无）+ 云端配置测试连接
const embTarget = ref<{ kind: string; name: string; dims: number | null }>({ kind: '', name: '', dims: null })
const testingCloudEmb = ref(false)
const cloudEmbTestResult = ref<any>(null)
const needRebuildVectors = ref(false)
const rebuildHint = ref('')
const rebuilding = ref(false)
const rebuildVisible = ref(false)
const rebuildPercent = ref(0)
const rebuildMsg = ref('')
const rebuildStatus = ref<'success' | 'exception' | undefined>(undefined)
let rebuildTimer: any = null

const tierLabel = computed(() => {
  const map: Record<string, string> = {
    vector: '向量检索档（vector）',
    keyword: '关键词检索档（keyword）',
    lite: '轻量检索档（lite）',
  }
  return map[retrievalTier.value] || '未知（接口未返回 retrieval_tier）'
})

/** 需重建/档位状态：models 响应顶层与 GET /settings 两处防御读取（B 组字段名以契约为准）。 */
function applyModelStatus(resp: any, settingsData: any) {
  const src = resp || {}
  const tier = src.retrieval_tier || src.tier || settingsData?.retrieval_tier || ''
  if (tier) retrievalTier.value = String(tier)
  const need = src.need_rebuild ?? src.dims_mismatch ?? settingsData?.need_rebuild
  needRebuildVectors.value = !!need
  rebuildHint.value = src.rebuild_hint || src.mismatch_hint
    || (src.vector_dims && src.model_dims && src.vector_dims !== src.model_dims
      ? `已有向量 ${src.vector_dims} 维 ≠ 当前模型 ${src.model_dims} 维` : '')
}

async function loadLocalModels() {
  const res: any = await request.get('/settings/models', { headers: { 'X-Quiet': '1' } }).catch(() => null)
  if (!res?.data) return
  localModels.value = {
    asr: res.data.asr || [],
    embedding: res.data.embedding || [],
  }
  formatWarnings.value = res.data.format_warnings || []
  // v1.6.3：当前生效目标（本地/云/无）——徽标显示用
  const tier = String(res.data.retrieval_tier || '')
  embTarget.value = {
    kind: tier === 'vector' ? 'cloud' : tier === 'lite' ? 'local' : 'none',
    name: String(res.data.target_model || ''),
    dims: res.data.target_dims ?? null,
  }
  // 选中值回填：优先设置键，其次列表项的 selected/current 标记
  const selAsrEntry: any = localModels.value.asr.find((m: any) => m.selected || m.current) || {}
  const selAsr = selAsrEntry.name || selAsrEntry.path  // ASR 下拉按 name 区分（配套修②）
  const selEmb = (localModels.value.embedding.find((m: any) => m.selected || m.current) || {}).path
  if (!selectedAsrModel.value) selectedAsrModel.value = s.asr_model_path || selAsr || ''
  if (!selectedEmbModel.value) selectedEmbModel.value = s.emb_model_path || selEmb || ''
  applyModelStatus(res.data, s)
}

async function rescanModels() {
  // 识别本地模型（T48.1）：重新扫描 models/ 目录，下拉/维度/格式提示一并刷新
  scanningModels.value = true
  try {
    await loadLocalModels()
    ElMessage.success("已重新扫描 models/ 目录")
  } finally { scanningModels.value = false }
}

async function saveModelSelection() {
  savingModelSel.value = true
  try {
    // 报告⑭：ASR 双配置联动——选 faster-whisper 规格即切 whisper 引擎、选 SenseVoice 即切回，
    // 消除「ASR 本地模型下拉」与「转写引擎 radio」各改各的口径分裂
    const asrSel = selectedAsrModel.value || ''
    const engine = /faster-whisper/i.test(asrSel) ? 'whisper'
      : /sensevoice/i.test(asrSel) ? 'sensevoice' : null
    const payload: Record<string, string> = {
      asr_model_path: asrSel,
      emb_model_path: selectedEmbModel.value,
    }
    if (engine) payload.asr_engine = engine
    await request.put('/settings', payload)
    if (engine) {
      asrEngine.value = engine  // 语音转写 radio 即时同步
      ElMessage.success(`模型选择已保存（转写引擎已联动为 ${engine === 'whisper' ? 'Whisper' : 'SenseVoice'}）`)
    } else {
      ElMessage.success('模型选择已保存')
    }
  } catch (e: any) {
    // 后端白名单未开放该键时给出更明确的引导（其余错误拦截器已提示）
    if (/键|非法|未知道/.test(e?.msg || '')) {
      ElMessage.warning('当前后端尚未开放模型选择保存（AppSetting.KEYS 白名单缺 asr_model_path/emb_model_path），选择暂未持久化')
    }
  } finally { savingModelSel.value = false }
}

function classifyEmbError(msg: string): string {
  const m = msg || ''
  if (/未配置|NotConfigured|请先/.test(m)) return `未配置：${m}`
  if (/timeout|超时|网络|Connection|连接/.test(m)) return `网络错误：${m}`
  if (/HTTP\s?\d{3}/.test(m)) return `接口错误：${m}`
  return m || '测试失败，请检查模型与配置'
}

async function testLocalEmbedding() {
  testingEmb.value = true
  embTestResult.value = null
  try {
    // 契约：body 可带 {model_path}；结果含维度与耗时
    const res: any = await request.post('/settings/test-embedding',
      { model_path: selectedEmbModel.value || '' },
      { headers: { 'X-Quiet': '1' } }).catch((err) => err)
    const d = res?.data || {}
    const okFlag = !!(d.ok ?? res?.code === 0)
    const dims = d.dims || d.dim || 0
    const elapsed = d.elapsed_ms ?? d.latency_ms
    embTestResult.value = {
      ok: okFlag,
      message: okFlag
        ? `向量化成功，维度 ${dims}${elapsed != null ? `，耗时 ${elapsed}ms` : ''}`
        : classifyEmbError(d.message || res?.msg || ''),
    }
  } finally { testingEmb.value = false }
}

async function testCloudEmbedding() {
  // v1.6.3：云端 Embedding「先测试成功再保存」——用表单当前值试连（不落库）
  testingCloudEmb.value = true
  cloudEmbTestResult.value = null
  try {
    const res: any = await request.post('/settings/test-embedding', {
      base_url: s.emb_base_url || s.llm_base_url || '',
      api_key: s.emb_api_key || s.llm_api_key || '',
      model: s.emb_model || s.llm_model || '',
    }, { headers: { 'X-Quiet': '1' } }).catch((err) => err)
    const d = res?.data || {}
    const okFlag = !!(d.ok ?? res?.code === 0)
    const dims = d.dims || d.dim || 0
    const elapsed = d.elapsed_ms ?? d.latency_ms
    cloudEmbTestResult.value = {
      ok: okFlag,
      message: okFlag
        ? `连接成功，维度 ${dims}${elapsed != null ? `，耗时 ${elapsed}ms` : ''}——现在点「保存设置」生效`
        : classifyEmbError(d.message || res?.msg || ''),
    }
  } finally { testingCloudEmb.value = false }
}

// BUG-6（20261129 拍板）：重建弹窗单选两档——kb=仅知识库向量库 / all=身份证+知识库（全量，默认）
const rebuildScope = ref<'kb' | 'all'>('all')

async function rebuildVectors(scope?: 'kb' | 'all') {
  const sc = scope || rebuildScope.value
  const scopeText = sc === 'all'
    ? '身份证+知识库向量库（全量）——知识库全部已入库视频重建 + 身份证库全量刷新'
    : '仅知识库向量库——只重建已入知识库的视频（移出知识库/垃圾标记的按设计跳过）'
  try {
    await ElMessageBox.confirm(
      `将为「${scopeText}」重建向量索引（视频较多时耗时较长）。更换 Embedding 模型/维度后必须重建才能正确检索。开始重建？`,
      '一键重建向量库', { type: 'warning', confirmButtonText: '开始重建', cancelButtonText: '取消' })
  } catch { return }
  rebuilding.value = true
  rebuildVisible.value = true
  rebuildPercent.value = 0
  rebuildStatus.value = undefined
  rebuildMsg.value = '重建已启动…'
  try {
    const res: any = await request.post('/settings/rebuild-vectors', { scope: sc })
    rebuildMsg.value = res?.msg || '重建进行中…'
    pollRebuildProgress()
  } catch {
    rebuilding.value = false
    rebuildMsg.value = '重建启动失败'
  }
}

function pollRebuildProgress() {
  if (rebuildTimer) clearInterval(rebuildTimer)
  rebuildTimer = setInterval(async () => {
    const st: any = await request.get('/settings/rebuild-progress', { headers: { 'X-Quiet': '1' } }).catch(() => null)
    if (!st?.data) return
    const d = st.data
    // 防御读取：percent 优先，其次 done/total 换算（B 组字段名以契约为准）
    const total = d.total || 0
    const done = d.done ?? d.processed ?? 0
    rebuildPercent.value = Math.min(100, Math.round(
      d.percent ?? (total ? (done / total) * 100 : 0)))
    rebuildMsg.value = d.message || `进度 ${done}/${total || '?'}`
    const status = d.status || ''
    if (status === 'done' || status === 'finished' || d.finished) {
      clearInterval(rebuildTimer); rebuildTimer = null
      rebuilding.value = false
      rebuildPercent.value = 100
      rebuildStatus.value = 'success'
      rebuildMsg.value = d.message || '全库向量重建完成'
      ElMessage.success('全库向量重建完成')
      needRebuildVectors.value = false
    } else if (status === 'failed' || status === 'error') {
      clearInterval(rebuildTimer); rebuildTimer = null
      rebuilding.value = false
      rebuildStatus.value = 'exception'
      rebuildMsg.value = d.message || '重建失败，请查看 logs/ 日志'
      ElMessage.error(rebuildMsg.value)
    }
  }, 2000)
}

  // ---- 生命周期钩子体（原 SettingsView.vue 的 onMounted/onUnmounted 体，原文搬入）----
  // 定义在 buildState 作用域内——与上述状态/函数同作用域，钩子体可闭包引用它们。
  // P3 修（20261119）：原 SettingsView 只 import useRoute 从未实例化——
  // route.query.anchor 恒 ReferenceError，K4 跨页锚点跳转一直是坏的
  const route = useRoute()

  function _mountedHook() {
  load().finally(() => loadLocalModels()) // 等设置加载完再回填模型选中值/档位状态
  loadProfiles(); loadPrompts(); loadDataRoot(); loadTemplates(); loadStoragePaths()
  loadCookieHealth(); loadAsr(); loadAsrTemplates(); loadKg(); loadMcp(); loadVersion(); loadGpu(); loadAsrProfiles(); loadEmbProfiles()
  // K4：跨页跳转锚点（?anchor=accounts）——滚动到「账户与安全」分区卡片；
  // v1.6.3：anchor=douyin-account（向导扫码引导）滚到「抖音登录态」卡
  const anchor = (route.query.anchor as string) || ''
  if (anchor) {
    const kw = (anchor === 'douyin-account' ? '抖音登录态'
                : anchor === 'external' ? '搜索与检索'  // v1.7.0 通道体检锚点
                : '账户与安全')
    setTimeout(() => {
      const cards = Array.from(document.querySelectorAll('.el-card__header'))
      const hit = cards.find((c) => c.textContent?.includes(kw))
      hit?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    }, 400)
  }
  }
  // 小问题修复：卸载时清掉各轮询定时器（否则组件销毁后仍在发请求/触发 console 告警）
  function _unmountedHook() {
  if (qrTimer) { clearInterval(qrTimer); qrTimer = null }
  if (biliQrTimer) { clearInterval(biliQrTimer); biliQrTimer = null }
  if (rebuildTimer) { clearInterval(rebuildTimer); rebuildTimer = null }
  if (asrReadyTimer) { clearInterval(asrReadyTimer); asrReadyTimer = null }  // 复审修
  stopAsrDlPoll() // bug#1：转写进度轮询一并清理
  // 审查#2：状态是模块级单例，仅清 timer 不复位标志——下载/重建进行中离开设置页后
  // 回来按钮永久转圈（再无 timer 能复位）。复位 UI 标志解除卡死，可重新发起
  asrDownloading.value = false
  rebuilding.value = false
  rebuildVisible.value = false
  asrDl.visible = false
  }

  return {
    EDITABLE_PATH_KEYS, TITLES, activateAsrProfile, activeProfile,
    advForm, agentPermMode, aiExporting, appVersion,
    applyAsrTpl, applyModelStatus, applyTemplate, asrChain,
    asrCloud, asrCloudTpl, asrDl, asrDlPercent,
    asrDlText, asrDlTimer, asrDownloading, asrEngine,
    asrMode, asrProfiles, asrProfilesActive, asrReadyTimer,
    asrState, asrTemplates, asrTplHint, auditPrivacyAck,
    autoCookie, autoLogin, backupFile, backupIncludeVideos,
    backupLoading, biliCookieLoading, biliLoginMode, biliManualCookie,
    biliQrDataUrl, biliQrFailed, biliQrKey, biliQrLoading,
    biliQrMsg, biliQrTimer, biliQrUrl, browseTo,
    builtinTemplates, cancelBiliQr, cancelQr, cdpCookie,
    chainPutsLocalFirst, changePwd, checkUpdate, checkingUpdate,
    classifyBiliQrError, classifyEmbError, clearBiliLogin, clearCache,
    clearDemo, clearDouyinLogin, clearingCache, cloudEmbTestResult,
    collectAuto, collectPayload, commentsCfg, commitDouyinQr,
    confirmCloudPrivacy, cookieExpired, cookieLoading, copyBookmark,
    copyCookieScript, copyMcpConfig, copyMcpToken, currentPrompt,
    customTemplates, dailyLimit, dataRoot, deepThinkQa,
    deepThinkSearch, delayMax, delayMin, deleteAsrProfile,
    deleteProfile, deleteTemplate, douyinLoginMode, downloadAsrModel,
    editablePath, embTarget, embTestResult, exportAiReadable,
    exportBackup, externalDetails, externalResult, fmtMb,
    forceAvailable, formatSize, formatWarnings, genInboxToken,
    genMcpToken, ghEnabled, gpuEnabled, gpuState,
    importBackup, inboxBookmark, inboxLoading, isCustomTpl,
    kgStat, load, loadAsr, loadAsrProfiles,
    loadAsrTemplates, loadCookieHealth, loadDataRoot, loadEmbProfiles, loadGpu,
    loadKg, loadLocalModels, loadMcp, loadProfiles,
    loadPrompts, loadStoragePaths, loadTemplates, loadVersion,
    loadVideoDirs, localEmbed, localModels, manualCookie,
    maxTokNum, mcpDangerous, mcpStat, migrateVideos,
    migrating, needRebuildVectors, newDataRoot, newEmbProfileName, newProfileName,
    onAsrChainChange, onBackupFile, onEmbChainChange, onEmbDimsChange,
    openNativePicker, openPicker,
    openPrompt, parseCookie, parsed, parsing, pickStoragePath,
    pickCurrent, pickerCurrent, pickerDirs, pickerParent,    pickerTarget, pickerVisible, pollQr, pollRebuildProgress,
    probingExternal, profileTestMsg, profileTestOk, profileTesting, profiles,
    promptTitle, prompts, pwd, qrMsg,
    qrStarting, qrState, qrTimer, rebuildHint,
    rebuildMsg, rebuildPercent, rebuildScope, rebuildStatus, rebuildTimer,
    rebuildVectors, rebuildVisible, rebuilding, rescanModels,
    resetPrompt, restoreDefaults, restoreStoragePath, restoreVideoDir,
    restoring, retrievalTier, s, save,
    saveAgentPermMode, saveAsProfile, saveAsrBlock, saveAsrCloud, saveAsrProfile,
    saveAutoLogin, saveBiliCookieAuto, saveBiliCookieManual, saveCollectSection,
    saveDataRoot, saveEmbBlock, saveEmbProfile, saveGpuEnabled, saveLlmBlock,
    saveManualCookie, saveMcpDangerous, saveModelSelection, saveParamsBlock,
    savePrompt, saveSecurity, saveStoragePath,
    saveTemplate, saveVideoDirs, saving,
    savingAsrBlock, savingCollectSection, savingEmbBlock, savingLlmBlock,
    savingModelSel, savingParamsBlock, savingRoot, savingVideoStore,
    scanningModels, securityAnswer, securityQuestion, selectedAsrModel,
    selectedEmbModel, srcBili, srcCard, srcDouyin,
    srcLocal, staleDays, startAsrDlPoll, startBiliQr,
    startDouyinQr, stopAsrDlPoll, storageItems,
    switchProfile, tempNum, templates, test,
    testAsrProfile, testCloud, testCloudEmbedding, testCloudMsg,
    testExternal, testLocal, testLocalEmbedding, testLocalMsg,
    testResult, testing, testingCloud, testingCloudEmb,
    testingEmb, testingLocal, tierLabel, topN,
    tplName, updateHint, videoDirs, videoPlatforms,
    videoPolicy, videoQuality, videoStore, w,
    webSearch, weightSum, ytKeep,
    activateEmbProfile, asrChain, asrProfiles, asrProfilesActive,
    deleteEmbProfile, deepThinkQa, deepThinkSearch, dimsRebuildHint,
    embChain, embProfiles, embProfilesActive, gpuEnabled, gpuState,
    _mountedHook, _unmountedHook,
  }
}

let _state: any = null
export function useSettingsState() {
  if (!_state) _state = buildState()   // 内部：全部 ref/computed/function 原文搬入
  return _state
}

// 生命周期钩子体（由壳组件 SettingsView.vue 传给 onMounted/onUnmounted 注册）。
// 钩子体定义在 buildState 内（_mountedHook/_unmountedHook），此处只做单例保护包装。
// 单例保护：同一挂载周期只加载一次、清理一次（防重复注册双跑轮询/请求）。
let _lifecycleAttached = false
export function useSettingsLifecycle() {
  const st = useSettingsState()
  return {
    onMounted: () => {
      if (_lifecycleAttached) return
      _lifecycleAttached = true
      st._mountedHook()
    },
    onUnmounted: () => {
      if (!_lifecycleAttached) return
      _lifecycleAttached = false
      st._unmountedHook()
    },
  }
}
