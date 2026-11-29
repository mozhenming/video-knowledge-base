<template>
  <!-- 01D·B 细网格线页底：引导页的「栅格可视化」语义（DESIGN.md §16.1） -->
  <div class="wizard-page bg-grid">
    <el-card class="wizard-card">
      <template #header>
        <div style="display:flex;justify-content:space-between;align-items:center">
          <b>首次使用向导 · 四步跑通（约 5 分钟）</b>
          <el-button text @click="skip">跳过向导</el-button>
        </div>
      </template>
      <el-steps :active="step" finish-status="success" align-center class="steps">
        <el-step title="① 配置模型" description="AI 自动填写与问答需要（可稍后配置）">
          <template #title>① 配置模型<HelpDot text="告诉软件用哪个 AI 服务（如 DeepSeek、豆包）来做自动填写和问答。不配也能采集，只是 AI 功能不可用。" /></template>
        </el-step>
        <el-step title="② 配置登录态" description="一键读取或手动粘贴 Cookie">
          <template #title>② 配置登录态<HelpDot text="采集要靠你的平台登录凭证（Cookie）读取收藏夹。推荐点「自动读取」一键搞定，失败再按提示手动粘贴。" /></template>
        </el-step>
        <el-step title="③ 存储与策略" description="视频/数据存哪里，视频文件保不保留">
          <template #title>③ 存储与策略<HelpDot text="决定视频文件和数据存到哪里、视频要不要留着。拿不准就用默认值，以后随时能在「设置」里改。" /></template>
        </el-step>
        <el-step title="④ 首次采集" description="选择收藏夹开始采集">
          <template #title>④ 首次采集<HelpDot text="选一个抖音收藏夹试跑一次，熟悉整套流程。采集在后台进行，可以随时回来查看进度。" /></template>
        </el-step>
      </el-steps>

      <!-- 第一步：模型配置 -->
      <div v-if="step === 0" class="step-body">
        <el-alert type="success" :closable="false" style="margin-bottom:16px"
          :title="autoModelsBadge || '已自动检测本地模型：安装包自带的向量/转写模型已自动配置好（无需手动下载）——本项目检索/转写优先使用本地模型，零费用零外网'" />
        <el-alert type="info" :closable="false" style="margin-bottom:16px"
          title="支持 OpenAI 兼容接口：豆包 Ark / DeepSeek / Kimi / 通义 / Ollama 本地模型等（不填也能采集——AI 增强与问答才需要）" />
        <el-form label-width="100px" style="max-width:520px">
          <el-form-item label="Base URL">
            <el-input v-model="model.base_url" placeholder="如 https://api.deepseek.com/v1" />
          </el-form-item>
          <el-form-item label="API Key">
            <el-input v-model="model.llm_api_key" type="password" show-password placeholder="加密存储于本机" />
          </el-form-item>
          <el-form-item label="模型名">
            <el-input v-model="model.llm_model" placeholder="如 deepseek-chat" />
          </el-form-item>
          <el-form-item>
            <!-- bug1 修复：保存成功后自动跳第二步；这里同时提供明确的「下一步」主按钮 -->
            <el-button type="primary" :loading="testing" @click="testModel">测试连接</el-button>
            <el-button :loading="saving" @click="saveModel">保存</el-button>
            <el-button v-if="savedOk" type="success" @click="goStep(1)">下一步 →</el-button>
            <el-button v-else text type="primary" @click="goStep(1)">暂不配置，下一步</el-button>
          </el-form-item>
        </el-form>
        <!-- bug2 修复：测试结果单条显示（新结果先清旧的；请求走静默通道不重复弹窗） -->
        <el-alert v-if="testResult" :type="testResult.ok ? 'success' : 'warning'" :closable="false"
          :title="testResult.message" style="max-width:520px" />

        <!-- v1.6.3 E1：ASR 下载选择段撤下——安装时勾选/首启动已自动配置；保留提示行指路 -->
        <el-divider content-position="left">语音转写模型</el-divider>
        <div class="key-tip" style="max-width:560px">
          <b>本地转写模型已随安装包自动配置好</b>（models/sensevoice/，中文准、音频不出本机），开箱即用。
          如果检测到没装上、或想换模型：<b>不用重新安装软件</b>——去「设置 → 模型 → 语音转写（ASR）」
          点「下载模型包」即可在线补下（约 254MB，CPU 可跑），或在同一页换 faster-whisper / 云 ASR。
        </div>
      </div>

      <!-- 第二步：登录态 -->
      <div v-if="step === 1" class="step-body">
        <el-alert type="warning" :closable="false" style="margin-bottom:16px"
          title="请先阅读合规须知：仅采集本人账号、只读、不商用、不二次分发" />
        <!-- v1.6.3 E2：扫码登录引导（二维码不在向导内显示——指路设置页扫码登录区） -->
        <el-alert type="info" :closable="false" style="max-width:560px;margin-bottom:16px"
          title="推荐方式：去「设置 → 抖音登录态」用抖音 App 扫码登录（免抓包）"
          description="扫码登录：点下方按钮跳到设置页 →「抖音登录态」卡片 → 点「扫码登录」→ 用抖音 App 扫一扫即可，全程不用碰 Cookie。本页的自动读取/一键脚本是备选方案。" />
        <el-button size="small" type="primary" plain style="margin-bottom:12px" @click="goScanLogin">
          → 去设置页扫码登录
        </el-button>
        <!-- 0.2：浏览器检测（抖音采集走浏览器通道，缺浏览器提前提示） -->
        <el-alert v-if="browserCheck" :type="browserCheck.ok ? 'success' : 'error'"
          :closable="false" :title="browserCheck.tip" style="max-width:560px;margin-bottom:16px" />
        <el-form label-width="110px" style="max-width:560px">
          <el-form-item label="自动读取">
            <el-button type="primary" :loading="cookieLoading" @click="cdpCookie">
              <AppIcon name="Monitor" :size="16" class="btn-ic" />
              <span>自动读取（推荐·接管浏览器）</span>
            </el-button>
            <el-button :loading="cookieLoading" @click="autoCookie">旧版直读</el-button>
            <div class="key-tip">自动读取会弹出浏览器窗口；要求该浏览器登录过抖音网页版。失败请用下方一键脚本</div>
          </el-form-item>
          <el-form-item label="一键脚本">
            <el-button @click="copyScript"><AppIcon name="Clipboard" :size="16" class="btn-ic" /><span>复制一键脚本</span></el-button>
            <div class="key-tip">在抖音网页版按 F12 → 控制台/Console → 粘贴回车，Cookie 自动进剪贴板，再点下方「保存并校验」即可</div>
          </el-form-item>
          <el-form-item label="智能粘贴（推荐）">
            <el-input v-model="manualCookie" type="textarea" :rows="4"
              placeholder="在 F12 → Network 里随便点开一个请求，把 Request Headers 整段复制粘到这里即可（不用自己找 Cookie 行，系统自动识别）" />
            <div style="margin-top:8px;display:flex;gap:8px">
              <el-button :loading="parsing" @click="parseCookie"><AppIcon name="Search" :size="16" class="btn-ic" /><span>智能识别 Cookie</span></el-button>
              <el-button type="primary" :loading="cookieLoading" @click="saveManual()">保存并校验</el-button>
              <!-- v4 补：凭证齐全但被风控拦时的出口 -->
              <el-button v-if="forceAvailable" type="warning" plain :loading="cookieLoading"
                @click="saveManual(true)">强制保存（跳过校验）</el-button>
            </div>
            <!-- bug6：识别结果可视化——登录凭证键高亮，一眼确认对不对 -->
            <div v-if="parsed" class="parse-result">
              <el-alert :type="parsed.ok ? 'success' : 'warning'" :closable="false" :title="parsed.message" />
              <div v-if="parsed.keys?.length" class="key-list">
                <el-tag v-for="k in parsed.keys" :key="k.name" :type="k.is_auth ? 'danger' : 'info'"
                  class="key-tag" effect="plain">
                  {{ k.name }}={{ String(k.value || '').slice(0, 4) }}…<!-- P3 修：凭证值只显前4位 -->
                </el-tag>
                <div class="key-tip">红色 tag = 登录凭证关键键（sessionid 等）</div>
              </div>
            </div>
          </el-form-item>
        </el-form>
        <el-alert type="success" v-if="accountOk" :closable="false" title="登录态已配置且校验有效" style="max-width:560px" />
        <div style="margin-top:12px">
          <!-- 条目2：上一步（已填数据不丢，随时可回头改） -->
          <el-button @click="prevStep">← 上一步</el-button>
          <el-button text type="primary" @click="goStep(2)">下一步</el-button>
        </div>
      </div>

      <!-- 第三步：存储与策略（0.2：明示默认值 + 文件去向说明） -->
      <div v-if="step === 2" class="step-body">
        <el-alert type="info" :closable="false" style="margin-bottom:16px"
          title="这些文件以后都在这里：下载的视频（MP4）→ 视频保存根目录（按平台自动分子目录）；视频身份证/字幕/数据库/封面 → 数据保存路径。不填=用默认位置（安装目录下），之后随时在「设置 → 产物路径一览」里改" />
        <el-form label-width="150px" style="max-width:620px">
          <el-divider content-position="left">视频文件保存位置（下载的 MP4，按平台自动分子目录）</el-divider>
          <el-form-item label="视频保存根目录">
            <el-input v-model="videoRoot" placeholder="留空=默认 安装目录\video\（推荐）" clearable>
              <template #append>
                <el-button :loading="browseLoading" @click="browseNative">选择文件夹…</el-button>
              </template>
            </el-input>
            <div class="key-tip">默认位置：<b>安装目录\video\</b>（自动建 douyin、bilibili、youtube 三个子目录）。自定义后保存的是你填的路径</div>
          </el-form-item>
          <el-form-item>
            <template #label>视频下载策略 <HelpDot text="决定视频文件要不要留在磁盘：仅提取不留文件（默认）；临时下载转写后删；永久保存长期留着。拿不准就用默认，以后可在「设置 → 高级」改。" /></template>
            <el-radio-group v-model="policy">
              <div style="width:100%">
                <el-radio value="extract_only" style="display:block;margin-bottom:6px">
                  仅提取，不保存视频（推荐·默认）
                  <div class="key-tip">只生成视频身份证和字幕；官方字幕拿不到时自动临时下载→ASR 转写→删，不占磁盘</div>
                </el-radio>
                <el-radio value="temp" style="display:block;margin-bottom:6px">
                  临时下载，提取后自动删除
                  <div class="key-tip">视频下到平台目录，字幕+身份证保存成功后自动删；失败会保留并提示</div>
                </el-radio>
                <el-radio value="keep" style="display:block">
                  下载并永久保存
                  <div class="key-tip">视频长期保留在上面的目录里（占磁盘，适合要反复看/本地学习的）</div>
                </el-radio>
              </div>
            </el-radio-group>
          </el-form-item>
          <el-divider content-position="left">数据保存位置（视频身份证/字幕/封面/数据库）</el-divider>
          <el-form-item label="数据保存路径">
            <el-input v-model="dataRoot" :placeholder="dataDirDefault ? '留空=默认 ' + dataDirDefault + '（推荐）' : '留空=默认（推荐）'" clearable>
              <template #append>
                <el-button :loading="browseLoading" @click="browseNative('data')">选择文件夹…</el-button>
              </template>
            </el-input>
            <!-- BUG-002 修：原文案写死 backend\data——源码形态对、安装形态（{app}\data）失真；
                 改为接口返回的真实 data_dir（两种形态都准），接口失败回退中性文案 -->
            <div class="key-tip">默认位置：<b>{{ dataDirDefault || '安装目录下的 data 目录' }}</b>（视频身份证/字幕/数据库/封面/密钥都在这）。注意：保存后需重启服务生效；请勿指向「视频文件保存位置」或其子目录</div>
          </el-form-item>
          <el-form-item>
            <!-- 条目2：上一步（可回退改模型/登录态；存储已填值不丢） -->
            <el-button @click="prevStep">← 上一步</el-button>
            <el-button type="primary" :loading="savingStorage" @click="saveStorage">保存存储配置</el-button>
            <el-button text type="primary" @click="goStep(3)">用默认值，下一步</el-button>
          </el-form-item>
        </el-form>
      </div>

      <!-- 第四步：首次采集 -->
      <div v-if="step === 3" class="step-body">
        <el-alert type="info" :closable="false" style="margin-bottom:16px"
          title="选择一个收藏夹开始整夹采集。无登录态时可先用演示数据体验（概览页可看效果）" />
        <el-form label-width="110px" style="max-width:560px">
          <el-form-item label="收藏夹">
            <el-select v-model="collectsId" placeholder="点击加载收藏夹列表" style="width:280px" @visible-change="loadOptions">
              <el-option v-for="f in collectsOptions" :key="f.collects_id" :label="`${f.name}（${f.total_number} 条）`"
                :value="f.collects_id" />
            </el-select>
            <el-button style="margin-left:8px" @click="loadOptions(true)">刷新列表</el-button>
          </el-form-item>
          <el-form-item>
            <!-- 报告#26：三档命名全站统一（此前「完整（含知识库）」与其他页「+入知识库」不一致） -->
            <template #label>处理级别 <HelpDot text="取材范围逐档扩大：仅身份证=0 token 只存标题/封面/链接；+AI 自动填写=再生成关键词/摘要/分类建议；+入知识库=再向量化入知识库可被问答检索。" /></template>
            <el-radio-group v-model="aiLevel">
              <el-radio-button value="basic">仅身份证（0 token）</el-radio-button>
              <el-radio-button value="enriched">+AI 自动填写</el-radio-button>
              <el-radio-button value="full">+入知识库</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item>
            <!-- 条目2：上一步 -->
            <el-button @click="prevStep">← 上一步</el-button>
            <!-- 03B·B 扫光（低频重动作）+ 03C·B 磁吸（核心动作物理感，特效预算 #6/#7） -->
            <el-button v-magnet type="primary" class="sweep magnet" :disabled="!collectsId" :loading="collecting" @click="startCollect">
              开始采集
            </el-button>
            <el-button text @click="skip">先去演示数据看看</el-button>
          </el-form-item>
        </el-form>
        <el-progress v-if="taskId" :percentage="progressPct" :status="taskStatus === 'success' ? 'success' : undefined"
          :stroke-width="8" style="max-width:560px" />
        <el-alert v-if="taskStatus === 'success'" type="success" :closable="false" title="首次采集完成！向导结束"
          style="max-width:560px;margin-top:12px" />
      </div>
    </el-card>
  </div>
