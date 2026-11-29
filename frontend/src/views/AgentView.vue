<template>
  <div>
    <!-- 3.3 一键流程 -->
    <el-card>
      <template #header><b>一键流程（高频组合固化）</b><HelpDot text="把最常用的整套操作打包成一键按钮，省去一步步点。两个按钮分别对应「链接入库全流程」和「全库健康检查」。" /></template>
      <el-button type="primary" :loading="flowLoading" @click="runFlow('full_collect', flowUrl)">
        链接 → 采集 → 入库 → 总结 → 归类
      </el-button>
      <el-input v-model="flowUrl" placeholder="粘贴视频链接/分享文本" style="width:320px;margin-left:10px" clearable />
      <el-button :loading="flowLoading" style="margin-left:10px" @click="runFlow('health_check')">
        全库体检 → 修复建议
      </el-button>
      <HelpDot text="检查全库数据的健康情况（失效链接、缺字幕等）并给出修复建议，只提醒不自动改动。" />
    </el-card>

    <!-- 3.2 懒人对话（预算制 function calling + R3 治理） -->
    <el-card style="margin-top:16px">
      <template #header>
        <b>懒人助手（丢一句话、一个链接或一张截图自动干活）</b>
        <HelpDot text="丢一句话、一个链接或一张截图，AI 自己调用需要的功能帮你干活。设个 token 预算防超支，超了会停下来问你。" />
      </template>
      <!-- UI 重排（20261116）：预算/累计/会话操作拆出 header 成独立工具行——此前全挤标题行 -->
      <div class="agent-toolbar">
        <div class="toolbar-left">
          <span class="tip">预算上限</span>
          <el-input-number v-model="budget" :min="1000" :max="500000" :step="5000"
            size="small" style="width:120px" />
          <span class="tip">tokens（超了停下问你）</span>
          <!-- 逐轮累计消耗徽标（建议15④ 成本护栏） -->
          <el-tag type="info" size="small" effect="plain" style="margin-left:8px">
            本会话累计 {{ totalTokens }} tokens ≈ {{ totalCost }} 元
          </el-tag>
        </div>
        <div class="toolbar-right">
          <!-- 报告⑯：历史会话下拉（此前只有新对话/清空，切页找不到旧对话） -->
          <el-select v-model="sessionId" size="small" style="width:240px"
            placeholder="历史会话" filterable @change="onPickSession"
            @visible-change="(v: boolean) => v && loadSessions()">
            <el-option v-for="s in agentSessions" :key="s.session_id" :value="s.session_id"
              :label="`${(s.title || '会话').slice(0, 16)}（${(s.last_at || '').slice(5, 16)}）`" />
          </el-select>
          <el-button size="small" @click="newSession">新对话</el-button>
          <el-button size="small" type="danger" plain @click="clearHistory">清空历史</el-button>
        </div>
      </div>
      <div class="chat-log">
        <EmptyArt v-if="!messages.length" compact>
          <span style="color:var(--vkb-text-3);font-size:13px">问点什么吧——我能查知识库、看视频、跑工具</span>
        </EmptyArt>
        <div v-for="(m, i) in messages" :key="i" :class="['chat-row', m.role]">
          <b>{{ m.role === 'user' ? '我' : '助手' }}：</b>
          <span style="white-space:pre-wrap">{{ m.content }}</span>
          <div v-if="m.images?.length" class="img-row">
            <img v-for="(img, j) in m.images" :key="j" :src="img" class="chat-img" alt="附件图片" />
          </div>
          <div v-if="m.steps?.length" class="tip">
            <AppIcon name="Wrench" :size="14" /> 调用了 {{ m.steps.map((s: any) => s.tool).join(' → ') }}｜本轮消耗 {{ m.used_tokens }} tokens（约 {{ m.cost }} 元）
          </div>
          <div v-if="m.over_budget" class="tip" style="color:var(--vkb-warn)">注意：预算超限已停</div>
          <!-- v1.8.4 人工放行确认卡：待确认操作由用户点按钮放行（令牌不进 LLM） -->
          <div v-if="m.pending?.length" class="pending-card">
            <div v-for="(p, j) in m.pending" :key="p.request_id" class="pending-item">
              <div class="tip" style="color:var(--vkb-warn);margin-bottom:2px">待确认操作（{{ p.action }}）——需要你亲自放行</div>
              <ul style="margin:2px 0 8px 18px;padding:0">
                <li v-for="(line, k) in p.checklist" :key="k" style="white-space:pre-wrap">{{ line }}</li>
              </ul>
              <el-button size="small" type="primary" :loading="p._busy" @click="confirmPending(p, m, true)">确认执行</el-button>
              <el-button size="small" :disabled="p._busy" @click="confirmPending(p, m, false)">取消</el-button>
            </div>
          </div>
        </div>
      </div>
      <!-- 截图提问：粘贴/上传图片（建议3） -->
      <div v-if="images.length" class="img-row">
        <div v-for="(img, i) in images" :key="i" class="img-thumb">
          <img :src="img" class="chat-img" alt="待发送图片" />
          <el-button size="small" type="danger" circle plain style="margin-left:4px"
            @click="images.splice(i, 1)">×</el-button>
        </div>
      </div>
      <el-input v-model="input" type="textarea" :rows="2"
        placeholder="例：帮我采集 https://v.douyin.com/xxx 并总结 / 我收藏过哪些 AI 视频 / 直接粘贴截图提问（Enter 发送，Shift+Enter 换行）"
        @paste="onPaste" @keydown.enter.exact.prevent="(e: any) => { if (!e.isComposing) send() }" />
      <div style="margin-top:8px">
        <el-button type="primary" :loading="chatting" @click="send">发送</el-button>
        <el-button @click="fileInput?.click()">上传图片</el-button>
        <span class="tip" style="margin-left:8px">支持 Ctrl+V 粘贴截图（最多 4 张，单张约 2MB 内）</span>
        <input ref="fileInput" type="file" accept="image/*" multiple
          style="display:none" @change="onFile" />
      </div>
    </el-card>
  </div>
