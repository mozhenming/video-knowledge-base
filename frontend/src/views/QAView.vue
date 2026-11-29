<template>
  <el-row :gutter="14" class="qa-layout">
    <!-- 左：会话历史 -->
    <el-col :xs="24" :sm="24" :md="6" :span="6">
      <el-card style="height:100%" body-style="padding:10px;display:flex;flex-direction:column;min-height:0">
        <template #header>
          <b style="font-size:14px">会话历史</b><HelpDot text="每次提问自动存成一个会话，点任意一条能回看当时的问答内容；不用的会话可以删掉。切页回来自动回到上次的对话。" />
          <!-- v1.8.0 条1：新建对话按钮 -->
          <el-button size="small" style="float:right;margin-top:-6px" @click="newSession">+ 新对话</el-button>
        </template>
        <!-- 挂账N17：会话列表独立滚动容器（此前撑破固定高卡片） -->
        <div class="session-scroll">
          <div v-for="s in sessions" :key="s.session_id" class="session-item"
            :class="{ active: s.session_id === sessionId }" @click="openSession(s.session_id)">
            <span class="session-title">{{ s.title }}</span>
            <!-- v3 建议4：删除对话数据入口（本地数据可清理） -->
            <el-icon class="session-del" title="删除该会话" @click.stop="removeSession(s.session_id)"><Delete /></el-icon>
          </div>
          <el-empty v-if="!sessions.length" description="暂无会话" :image-size="60" />
        </div>
      </el-card>
    </el-col>

    <!-- 中：聊天区 -->
    <el-col :xs="24" :sm="24" :md="12" :span="12">
      <el-card style="height:100%" body-style="display:flex;flex-direction:column;padding:14px;min-height:0">
        <div class="chat-scroll">
          <!-- 消息列表 -->
          <div v-for="m in messages" :key="m.id" class="msg" :class="m.role">
            <div class="msg-role">
              {{ m.role === 'user' ? '我' : '知识库助手' }}
              <!-- BUG-13（20261129 拍板）：生成方式角标——⚙ 0token 直出 / 🤖 LLM 回答 -->
              <el-tag v-if="m.role === 'assistant' && m.generated_by === 'zero_token'"
                size="small" type="warning" effect="plain" class="gen-tag">0token 直出</el-tag>
              <el-tag v-else-if="m.role === 'assistant'" size="small" type="primary"
                effect="plain" class="gen-tag">LLM 回答</el-tag>
            </div>
            <div class="msg-body">
              <!-- 深度思考过程（有则折叠展示） -->
              <el-collapse v-if="m.reasoning" class="reasoning-box">
                <el-collapse-item title="深度思考过程（点击展开）">
                  <pre class="reasoning-text">{{ m.reasoning }}</pre>
                </el-collapse-item>
              </el-collapse>
              <!-- 用户消息显示问题正文（v3 bug5①：此前渲染 answer 导致空白蓝条） -->
              <div v-if="m.role === 'user'" class="question-text">{{ m.question }}</div>
              <!-- 回答内容（来源标注渲染） -->
              <div v-else class="answer-text" v-html="renderAnswer(m)" @click="onAnswerClick(m, $event)"></div>
              <!-- 找视频：身份证卡片 -->
              <div v-if="m.videos?.length" class="video-hits">
                <div v-for="v in m.videos" :key="v.id" class="hit-card" @click="openVideo(v)">
                  <img :src="v.cover_url" class="hit-cover" alt="" />
                  <div class="hit-info">
                    <div class="hit-title">{{ v.title }}</div>
                    <div class="hit-brief" v-if="v.brief_desc">
                      <el-tag size="small" :type="({ ai: 'primary', official: 'success', system: 'info' } as any)[v.brief_source] || 'info'" effect="plain" style="flex-shrink:0;transform:scale(0.85);transform-origin:left center">
                        {{ ({ ai: 'AI 生成', official: '官方总结', system: '系统整理' } as any)[v.brief_source] || '系统整理' }}
                      </el-tag>
                      <span class="brief-text">{{ v.brief_desc }}</span>
                    </div>
                    <div>
                      <el-tag size="small" type="success">[知识库]</el-tag>
                      <!-- 条目7③：演示条目角标（贴现有角标风格） -->
                      <el-tag v-if="v.is_demo" size="small" type="warning" effect="dark" style="margin-left:4px">演示</el-tag>
                      <span class="hit-folder">{{ v.folder_path || '' }}</span>
                    </div>
                  </div>
                </div>
              </div>
              <!-- 引用来源（点击跳转；报告建议11：补「复制链接」防平台页自动出声打扰） -->
              <div v-if="m.sources?.length" class="sources">
                <div v-for="(s, i) in m.sources" :key="i" class="source-line">
                  <span class="source-main" @click="jumpSource(s)">
                    <AppIcon name="Paperclip" :size="14" /> {{ s.ref || `[${i + 1}]` }} 《{{ (s.title || '').slice(0, 30) }}》
                    <span v-if="s.ts_ms" class="ts">{{ fmtTs(s.ts_ms) }}</span>
                  </span>
                  <el-button text size="small" class="copy-link-btn" @click.stop="copySourceLink(s)">复制链接</el-button>
                </div>
              </div>
              <!-- 未收录三选项（PRD 5.7.3） -->
              <div v-if="m.options?.length" class="options">
                <el-button v-for="o in m.options" :key="o.key" size="small" @click="handleOption(m, o)">
                  {{ o.label }}
                </el-button>
              </div>
              <!-- 归档/辅助创作按钮（v3 bug4：加 loading 防误以为卡死） -->
              <div v-if="m.role === 'assistant' && !m.options?.length" class="msg-actions">
                <el-button text size="small" :loading="actingKey === m.id + '-archive'" @click="archive(m)">归档到知识库</el-button>
                <el-button text size="small" :loading="actingKey === m.id + '-note'" @click="createNote(m, '笔记')">生成学习笔记</el-button>
                <el-button text size="small" :loading="actingKey === m.id + '-outline'" @click="createNote(m, '大纲')">生成结构化总结</el-button>
            <HelpDot text="把有用的回答存进对应分类的知识页，或让 AI 整理成学习笔记/结构化总结（即大纲），生成后在右侧查看并导出 Word。" />
              </div>
            </div>
          </div>
          <el-empty v-if="!messages.length" description="问我：「我收藏过 XX 吗」或「XX 怎么实现」" />
        </div>

        <!-- 输入区（v5 UI 修复：下拉一行均分、开关并入输入行——单行 7 控件在中栏被挤压） -->
        <div class="chat-input">
          <div class="chat-input-controls">
            <!-- 模型切换器（v3 建议4：对话框内直接切换已保存配置，延续历史对话） -->
            <el-tooltip content="切换对话使用的模型配置（历史上下文延续）" style="flex:1">
              <el-select v-model="activeProfile" placeholder="模型" style="width:100%" @change="switchProfile">
                <el-option v-for="p in profiles" :key="p.name" :label="p.name" :value="p.name" />
              </el-select>
            </el-tooltip>
            <el-select v-model="scopeFolder" placeholder="限定分类（可选）" clearable style="flex:1">
              <el-option v-for="p in folderPaths" :key="p.id" :label="p.path" :value="p.id" />
            </el-select>
          </div>
          <!-- 用户意见：开关独立一行（此前 7 控件挤一行），输入行只留 输入+附图+发送 -->
          <div class="chat-toggles-row">
            <!-- 深度思考开关（用户建议5）：复杂问题开，简单问题关；L6：开启时显式提示慢+贵 -->
            <el-tooltip content="开启后回答先逐步深度推理（更严谨、更慢更耗 token）">
              <div class="think-switch">
                <span class="think-label">深度思考<span v-if="deepThink" class="slow-hint">·回答较慢（1-3 分钟）</span></span>
                <el-switch v-model="deepThink" @change="syncThink" />
              </div>
            </el-tooltip>
            <!-- BUG-13（20261129 拍板）：0token 直出开关——开=完全跳过 LLM（片段直出+寒暄）；关=LLM 为主 -->
            <el-tooltip content="开启后问答不走大模型：命中知识库片段直接展示+寒暄分流（零 token 消耗）；未收录只给转搜索/记录待补。关闭=大模型回答为主、0token 为辅。回答气泡带「0token 直出 / LLM 回答」角标。">
              <div class="think-switch">
                <span class="think-label">0token 直出</span>
                <el-switch v-model="zeroToken" @change="syncZeroToken" />
              </div>
            </el-tooltip>
            <!-- 知识扩展开关（v4 条4）：关=严格知识库；开=知识库为主模型为辅（分段标注） -->
            <el-tooltip content="关闭=严格只依据知识库；开启=知识库为主+模型知识补充（每段标注 [知识库]/[AI补充]）">
              <div class="think-switch">
                <span class="think-label">知识扩展</span>
                <el-switch v-model="knowledgeExpand" @change="syncExpand" />
              </div>
            </el-tooltip>
          </div>
          <!-- 10H·B 拖拽上传：图片可直接拖入输入区（dragover 变色，特效预算 #14） -->
          <div class="chat-input-row drop"
            :class="{ over: dragOver }"
            @dragover.prevent="dragOver = true"
            @dragleave.prevent="dragOver = false"
            @drop.prevent="onDropImages"
            @dragend="dragOver = false">
            <el-input v-model="question" size="large" placeholder="输入问题，回车发送（可附图提问）" @keydown.enter.exact.prevent="(e: any) => { if (!e.isComposing) ask() }" :disabled="asking" />
            <!-- v1.7.0 多模态二期：附图提问（≤8 张，需全模态模型支持） -->
            <el-upload :show-file-list="false" :auto-upload="false" accept="image/*"
              :on-change="onPickImages" multiple :limit="8" :file-limit="8">
              <el-button :disabled="asking" title="附图提问（最多 8 张）">附图{{ pendingImages.length ? `（${pendingImages.length}）` : '' }}</el-button>
            </el-upload>
            <el-button type="primary" size="large" :loading="asking" @click="ask">发送</el-button>
            <HelpDot text="在这里用大白话提问：找视频（「我收藏过 XX 吗」）或问知识（「XX 怎么实现」）都行，回车发送；可附截图让 AI 看图回答（需全模态模型，如 MiMo 全模态）。" />
          </div>
          <div v-if="pendingImages.length" class="img-preview-row">
            <div v-for="(img, i) in pendingImages" :key="i" class="img-thumb">
              <img :src="img" alt="" />
              <span class="img-remove" @click="pendingImages.splice(i, 1)">×</span>
            </div>
          </div>
        </div>
      </el-card>
    </el-col>

    <!-- 右：待补清单 + 生成的笔记（挂账N17：右栏 flex 拉满与左中等高） -->
    <el-col :xs="24" :sm="24" :md="6" :span="6" class="qa-right">
      <el-card body-style="padding:10px;overflow-y:auto" class="qa-right-main">
        <template #header>
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
            <!-- UI 重排：标题+HelpDot 同组防换行（此前窄栏标题断行「题）」掉行） -->
            <span style="display:inline-flex;align-items:center;gap:4px;white-space:nowrap">
              <b style="font-size:14px">待补清单</b>
              <HelpDot text="AI 答不上来的问题（未收录问题）都记在这里，提醒你知识库还缺什么。点问题可以直接重新提问，解决后标记已解决。" />
            </span>
            <el-button size="small" text @click="loadUnanswered">刷新</el-button>
          </div>
        </template>
        <!-- v4 条4：清单条目支持编辑/删除/标记已解决 -->
        <div v-for="u in unanswered" :key="u.id" class="gap-item">
          <div class="gap-q" @click="question = u.question">{{ u.question }}</div>
          <div class="gap-actions">
            <el-button size="small" text type="primary" @click="editUnanswered(u)">改</el-button>
            <el-button size="small" text type="success" @click="resolveUnanswered(u)">已解决</el-button>
            <el-button size="small" text type="danger" @click="removeUnanswered(u)">删</el-button>
          </div>
        </div>
        <el-empty v-if="!unanswered.length" description="暂无缺口" :image-size="60" />
      </el-card>
      <el-card v-if="note" style="margin-top:14px" body-style="padding:10px">
        <template #header>
          <div style="display:flex;justify-content:space-between">
            <b style="font-size:14px">{{ note.note_type }}</b>
            <el-button size="small" type="primary" text @click="exportNote">导出 Word</el-button>
          </div>
        </template>
        <pre class="note-content">{{ note.content }}</pre>
      </el-card>
    </el-col>
  </el-row>