</template>

<script setup lang="ts">
/**
 * 首次使用向导（PRD 必须实现）：①模型 ②登录态 ③首次采集。
 * 每步中文说明，目标：不懂技术 5 分钟跑通、全程无需命令行。
 */
import { onMounted, onUnmounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import request from '../api/request'
import HelpDot from '../components/HelpDot.vue'
import AppIcon from '../components/AppIcon.vue'
import { vMagnet } from '../composables/useMagnet'

const router = useRouter()
const step = ref(0)

// 条目2：步骤可回退——上一步只动进度，已填数据（模型/Cookie/存储）全部保留
function goStep(n: number) {
  step.value = Math.max(0, Math.min(3, n))
  request.post('/wizard/step', { step: step.value }, { headers: { 'X-Quiet': '1' } }).catch(() => { /* 进度记录失败不阻断向导 */ })
}
function prevStep() {
  if (step.value > 0) goStep(step.value - 1)
}
onMounted(async () => {
  // BUG-002：拉真实数据目录（源码=backend/data，安装形态={app}/data，写死文案必失真一边）
  request.get('/settings/data-root', { headers: { 'X-Quiet': '1' } })
    .then((r: any) => { dataDirDefault.value = r?.data?.data_dir || '' })
    .catch(() => { /* 拿不到回退中性文案，不阻断向导 */ })
  // 恢复上次进度（可继续上一步回看/修改；查询失败从第 0 步开始）
  const res: any = await request.get('/wizard/status', { headers: { 'X-Quiet': '1' } }).catch(() => null)
  const n = res?.data?.current_step
  if (typeof n === 'number' && n >= 1) step.value = Math.min(3, n)
  // v1.6.3 G2：向导亮徽标「已自动加载本地模型 <名>」
  const am = String(res?.data?.auto_models || '')
  autoModelsBadge.value = am ? `已自动加载本地模型：${am}（向量检索/转写开箱即用，无需手动下载）` : ''
})

// v1.6.3 G2：本地模型自动链徽标
const autoModelsBadge = ref('')
// BUG-002：真实默认数据目录（onMounted 从 /settings/data-root 拿；空=回退中性文案）
const dataDirDefault = ref('')
// v1.6.3 E2：跳设置页扫码登录（带锚点滚动到「抖音登录态」卡）
function goScanLogin() {
  skip()
  router.push({ path: '/settings', query: { anchor: 'douyin-account' } })
}

const model = reactive({ base_url: '', llm_api_key: '', llm_model: '' })
const testing = ref(false)
const saving = ref(false)
const testResult = ref<any>(null)
const savedOk = ref(false) // 是否已成功保存（决定按钮显示「下一步」）

// 0.2：浏览器检测（抖音采集依赖 Edge/Chrome，缺失提前提示）
const browserCheck = ref<any>(null)
request.get('/settings/browser-check').then((res: any) => {
  browserCheck.value = res?.data || null
}).catch(() => { /* 检测失败不阻断向导 */ })

// v1.6.3 E1：ASR 模型选择段已撤（安装时自动配置）——不再请求 gpu-check/下载入口

async function testModel() {
  testing.value = true
  testResult.value = null // bug2：先清旧结果，保证界面只有一条提示
  try {
    const saved = await saveSilent()
    if (!saved) return  // 复审修：保存失败不再跑测试（旧版点「测试」毫无反应）
    // X-Quiet 静默请求：结果只渲染到 alert，不由拦截器再弹 message（避免双提示）
    const res: any = await request.post('/settings/test-llm', {}, { headers: { 'X-Quiet': '1' } }).catch((err) => err)
    testResult.value = res?.data || { ok: false, message: '测试失败，请检查配置' }
  } finally { testing.value = false }
}
async function saveSilent(): Promise<boolean> {
  try {
    await request.put('/settings', { llm_base_url: model.base_url, llm_api_key: model.llm_api_key, llm_model: model.llm_model }, { headers: { 'X-Quiet': '1' } })
    return true
  } catch {
    // 复审修：X-Quiet 失败全程无提示——补人话报错
    ElMessage.error('配置保存失败——请检查网络后重试')
    return false
  }
}
async function saveModel() {
  saving.value = true
  testResult.value = null // 保存与测试提示互斥
  try {
    const saved = await saveSilent()
    if (!saved) return  // 复审修：保存失败不置 savedOk（saveSilent 已报错）
    savedOk.value = true
    // v1.6.3：后端保存顺带把本配置自动存入「多套模型配置」列表（同名不覆盖）
    ElMessage.success('模型配置已保存（已自动存入多套配置列表，可在设置页切换）')
    // bug1：保存成功自动跳到第二步（同时按钮区已变为「下一步」可手动点）
    setTimeout(() => { goStep(1) }, 600)
  } catch { /* 拦截器已提示 */ } finally { saving.value = false }
}

// 第二步：登录态
const browser = ref('chrome')
const manualCookie = ref('')
const cookieLoading = ref(false)
const accountOk = ref(false)
const parsing = ref(false)
const forceAvailable = ref(false) // 风控场景的强制保存出口
const parsed = ref<any>(null) // Cookie 智能识别结果（bug6）

// 第三步：存储与策略（v9）
const videoRoot = ref('')
const dataRoot = ref('')
const policy = ref('extract_only')
const savingStorage = ref(false)
const browseLoading = ref(false)

async function browseNative(target: 'video' | 'data' = 'video') {
  browseLoading.value = true
  try {
    const res: any = await request.post('/settings/browse-native', {}, { headers: { 'X-Quiet': '1' } })
    if (res?.data?.chosen) {
      // P3 修（20261118）：按按钮目标分别回填——此前两按钮共用且恒填视频根（数据路径填错框）
      if (target === 'data') dataRoot.value = res.data.path
      else videoRoot.value = res.data.path
      ElMessage.success('已选择：' + res.data.path)
    } else if (res) {
      ElMessage.info(res.msg || '未选择目录')
    }
  } catch { ElMessage.warning('系统选择框打开失败，请手动输入路径') } finally { browseLoading.value = false }
}

function joinDir(root: string, sub: string): string {
  const r = (root || '').trim().replace(/[\\/]+$/, '')
  return r ? `${r}/${sub}` : ''
}

async function saveStorage() {
  savingStorage.value = true
  try {
    // 1) 三平台视频目录（根目录空=恢复默认）
    const dirs: any = { douyin: joinDir(videoRoot.value, 'douyin'), bilibili: joinDir(videoRoot.value, 'bilibili'), youtube: joinDir(videoRoot.value, 'youtube') }
    if (videoRoot.value.trim()) {
      await request.post('/settings/video-dirs', dirs)
    } else {
      await request.post('/settings/video-dirs', { douyin: '', bilibili: '', youtube: '' })
    }
    // 2) 下载策略
    await request.put('/settings', { video_download_policy: policy.value }, { headers: { 'X-Quiet': '1' } })
    // 3) 数据根（重启生效）
    let restartTip = ''
    if (dataRoot.value.trim() !== '') {
      await request.post('/settings/data-root', { data_root: dataRoot.value.trim() })
      restartTip = '；数据保存路径已写入，重启服务后生效'
    }
    ElMessage.success('存储配置已保存' + restartTip)
    setTimeout(() => { goStep(3) }, 800)
  } catch { /* 拦截器已提示（非法路径等） */ } finally { savingStorage.value = false }
}

async function parseCookie() {
  if (!manualCookie.value.trim()) return ElMessage.warning('请先把抓包内容粘贴进来')
  parsing.value = true
  try {
    const res: any = await request.post('/accounts/parse-cookie', { text: manualCookie.value })
    parsed.value = res.data
    // 识别成功后把提取出的 Cookie 回填输入框（保存直接可用）
    if (res.data.ok) manualCookie.value = res.data.cookie
  } catch { /* 已提示 */ } finally { parsing.value = false }
}

// v4 条1②：CDP 接管浏览器自动读取（推荐通道）
async function cdpCookie() {
  cookieLoading.value = true
  try {
    await request.post('/accounts/cdp-cookie')
    accountOk.value = true
    ElMessage.success('Cookie 读取成功')
    goStep(2)
  } catch { /* 已提示（含引导一键脚本） */ } finally { cookieLoading.value = false }
}

// v4 条1③：一键脚本（copy(document.cookie)——比找请求头简单 10 倍）
async function copyScript() {
  const script = 'copy(document.cookie)'
  try {
    await navigator.clipboard.writeText(script)
    ElMessage.success('脚本已复制！去抖音网页版 F12 → 控制台 → 粘贴回车，Cookie 已在剪贴板，回来点「保存并校验」')
  } catch {
    ElMessage.info('复制失败，请手动复制：copy(document.cookie)')
  }
}

async function autoCookie() {
  cookieLoading.value = true
  try {
    await request.post('/accounts/auto-cookie', { browser: browser.value })
    accountOk.value = true
    ElMessage.success('登录态读取成功')
    goStep(2)
  } catch { /* 拦截器已提示（失败引导手动粘贴） */ } finally { cookieLoading.value = false }
}
async function saveManual(force = false) {
  cookieLoading.value = true
  try {
    // manual 接口已支持整段文本智能提取，无需强制先点识别
    const res: any = await request.post('/accounts/manual', { cookie: manualCookie.value, force }, { headers: { 'X-Quiet': force ? '1' : '0' } })
    accountOk.value = true
    ElMessage.success(res.msg)
    goStep(2)
  } catch (err: any) {
    // 风控且凭证齐全 → 提供强制保存出口
    forceAvailable.value = !!(err?.data?.force_available)
  } finally { cookieLoading.value = false }
}

// 第三步：采集
const collectsId = ref('')
const aiLevel = ref('enriched')
const collectsOptions = ref<any[]>([])
const collecting = ref(false)
const taskId = ref<number | null>(null)
const taskStatus = ref('')
const progressPct = ref(0)
let timer: any = null
// 20261111 审计修复（资源泄漏）：离开向导页任务轮询必须停——原无清理，任务未完时
// 定时器永续打 /tasks 接口
onUnmounted(() => {
  if (timer) clearInterval(timer)
  timer = null
})

async function loadOptions(show: boolean) {
  if (!show) return
  try {
    const res: any = await request.get('/tasks/collects/options')
    collectsOptions.value = res.data || []
    if (!collectsOptions.value.length) ElMessage.warning('未取到收藏夹（请确认登录态有效）')
  } catch { /* 已提示 */ }
}

async function startCollect() {
  collecting.value = true
  try {
    const opt = collectsOptions.value.find((f) => f.collects_id === collectsId.value)
    const res: any = await request.post('/tasks/collect', {
      collects_id: collectsId.value,
      collects_name: opt?.name || '',
      ai_level: aiLevel.value,
    })
    taskId.value = res.data.id
    pollTask()
  } catch { /* 已提示 */ } finally { collecting.value = false }
}

function pollTask() {
  // 复审修：先清旧 timer 防叠加（旧版重复触发叠出多个轮询，只记最后一个清不干净）
  if (timer) clearInterval(timer)
  timer = setInterval(async () => {
    if (!taskId.value) return
    const res: any = await request.get(`/tasks/${taskId.value}`).catch(() => null)
    if (!res) return
    taskStatus.value = res.data.status
    const t = res.data
    progressPct.value = t.total_count ? Math.min(100, Math.round((t.progress / t.total_count) * 100)) : (t.status === 'success' ? 100 : 0)  // P3 修：续采虚涨 >100%（对齐 DashboardView 口径）
    if (['success', 'failed', 'aborted'].includes(t.status)) {
      clearInterval(timer)
      collecting.value = false
      if (t.status === 'success') ElMessage.success('采集完成')
      else ElMessage.warning(`任务结束：${t.last_error || t.status}`)
    }
  }, 1500)
}

function skip() {
  router.push('/dashboard')
}
</script>

<style scoped>
/* 01D·B 网格底（.bg-grid 全局类）叠双色浅渐变：引导页底色 */
.wizard-page { min-height: 100vh; display: flex; align-items: center; justify-content: center;
  background-color: var(--vkb-bg-page); padding: 24px; position: relative; }
/* bug#9 排字修复：卡片自适应宽度 + 分区留白，文字不再挤在一起 */
.wizard-card { width: 860px; max-width: 96vw; }
.wizard-card :deep(.el-card__body) { padding: 24px 28px; }
/* 10C·B 粗连线渐变步骤条：完成态填色 / 当前态描边+焦点环 / 未开始灰 / 连线随完成度点亮 */
.steps { margin-bottom: 32px; }
.steps :deep(.el-step__title) { font-size: 14px; line-height: 1.7; }
.steps :deep(.el-step__description) { font-size: 12px; line-height: 1.7; padding: 4px 8px 0; }
.steps :deep(.el-step__head.is-finish .el-step__icon) {
  background: var(--vkb-primary); border-color: var(--vkb-primary); color: var(--vkb-on-primary);
}
.steps :deep(.el-step__head.is-process .el-step__icon) {
  border-color: var(--vkb-primary); color: var(--vkb-primary);
  box-shadow: 0 0 0 3px var(--vkb-primary-soft); /* 当前态焦点环 */
}
/* 连线点亮：EP 用 line-inner 宽度画进度——颜色统一换品牌色（finish 默认绿改品牌） */
.steps :deep(.el-step__line) { background-color: var(--vkb-line-2); height: 2px; }
.steps :deep(.el-step__line-inner) { border-color: var(--vkb-primary); }
.step-body { padding: 12px 16px; }
.step-body :deep(.el-form-item) { margin-bottom: 20px; }
.step-body :deep(.el-form-item__label) { line-height: 1.6; height: auto; min-height: 32px; display: flex; align-items: center; }
.step-body :deep(.el-alert) { line-height: 1.8; }
.step-body :deep(.el-divider--horizontal) { margin: 28px 0 20px; }
.step-body :deep(.el-radio) { margin-bottom: 10px; white-space: normal; line-height: 1.7; height: auto; align-items: flex-start; }
.step-body :deep(.el-radio__label) { line-height: 1.7; }
/* Cookie 智能识别结果（bug6） */
.parse-result { margin-top: 10px; width: 100%; }
.key-list { margin-top: 8px; display: flex; flex-wrap: wrap; gap: 6px; }
.key-tag { font-family: Consolas, monospace; }
.key-tip { font-size: 12px; color: var(--vkb-text-3); margin-top: 6px; line-height: 1.8; }
.key-tip b { color: var(--vkb-text-2); }
/* 按钮内 AppIcon 与文字间距（emoji 前缀替换后的统一样式） */
.btn-ic { margin-right: 5px; }
</style>