</template>

<script setup lang="ts">
/**
 * 懒人模式（3.2 内嵌编排 + 3.3 一键流程 + R3 治理）：
 * 预算制 function calling 对话；新对话/清空历史；token 累计徽标；截图提问。
 */
import { onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import request from '../api/request'
import HelpDot from '../components/HelpDot.vue'
import AppIcon from '../components/AppIcon.vue'
import EmptyArt from '../components/visual/EmptyArt.vue'

const messages = ref<any[]>([])
const input = ref('')
const budget = ref(20000) // R3 成本护栏：默认预算 6 万→2 万
const chatting = ref(false)
const flowLoading = ref(false)
const flowUrl = ref('')
const images = ref<string[]>([]) // 待发送截图（data URL）
const fileInput = ref<HTMLInputElement | null>(null)
const totalTokens = ref(0) // 本会话累计消耗（逐轮累加徽标）
const totalCost = ref('0.0000')

// 会话 id：本地持久化，「新对话」轮换；历史按此恢复/清空
const sessionId = ref(localStorage.getItem('vkb_agent_sid') || newSid())

function newSid(): string {
  return 'sid-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10)
}

function addImageFile(f: File) {
  if (images.value.length >= 4) {
    ElMessage.warning('最多附 4 张图')
    return
  }
  if (f.size > 2 * 1024 * 1024) {
    ElMessage.warning('单张图片请控制在 2MB 内（可先压缩截图）')
    return
  }
  const rd = new FileReader()
  rd.onload = () => images.value.push(String(rd.result))
  rd.readAsDataURL(f)
}

function onPaste(e: ClipboardEvent) {
  const items = e.clipboardData?.items
  if (!items) return
  let hasImage = false
  for (const it of Array.from(items)) {
    if (it.type.startsWith('image/')) {
      const f = it.getAsFile()
      if (f) {
        addImageFile(f)
        hasImage = true
      }
    }
  }
  if (hasImage) e.preventDefault() // 有截图时不把 base64 文本灌进输入框
}

function onFile(e: Event) {
  const el = e.target as HTMLInputElement
  for (const f of Array.from(el.files || [])) addImageFile(f)
  el.value = ''
}

async function send() {
  const text = input.value.trim()
  if (!text && !images.value.length) return
  if (chatting.value) return  // I1：状态防抖（后端 409 也会拦）
  const imgs = [...images.value]
  messages.value.push({ role: 'user', content: text || '（看图回答）', images: imgs })
  input.value = ''
  images.value = []
  chatting.value = true
  // L7：立即插入「思考中」占位气泡（此前发送后界面零反馈，90 秒静默）
  const placeholder = { role: 'assistant', content: '正在思考与调用工具中…（超 90 秒会有提示，请勿重复发送）', placeholder: true }
  messages.value.push(placeholder)
  const started = Date.now()
  try {
    const res: any = await request.post('/agent/chat', {
      message: text, images: imgs, session_id: sessionId.value,
      budget_tokens: budget.value,
    }, { timeout: 180000 })
    const d = res.data
    totalTokens.value += d.used_tokens || 0
    totalCost.value = (Number(totalCost.value) + (d.estimated_cost || 0)).toFixed(4)
    // P3（1b 修复）：标记过滤替代引用比较（响应式代理下 m !== placeholder 恒真→气泡残留）
    messages.value = messages.value.filter((m) => !(m as any).placeholder)
    messages.value.push({
      role: 'assistant', content: d.answer, steps: d.steps,
      used_tokens: d.used_tokens, cost: d.estimated_cost, over_budget: d.over_budget,
    })
    // v1.8.4 人工放行：待确认动作浮出确认卡（用户点按钮 → /agent/confirm）
    if (d.pending_actions?.length) {
      messages.value.push({
        role: 'assistant', content: '',
        pending: d.pending_actions.map((x: any) => ({ ...x, _busy: false })),
      })
    }
  } catch (e: any) {
    messages.value = messages.value.filter((m) => !(m as any).placeholder)
    const dt = Math.round((Date.now() - started) / 1000)
    const msg = e?.msg || e?.response?.data?.msg  // 复审修：拦截器 reject body——e?.response 恒 undefined
    // I1：防重入 409/超时/失败——消息区留下人话痕迹
    messages.value.push({ role: 'assistant', content: msg || `执行失败（${dt} 秒）——可能是网络/模型超时，请稍后重试` })
    // 审查#13：发送失败回填图片/问题，重发不用重新贴图
    if (imgs.length) images.value = [...imgs, ...images.value]
    if (!input.value.trim()) input.value = text
  } finally { chatting.value = false }
}

// v1.8.4 人工放行：确认/取消待确认操作（REST 直达服务端执行——LLM 全程不参与授权）
async function confirmPending(p: any, m: any, approve: boolean) {
  p._busy = true
  try {
    const res: any = await request.post('/agent/confirm',
      { request_id: p.request_id, approve }, { timeout: 180000 })
    const d = res.data || {}
    const line = d.status === 'cancelled'
      ? '已取消，未执行任何操作'
      : '已确认执行：' + JSON.stringify(d.result ?? d).slice(0, 300)
    messages.value.push({ role: 'assistant', content: line })
    m.pending = (m.pending || []).filter((x: any) => x.request_id !== p.request_id)
    ElMessage.success(res.msg || (approve ? '已确认执行' : '已取消'))
  } catch (e: any) {
    ElMessage.error(e?.msg || '确认失败——请重试')
  } finally { p._busy = false }
}

async function runFlow(kind: string, url?: string) {
  flowLoading.value = true
  try {
    const res: any = await request.post('/agent/flow', { kind, url }, { timeout: 300000 })
    // 报告#4：全库体检后端已生成人类可读 report——直接展示，不再把 JSON dump 进对话区
    // I3 人话化：data 为空/null 时只展示 msg（此前 JSON.stringify(null) 甩「null」尾巴）
    const report = res.data?.report
    const content = report || (res.msg + (res.data ? '\n' + JSON.stringify(res.data, null, 2).slice(0, 800) : ''))
    messages.value.push({ role: 'assistant', content })
    ElMessage.success(res.msg || '一键流程完成')
  } catch { /* 已提示 */ } finally { flowLoading.value = false }
}

function newSession() {
  sessionId.value = newSid()
  localStorage.setItem('vkb_agent_sid', sessionId.value)
  messages.value = []
  totalTokens.value = 0
  totalCost.value = '0.0000'
  ElMessage.success('已开始新对话（旧历史仍保留在服务端）')
  loadSessions()
}

// 报告⑯：历史会话列表与切换（后端 /agent/sessions 按 user 行分组取首问做标题）
const agentSessions = ref<any[]>([])
async function loadSessions() {
  const res: any = await request.get('/agent/sessions').catch(() => null)
  agentSessions.value = res?.data || []
}
async function onPickSession(sid: string) {
  if (!sid) return
  localStorage.setItem('vkb_agent_sid', sid)
  await restoreSession()
}

async function restoreSession() {
  const res: any = await request.get('/agent/history',
    { params: { session_id: sessionId.value } }).catch(() => null)
  if (res?.data) {
    // 报告⑯：恢复时读回 meta（工具步骤/消耗徽标此前刷新即丢）
    const rows = res.data.map((h: any) => {
      let meta: any = {}
      try { meta = typeof h.meta === 'string' ? JSON.parse(h.meta || '{}') : (h.meta || {}) } catch { meta = {} }
      return {
        role: h.role, content: h.content,
        steps: meta.steps, used_tokens: meta.used_tokens, cost: meta.estimated_cost,
        over_budget: !!meta.over_budget, images: meta.images,
      }
    })
    messages.value = rows
    // 会话累计徽标按历史行回算
    totalTokens.value = rows.reduce((a: number, m: any) => a + (m.used_tokens || 0), 0)
    totalCost.value = rows.reduce((a: number, m: any) => a + (Number(m.cost) || 0), 0).toFixed(4)
  }
}

async function clearHistory() {
  try {
    await ElMessageBox.confirm('清空当前会话的全部历史记录？（不可恢复）', '清空历史', {
      type: 'warning', confirmButtonText: '清空', cancelButtonText: '取消',
    })
  } catch { return }
  const res: any = await request.post('/agent/history/clear',
    { session_id: sessionId.value }).catch(() => null)
  if (res) {
    messages.value = []
    totalTokens.value = 0
    totalCost.value = '0.0000'
    ElMessage.success('历史已清空')
  }
}

onMounted(async () => {
  localStorage.setItem('vkb_agent_sid', sessionId.value)
  await restoreSession()  // 报告⑯：恢复当前会话（含 meta 徽标）
  loadSessions()
})
</script>

<style scoped>
.chat-log { max-height: 420px; overflow-y: auto; margin-bottom: 10px; }
/* UI 重排（20261116）：助手工具行——左右分组、间距舒展 */
.agent-toolbar {
  display: flex; justify-content: space-between; align-items: center;
  flex-wrap: wrap; gap: 10px 16px; padding: 8px 2px; margin-bottom: 8px;
  border-bottom: 1px solid var(--vkb-bg-block);
}
.toolbar-left, .toolbar-right { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.chat-row { padding: 8px 10px; border-radius: 8px; margin-bottom: 8px; }
.chat-row.user { background: var(--vkb-primary-soft); }
.chat-row.assistant { background: var(--vkb-bg-page); }
.img-row { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 6px; align-items: center; }
.img-thumb { display: flex; align-items: center; }
.chat-img { max-width: 120px; max-height: 90px; border-radius: 6px; border: 1px solid var(--vkb-line); }
/* v1.8.4 人工放行确认卡 */
.pending-card { margin-top: 8px; }
.pending-item { background: var(--vkb-warn-soft); border: 1px solid var(--vkb-warn-soft); border-radius: 8px; padding: 10px 12px; margin-top: 6px; }
</style>