</template>

<script setup lang="ts">
/**
 * 知识库问答（PRD 5.7 / AC-5.7-1~8）：三分流、来源标注与引用跳转、未收录三选项、
 * 待补清单、归档（借鉴 B）、AI 辅助创作（借鉴 D）。
 */
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import request from '../api/request'
import { safePrompt } from '../utils/ask'
import { downloadFile } from '../utils/download'
import HelpDot from '../components/HelpDot.vue'
import AppIcon from '../components/AppIcon.vue'

const router = useRouter()
const question = ref('')
const scopeFolder = ref<number | null>(null)
const deepThink = ref(false) // 深度思考开关（默认取设置值，可在此即时切换）
const knowledgeExpand = ref(false) // 知识扩展开关（v4 条4）
const asking = ref(false)
const messages = ref<any[]>([])
const sessions = ref<any[]>([])
// v1.8.0 条1：会话 id 本地持久化+切页回来自动恢复（对齐懒人助手 restoreSession 模式——
// 实测切页不 abort 请求，回答落库后切回拉取即完整；此前 sessionId 组件卸载即丢）
const sessionId = ref(localStorage.getItem('vkb_qa_sid') || '')
const unanswered = ref<any[]>([])
const folderPaths = ref<any[]>([])
const note = ref<any>(null)
const actingKey = ref('') // 归档/生成按钮的 loading 标记（v3 bug4）
const profiles = ref<any[]>([]) // 模型配置套（v3 建议4：对话框内切换）
const activeProfile = ref('')

// v1.7.0 多模态二期：附图提问（dataURL ≤8 张）
const pendingImages = ref<string[]>([])
// 10H·B：拖拽图片到问答输入区（复用附图校验：≤3MB/≤8 张）
const dragOver = ref(false)
function onDropImages(e: DragEvent) {
  dragOver.value = false
  const files = Array.from(e.dataTransfer?.files || []).filter(f => f.type.startsWith('image/'))
  if (!files.length) return
  for (const f of files) onPickImages({ raw: f }, null)
}
function onPickImages(file: any, _files: any) {
  const raw = file?.raw
  if (!raw) return
  if (raw.size > 3 * 1024 * 1024) {
    ElMessage.warning('「' + raw.name + '」超过 3MB——请压缩后重试')
    return
  }
  const reader = new FileReader()
  reader.onload = () => {
    if (pendingImages.value.length >= 8) {
      ElMessage.warning('最多 8 张')
      return
    }
    pendingImages.value.push(String(reader.result || ''))
  }
  reader.readAsDataURL(raw)
}

async function ask() {
  if (!question.value.trim() && !pendingImages.value.length) return ElMessage.warning('请输入问题')
  if (asking.value) return  // I1：状态防抖（切页回来 asking 丢失时后端 409 也会拦）
  asking.value = true
  const q = question.value
  const imgs = [...pendingImages.value]
  pendingImages.value = []
  // 本地先渲染用户气泡
  messages.value.push({ id: Date.now(), role: 'user', question: q })
  question.value = ''
  // L6/I1：深度思考开启时 20 秒占位提示（回答慢不静默）
  let placeholder: any = null
  const slowTimer = deepThink.value
    ? setTimeout(() => {
        placeholder = { id: Date.now() + 9, role: 'assistant', placeholder: true,
                       answer: '正在深度思考中（通常 1-3 分钟，回答较慢属正常）…' }
        messages.value.push(placeholder)
      }, 20000)
    : null
  try {
    const res: any = await request.post('/qa/ask', {
      question: q, folder_id: scopeFolder.value, session_id: sessionId.value || undefined,
      deep_think: deepThink.value, knowledge_expand: knowledgeExpand.value,
      images: imgs.length ? imgs : undefined,
    })
    sessionId.value = res.data.session_id
    localStorage.setItem('vkb_qa_sid', sessionId.value)  // v1.8.0 条1：持久化供切页恢复
    if (placeholder) messages.value = messages.value.filter((m) => m !== placeholder)
    messages.value.push({
      id: Date.now() + 1, role: 'assistant', answer: res.data.answer,
      videos: res.data.videos, sources: res.data.sources, options: res.data.options,
      question: q,  // P1：三选项 handleOption 需要真实 question（否则恒空串）
      reasoning: res.data.reasoning || '',  // 全量审核 P1：深度思考折叠块此前恒死链（push 时未赋 reasoning）
      generated_by: res.data.generated_by || 'llm',  // BUG-13：生成方式角标（⚙0token/🤖LLM）
    })
    loadSessions(); loadUnanswered()
  } catch (e: any) {
    if (placeholder) messages.value = messages.value.filter((m) => m !== placeholder)
    // I1 防重入 409：消息区可见提示（拦截器已 toast，这里补对话流内的痕迹）
    const msg = e?.msg || e?.response?.data?.msg  // 复审修：拦截器 reject body——e?.response 恒 undefined
    if (msg && /还在回答中|还在执行/.test(msg)) {
      messages.value.push({ id: Date.now() + 8, role: 'assistant', answer: msg })
    }
    // 审查#13：发送失败回填——请求挂了图片/问题不丢，重发不用重新贴图
    if (imgs.length) pendingImages.value = [...imgs, ...pendingImages.value]
    if (!question.value.trim()) question.value = q
  } finally {
    if (slowTimer) clearTimeout(slowTimer)
    asking.value = false
  }
}

function renderAnswer(m: any) {
  // 来源标注高亮（[知识库]/[网络搜索]/[AI补充]，[AI生成] 为旧版模板兼容）；引用编号 [n] 高亮
  // 回答含知识库片段（采集自第三方文案），先全量 HTML 转义再做高亮替换，防 XSS
  const esc = (m.answer || '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;')
    .replace(/\[知识库\]/g, '<span class="tag-kb">[知识库]</span>')
    .replace(/\[AI补充\]/g, '<span class="tag-ai">[AI补充]</span>')
    .replace(/\[AI生成\]/g, '<span class="tag-ai">[AI生成]</span>')
    .replace(/\[网络搜索\]/g, '<span class="tag-web">[网络搜索]</span>')
    .replace(/\[(\d+)\]/g, '<span class="ref-num" title="点击查看引用出处">[$1]</span>')
    .replace(/\u26A0\uFE0F/g, '<b style="color:var(--vkb-bad)">注意</b>')
    // P3（1b 修复）：markdown 列表内 **加粗** 渲染（转义后安全）
    .replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>')
  return esc.replace(/\n/g, '<br/>')
}
// N10（1.8.0）：引用角标 [n] 点击→跳对应来源原句时间点——此前沿用样式可点但零响应（事件委托）
function onAnswerClick(m: any, e: MouseEvent) {
  const el = (e.target as HTMLElement)?.closest?.('.ref-num') as HTMLElement | null
  if (!el) return
  const n = parseInt((el.textContent || '').replace(/\D/g, ''), 10)
  const s = m.sources?.[n - 1]
  if (!s) { ElMessage.info(`引用 [${n}] 没有对应来源链接`); return }
  jumpSource(s)
}
function fmtTs(ms: number) {
  const s = Math.floor(ms / 1000)
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`
}
function openVideo(v: any) {
  // 跳转到项目看板并打开详情（简化：新开项目页）
  if (v.project_id) router.push(`/projects/${v.project_id}`)
}
// 2.6 引用跳转时间点：B站/YouTube 链接带时间参数直达对应秒数（抖音平台本身不支持）
function sourceUrl(s: any): string {
  let url = s.video_url || ''
  const ts = s.ts_ms ? Math.floor(s.ts_ms / 1000) : 0
  if (ts > 0 && url) {
    if (/bilibili\.com/.test(url)) {
      url += (url.includes('?') ? '&' : '?') + `t=${ts}`
    } else if (/youtube\.com|youtu\.be/.test(url)) {
      url += (url.includes('?') ? '&' : '?') + `t=${ts}s`
    }
  }
  return url
}
function jumpSource(s: any) {
  if (!s.video_url) return
  window.open(sourceUrl(s), '_blank', 'noopener')
}
// 报告建议11：引用跳转防打扰——补「复制链接」出口（平台页可能自动出声，复制更可控）
async function copySourceLink(s: any) {
  const url = sourceUrl(s)
  if (!url) return
  try {
    await navigator.clipboard.writeText(url)
    ElMessage.success('视频链接已复制（B站/YouTube 已带时间参数）')
  } catch {
    ElMessage.warning('复制失败——浏览器剪贴板不可用，请手动复制')
  }
}

// P1：按消息内容定位对应 assistant 记录（内容匹配优先，回退顺序序号）
async function _locateAnswer(m: any): Promise<any> {
  const list: any = await request.get(`/qa/sessions/${sessionId.value}`).catch(() => null)
  const recs = (list?.data || []).filter((x: any) => x.role === 'assistant')
  const hit = recs.find((x: any) => (x.answer || '').slice(0, 60) === (m.answer || '').slice(0, 60))
  return hit || recs[recs.length - 1]
}

async function handleOption(m: any, o: any) {
  try {
    const res: any = await request.post('/qa/unanswered-action', {
      session_id: sessionId.value, question: m.question || question.value, option: o.key,
    })
    if (res.data.goto === 'search') {
      router.push({ path: '/search', query: { q: res.data.prefill_query } })
      return
    }
    messages.value.push({ id: Date.now(), role: 'assistant', answer: res.data.answer, sources: res.data.sources })
    m.options = []
    loadUnanswered() // v4：操作后右侧清单实时刷新
  } catch (e: any) {
    // 三轮扫漏 P2：1001（模型未配置）经 fail() 走 reject——引导文本也要进对话流+收敛 UI
    if (e?.code === 1001 && e?.msg) {
      messages.value.push({ id: Date.now(), role: 'assistant', answer: e.msg })
      m.options = []
      loadUnanswered()
    }
    /* 其他错误拦截器已 toast */
  } finally { actingKey.value = '' }
}

async function archive(m: any) {
  actingKey.value = m.id + '-archive' // v3 bug4：loading 提示
  try {
    // P1 修复：按本条消息定位记录（.pop() 会错位到最新一条回答）
    const rec = await _locateAnswer(m)
    if (!rec) return ElMessage.warning('无法定位回答记录')
    await request.post(`/qa/answer/${rec.id}/archive`, {})
    ElMessage.success('已归档到对应分类知识页（分类页可查看）')
  } catch { /* 已提示 */ } finally { actingKey.value = '' }
}

async function createNote(m: any, type: string) {
  actingKey.value = m.id + (type === '笔记' ? '-note' : '-outline') // v3 bug4：loading 提示
  try {
    const rec = await _locateAnswer(m)  // P1：按本条消息定位（不取最后一条）
    if (!rec) return
    const res: any = await request.post(`/qa/answer/${rec.id}/create-note`, { type })
    note.value = res.data
    ElMessage.success('已生成，可在右侧查看/导出')
  } catch { /* 已提示 */ } finally { actingKey.value = '' }
}

// v3 建议4：删除会话数据
async function removeSession(sid: string) {
  // 复审修：删除类操作补二次确认（不可恢复——与 deleteAsrProfile 口径一致）
  try {
    await ElMessageBox.confirm('删除该会话？历史问答不可恢复。', '删除确认',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' })
  } catch { return }
  const res: any = await request.delete(`/qa/sessions/${sid}`).catch(() => null)
  if (!res) return
  ElMessage.success('会话已删除')
  if (sid === sessionId.value) { sessionId.value = ''; messages.value = [] }
  loadSessions()
}

// v3 建议4：切换模型配置（延续当前会话上下文——后端带历史）
async function switchProfile(name: string) {
  const res: any = await request.post('/settings/profiles/switch', { name }).catch(() => null)
  if (res) ElMessage.success(`已切换到「${name}」，历史对话将延续`)
  else loadProfiles()
}
async function exportNote() {
  const res: any = await request.post(`/qa/answer/0/export-note`, { content: note.value.content }).catch(() => null)
  // P3 修（20261118）：对齐全仓「判字段再 open」口径（缺 download_url 曾假成功+open undefined）
  // BUG-12 修（20261129）：window.open 新标签不带登录态全线 401 → fetch+blob 统一下载
  if (res?.data?.download_url) { ElMessage.success(res.msg || '已导出——同时已留档到 exports 导出目录（设置→产物路径可查看），文件正在下载'); await downloadFile(res.data.download_url, '问答导出') }
  else if (res) ElMessage.warning(res.msg || '导出完成但未返回下载链接——可到 exports 目录查看')
}

async function openSession(sid: string) {
  sessionId.value = sid
  localStorage.setItem('vkb_qa_sid', sid)  // v1.8.0 条1
  const res: any = await request.get(`/qa/sessions/${sid}`).catch(() => null)
  // P2 修（20261118）：回放 videos/options（后端已随 hit_stats 持久化）——
    // 切页回来视频卡片与「未收录三选项」不再消失
  messages.value = (res?.data || []).map((r: any) => ({
    id: r.id, role: r.role, question: r.question, answer: r.answer, sources: r.sources,
    videos: r.videos, options: r.options,
    reasoning: r.reasoning || '',  // 三轮扫漏 P2：深度思考过程回放
    // BUG-13：生成方式角标回放（hit_stats 持久化到 QARecord.to_dict.generated_by；旧记录默认 llm）
    generated_by: (r as any).generated_by || 'llm',
  }))
}

// v1.8.0 条1：新建对话（清空当前会话态；历史仍保留在会话历史里可随时点回）
function newSession() {
  sessionId.value = ''
  localStorage.removeItem('vkb_qa_sid')
  messages.value = []
}
async function loadSessions() {
  const res: any = await request.get('/qa/sessions').catch(() => null)
  sessions.value = res?.data || []
}
async function loadUnanswered() {
  const res: any = await request.get('/qa/unanswered').catch(() => null)
  unanswered.value = res?.data || []
}
async function loadFolders() {
  const tree: any = await request.get('/folders/tree').catch(() => null)
  const flat: any[] = []
  const walk = (nodes: any[]) => (nodes || []).forEach((n) => { flat.push({ id: n.id, path: n.path }); walk(n.children) })
  walk(tree?.data || [])
  folderPaths.value = flat
}

// v3 bug6：开关变化同步到设置（两处状态一致）
async function syncThink() {
  const prev = !deepThink.value
  try {
    await request.put('/settings', { deep_think_qa: deepThink.value ? '1' : '0' })
    // 复审修：去 X-Quiet+失败回滚（旧版静默劈叉——开关翻转后端未变）
  } catch {
    deepThink.value = prev
    ElMessage.error('深度思考设置保存失败')
  }
}

// BUG-13（20261129）：0token 直出开关（写同款设置键——设置页默认值=此键）
const zeroToken = ref(false)
async function loadZeroToken() {
  const res: any = await request.get('/settings', { headers: { 'X-Quiet': '1' } }).catch(() => null)
  zeroToken.value = res?.data?.zero_token_qa === '1'
}
async function syncZeroToken() {
  const prev = !zeroToken.value
  try {
    await request.put('/settings', { zero_token_qa: zeroToken.value ? '1' : '0' })
    if (zeroToken.value && deepThink.value) {
      deepThink.value = false  // 与深度思考互斥（深度思考必走 LLM）
      await request.put('/settings', { deep_think_qa: '0' })
    }
  } catch {
    zeroToken.value = prev
    ElMessage.error('0token 开关保存失败')
  }
}

// v4 条4：知识扩展开关同步设置
async function syncExpand() {
  const prev = !knowledgeExpand.value
  try {
    await request.put('/settings', { knowledge_expand_qa: knowledgeExpand.value ? '1' : '0' })
    // 复审修：同 syncThink
  } catch {
    knowledgeExpand.value = prev
    ElMessage.error('知识扩展设置保存失败')
  }
}

// v4 条4：待补清单 CRUD（操作后实时刷新——修「右侧不实时更新」）
async function editUnanswered(u: any) {
  const value = await safePrompt('修改问题文本', '编辑待补条目', { inputValue: u.question })
  if (!value?.trim()) return
  const res: any = await request.patch(`/qa/unanswered/${u.id}`, { question: value }).catch(() => null)
  if (!res) return
  ElMessage.success('已更新')
  loadUnanswered()
}
async function resolveUnanswered(u: any) {
  const res: any = await request.post(`/qa/unanswered/${u.id}/resolve`).catch(() => null)
  if (!res) return
  ElMessage.success('已标记为解决')
  loadUnanswered()
}
async function removeUnanswered(u: any) {
  const res: any = await request.delete(`/qa/unanswered/${u.id}`).catch(() => null)
  if (!res) return
  ElMessage.success('已删除')
  loadUnanswered()
}

// v3 建议4：模型配置下拉
async function loadProfiles() {
  const res: any = await request.get('/settings/profiles').catch(() => null)
  profiles.value = res?.data || []
  const settings: any = await request.get('/settings').catch(() => null)
  activeProfile.value = settings?.data?.active_llm_profile || ''
  // v3 bug6：深度思考开关与设置页状态同步（此前写死 false 导致显示不一致）
  deepThink.value = settings?.data?.deep_think_qa === '1'
  // v4 条4：知识扩展开关同步
  knowledgeExpand.value = settings?.data?.knowledge_expand_qa === '1'
}

onMounted(async () => {
  loadSessions(); loadUnanswered(); loadFolders(); loadProfiles(); loadZeroToken()
  // v1.8.0 条1：切页回来自动恢复上次会话（对齐懒人助手 restoreSession 模式）
  if (sessionId.value) await openSession(sessionId.value)
})
</script>

<style scoped>
/* 挂账N17：三栏高度统一基准（header60+main padding 24/40=124，原 -110 超出可用区 14px 触发页面级滚动）
   align-items:stretch 让三栏等高；右栏由 .qa-right 自行拉满 */
.qa-layout { height: calc(100vh - 124px); align-items: stretch; }
/* 20261125 用户报障「全局滚动条推着三栏跑」：el-col 默认 height:auto——stretch 让列高
   =最高列内容高，撑破 qa-layout 固定高；el-card 的 height:100% 相对 auto 列失效回退
   auto。锁 el-col=layout 100% 后容器高度封顶：全局滚动消失，左（会话历史）/中（对话
   记录）/右（待补清单）三栏各自滚动条独立工作，互不牵连。 */
.qa-layout :deep(.el-col) { height: 100%; min-height: 0; overflow: hidden; }
/* 挂账N17：卡体 flex 链修复——el-card 根此前非 flex 容器，body 高度 auto，
   chat-scroll 的 flex:1 父级不受限→长对话撑破卡片而非内部滚（实锤 bug） */
.qa-layout :deep(.el-card) { display: flex; flex-direction: column; overflow: hidden; }
.qa-layout :deep(.el-card__body) { flex: 1; min-height: 0; overflow: hidden; }
.session-scroll { flex: 1; min-height: 0; overflow-y: auto; }
/* 右栏拉满：待补清单卡占满剩余高（笔记卡自然高在下方），条目多时 body 内滚 */
.qa-right { display: flex; flex-direction: column; }
.qa-right-main { flex: 1; min-height: 0; }
.session-item { display: flex; align-items: center; gap: 4px; padding: 8px 10px; border-radius: 6px;
  cursor: pointer; font-size: 13px; color: var(--vkb-text-2); }
.session-title { flex: 1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.session-del { visibility: hidden; color: var(--vkb-text-4); cursor: pointer; }
.session-item:hover .session-del,
.session-item:focus-within .session-del { visibility: visible; }  /* N20：键盘聚焦也可见 */
.session-del:hover { color: var(--vkb-bad); }
.question-text { font-size: 14px; line-height: 1.8; }
.session-item:hover, .session-item.active { background: var(--vkb-primary-soft); color: var(--vkb-primary); }
.chat-scroll { flex: 1; overflow-y: auto; padding-right: 4px; }
.msg { margin-bottom: 16px; }
.msg-role { font-size: 12px; color: var(--vkb-text-3); margin-bottom: 4px; }
.msg.user .msg-body { background: var(--vkb-primary-soft); }
.msg-body { background: var(--vkb-bg-page); border-radius: 8px; padding: 10px 12px; font-size: 14px; line-height: 1.8; }
.answer-text :deep(.tag-kb) { color: var(--vkb-ok); font-weight: 600; }
.answer-text :deep(.tag-ai) { color: var(--vkb-warn); font-weight: 600; }
.answer-text :deep(.tag-web) { color: var(--vkb-primary); font-weight: 600; }
.answer-text :deep(.ref-num) { color: var(--vkb-primary); cursor: pointer; font-weight: 600; }
.video-hits { margin-top: 8px; display: flex; flex-direction: column; gap: 8px; }
.hit-card { display: flex; gap: 10px; background: var(--vkb-surface); border: 1px solid var(--vkb-line-2); border-radius: 8px;
  padding: 8px; cursor: pointer; }
.hit-card:hover { border-color: var(--vkb-primary); }
.hit-cover { width: 84px; height: 48px; object-fit: cover; border-radius: 4px; }
.hit-title { font-size: 13px; font-weight: 500; margin-bottom: 4px; }
.hit-folder { font-size: 12px; color: var(--vkb-text-3); margin-left: 6px; }
.hit-brief { display: flex; align-items: flex-start; gap: 4px; margin: 4px 0; }
.hit-brief .brief-text { font-size: 12px; color: var(--vkb-text-2); line-height: 1.4; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.sources { margin-top: 8px; border-top: 1px dashed var(--vkb-line); padding-top: 6px; }
.source-line { font-size: 12px; color: var(--vkb-text-2); padding: 2px 0; display: flex; align-items: center; gap: 6px; }
.source-main { cursor: pointer; }
.source-main:hover { color: var(--vkb-primary); }
.copy-link-btn { flex-shrink: 0; padding: 2px 6px; }
.ts { color: var(--vkb-ok); margin-left: 4px; }
.options { margin-top: 10px; display: flex; flex-wrap: wrap; gap: 6px; }
.msg-actions { margin-top: 8px; }
/* 输入区两行布局：控件行可换行不挤压，输入行占满宽度 */
.chat-input { display: flex; flex-direction: column; gap: 8px; margin-top: 10px; }
.chat-input-controls { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.chat-toggles-row { display: flex; gap: 20px; align-items: center; padding: 2px 4px; }  /* 用户意见：开关独立一行 */
.chat-input-row { display: flex; gap: 10px; align-items: center; }
/* 10H·B 拖拽态：虚线变品牌色 + 浅底（dragover 由 drop 类切换） */
.chat-input-row.drop { border: 2px dashed transparent; border-radius: 8px; transition: border-color .18s, background .18s; padding: 2px; }
.chat-input-row.drop.over { border-color: var(--vkb-primary); background: var(--vkb-primary-soft); }
.chat-input-row .el-input { flex: 1; min-width: 240px; }  /* 防 flex 挤压；开关拆行后空间充裕 */
/* v1.7.0 多模态：附图缩略预览 */
.img-preview-row { display: flex; gap: 6px; flex-wrap: wrap; width: 100%; margin-top: 6px; }
.img-thumb { position: relative; width: 64px; height: 64px; border-radius: 6px; overflow: hidden;
  border: 1px solid var(--vkb-line); }
.img-thumb img { width: 100%; height: 100%; object-fit: cover; }
.img-remove { position: absolute; top: 0; right: 0; width: 18px; height: 18px; line-height: 16px;
  text-align: center; background: var(--vkb-scrim); color: var(--vkb-surface); cursor: pointer; font-size: 13px;
  border-radius: 0 0 0 6px; }
.think-switch { display: flex; align-items: center; gap: 6px; white-space: nowrap; }
.think-label { font-size: 13px; color: var(--vkb-text-2); }
/* BUG-13：生成方式角标（msg-role 行内小标签） */
.gen-tag { margin-left: 6px; flex-shrink: 0; }
.slow-hint { color: var(--vkb-warn); font-size: 12px; margin-left: 4px; }
.reasoning-box { margin-bottom: 8px; }
.reasoning-text { white-space: pre-wrap; font-size: 12px; color: var(--vkb-text-3); line-height: 1.7; margin: 0; }
.gap-item { font-size: 13px; color: var(--vkb-warn); padding: 6px 4px; border-bottom: 1px dashed var(--vkb-bg-block); }
.gap-q { cursor: pointer; }
.gap-q:hover { color: var(--vkb-primary); }
.gap-actions { display: flex; gap: 2px; margin-top: 2px; }
.note-content { white-space: pre-wrap; font-size: 12px; max-height: 300px; overflow-y: auto; }
</style>
