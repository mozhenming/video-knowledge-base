<template>
  <div>
    <!-- 搜索输入 + 意图澄清面板 -->
    <el-card>
      <div class="search-bar">
        <el-input v-model="query" size="large" :disabled="searching || !!clarify"
          placeholder="用自然语言描述你想找的视频，如：AI 用代码做视频并自动剪辑的教程"
          @keydown.enter.exact.prevent="(e: any) => { if (!e.isComposing) start() }" />
        <!-- 深度思考开关（用户建议5）：搜索打分/意图理解更深入 -->
        <el-tooltip content="开启后意图理解与打分更深入（更慢更耗 token；粗筛阶段不受影响）">
          <div class="think-switch">
            <span class="think-label">深度思考</span>
            <el-switch v-model="deepThink" />
          </div>
        </el-tooltip>
        <!-- 搜索设置（v11 任务二 2.5：视频/联网条数、平台范围、搜索源） -->
        <el-popover placement="bottom-end" :width="380" trigger="click">
          <template #reference>
            <el-button size="large" :type="settingsDirty ? 'primary' : 'default'" title="搜索设置"><AppIcon name="Settings" :size="16" /></el-button>
          </template>
          <div class="opts-pop">
            <div class="opt-row">
              <span class="opt-label">视频条数（1-15）</span>
              <el-input-number v-model="opts.video_limit" :min="1" :max="15" size="small" />
            </div>
            <div class="opt-row">
              <span class="opt-label">联网条数（0=关闭，≤10）</span>
              <el-input-number v-model="opts.web_limit" :min="0" :max="10" size="small" />
            </div>
            <div class="opt-row" style="flex-wrap:wrap">
              <span class="opt-label">平台范围</span>
              <el-checkbox-group v-model="opts.platforms" size="small">
                <el-checkbox-button value="douyin">抖音</el-checkbox-button>
                <el-checkbox-button value="bilibili">B站</el-checkbox-button>
                <el-checkbox-button value="youtube">YouTube</el-checkbox-button>
              </el-checkbox-group>
              <span class="opt-label" style="min-width:0;color:var(--vkb-text-3);font-size:12px">全不勾=仅本地（零外网）</span>
            </div>
            <!-- v1.6.3 K1：本地两源独立勾选（本地知识库=语义检索 / 本地身份证=关键词直查） -->
            <!-- N12：checkbox 包进缩进容器——换行时在标签右侧内部换行，不再跑到左侧标签位置 -->
            <div class="opt-row" style="flex-wrap:wrap">
              <span class="opt-label">本地源</span>
              <div style="display:flex;flex-wrap:wrap;gap:4px 14px;flex:1;min-width:0">
                <el-checkbox v-model="opts.local_enabled" size="small">本地知识库（语义）</el-checkbox>
                <el-checkbox v-model="opts.card_enabled" size="small">本地身份证（关键词）</el-checkbox>
              </div>
            </div>
            <div class="opt-row">
              <span class="opt-label">GitHub 项目搜索</span>
              <el-switch v-model="opts.github_enabled" />
              <span class="opt-label" style="min-width:0;color:var(--vkb-text-3);font-size:12px">开=≤8条高分项目</span>
            </div>
            <div class="opt-row">
              <span class="opt-label">搜索源</span>
              <el-radio-group v-model="opts.source_mode" size="small">
                <el-radio-button value="auto">自动</el-radio-button>
                <el-radio-button value="manual">手动</el-radio-button>
              </el-radio-group>
            </div>
            <div v-if="opts.source_mode === 'manual'" class="opt-row" style="flex-wrap:wrap">
              <span class="opt-label">手动源</span>
              <el-checkbox-group v-model="opts.manual_sources" size="small">
                <el-checkbox value="tavily">Tavily</el-checkbox>
                <el-checkbox value="anysearch">AnySearch</el-checkbox>
                <el-checkbox value="exa">Exa（免费额度）</el-checkbox>
                <el-checkbox value="bing">Bing</el-checkbox>
                <el-checkbox value="sogou">搜狗</el-checkbox>
              </el-checkbox-group>
            </div>
            <div class="opt-row" style="justify-content:space-between">
              <el-checkbox v-model="remember" size="small">记住为默认</el-checkbox>
              <el-button size="small" type="primary" @click="applyOpts">应用</el-button>
            </div>
            <!-- v1.7.0 借鉴：通道体检锚点（外网源不可用时间接跳设置体检） -->
            <div class="opt-row" style="justify-content:flex-end">
              <el-button size="small" text type="primary" @click="$router.push({ path: '/settings', query: { anchor: 'external' } })">
                搜索源不可用？去「通道体检」检查外网连通性
              </el-button>
            </div>
          </div>
        </el-popover>
        <el-button size="large" type="primary" :loading="searching" @click="start">智能搜索</el-button>
        <HelpDot text="用大白话描述你想找的视频，AI 会自动拆成多个方向、跨平台搜索并按相关度打分排序。" />
      </div>

      <!-- 澄清问题（AC-6-1：≤3 个高价值问题；不答可直接搜） -->
      <div v-if="clarify" class="clarify-box">
        <b>为了更准确地搜索，请补充（可跳过）：</b>
        <HelpDot text="你的需求描述太宽时，AI 会先问几个关键问题来聚焦。不想答就点「不回答，直接多方向搜索」。" />
        <div v-for="(q, i) in clarify.questions" :key="i" class="clarify-q">
          <span>{{ q }}</span>
          <el-input v-model="answers[i]" size="small" style="width:280px;margin-left:8px" />
        </div>
        <div style="margin-top:10px">
          <el-button type="primary" size="small" @click="answerClarify()">按补充信息搜索</el-button>
          <el-button size="small" @click="skipClarify">不回答，直接多方向搜索</el-button>
        </div>
      </div>
      <!-- N7：跳过澄清后立即收起面板+占位提示（此前面板僵留到结果回来才消失） -->
      <div v-if="searching && clarifySkipped" class="clarify-box" style="color:var(--vkb-text-3)">
        正在多方向搜索（约 1-2 分钟）……请勿重复点击；完成后结果自动展示。
      </div>
    </el-card>

    <!-- AI 综合答案（v11 任务二 2.4：融合本地视频+联网资料，带来源角标） -->
    <el-card v-if="answer" class="answer-card">
      <template #header>
        <div style="display:flex;justify-content:space-between;align-items:center">
          <b><AppIcon name="Bot" :size="16" /> AI 综合答案</b>
          <HelpDot text="把搜到的视频和网页资料融合成一段总结。角标标明每句话的来源：[V] 视频、[W] 网页、[G] 开源项目。" />
          <span class="cite-legend">角标：[V]视频 · [W]网页 · [G]开源项目</span>
        </div>
      </template>
      <div class="answer-body" v-html="renderAnswer(answer)"></div>
    </el-card>

    <!-- 提示区（YouTube 无代理/源降级等） -->
    <el-alert v-for="(n, i) in notices" :key="i" :title="n" type="warning" :closable="true"
      style="margin-top:10px" show-icon />

    <!-- 结果：按方向/平台分组（AC-6-2 + v11 平台范围） -->
    <div v-for="g in groups" :key="g.direction" class="direction-group">
      <el-card style="margin-top:14px">
        <template #header>
          <div style="display:flex;justify-content:space-between;align-items:center">
            <b>方向：{{ g.direction }} <el-tag size="small" style="margin-left:6px">实际关键词：{{ g.keywords }}</el-tag><HelpDot text="AI 把你的需求拆成多个搜索方向分别去搜，实际用的关键词显示在旁边，方便你看它怎么理解你的需求。" /></b>
            <span style="color:var(--vkb-text-3);font-size:12px">{{ g.items.length }} 条候选</span>
          </div>
        </template>
        <el-table :data="g.items" size="small" class="search-results">
          <el-table-column label="平台" width="70">
            <template #default="{ row }">
              <el-tag size="small" :type="({ douyin: 'danger', bilibili: 'primary', youtube: 'danger' } as any)[row.platform] || 'info'"
                effect="plain">{{ platName(row.platform) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="" width="110">
            <template #default="{ row }">
              <el-tag v-if="row.in_library" size="small" type="success" effect="dark">已入库</el-tag>
              <!-- 条目7③：演示条目角标（贴现有角标风格） -->
              <el-tag v-if="row.is_demo" size="small" type="warning" effect="dark" style="margin-left:4px">演示</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="标题 / 精简内容" min-width="280">
            <template #default="{ row }">
              <a :href="row.video_url" target="_blank" rel="noopener" class="title-link">{{ row.title }}</a>
              <div class="brief">{{ row.brief }}</div>
              <div v-if="row.missing_info?.length" class="missing">注意：{{ (row.missing_info || []).join('；') }}</div>
            </template>
          </el-table-column>
          <el-table-column label="统计" width="130">
            <template #default="{ row }">
              <div class="stats"><AppIcon name="ThumbsUp" :size="14" /> {{ row.digg_count ?? '—' }}</div>
              <div class="stats"><AppIcon name="Star" :size="14" /> {{ row.collect_count ?? '—' }} · <AppIcon name="MessageSquare" :size="14" /> {{ row.comment_count ?? '—' }}</div>
            </template>
          </el-table-column>
          <el-table-column label="四维分 / 综合" width="150">
            <template #default="{ row }">
              <div class="score-total">{{ row.total }}</div>
              <el-tooltip :content="`意图${row.scores.intent} 质量${row.scores.quality} 时效${row.scores.fresh} 完整${row.scores.completeness}${row.degraded ? '（精打降级）' : ''}`">
                <el-progress :percentage="Math.round(row.total)" :stroke-width="8" :show-text="false" />
              </el-tooltip>
            </template>
          </el-table-column>
          <el-table-column label="理由" min-width="160" prop="reason" show-overflow-tooltip />
          <el-table-column label="操作" width="150" fixed="right">
            <template #default="{ row }">
              <div class="row-ops">
                <el-button v-if="!row.in_library" size="small" type="primary" text
                  :loading="importingKey === row.video_url" @click="openImport(row)">入库</el-button>
                <el-button v-else size="small" type="success" text
                  @click="$router.push(`/projects`)">查看→</el-button>
                <a :href="row.video_url" target="_blank" rel="noopener" class="open-link">打开 ↗</a>
              </div>
            </template>
          </el-table-column>
          <template #empty>
            <EmptyArt compact>
              <span style="color:var(--vkb-text-3);font-size:13px">该方向暂无候选——换个方向或放宽筛选再试</span>
            </EmptyArt>
          </template>
        </el-table>
      </el-card>
    </div>

    <!-- 联网补充：网页卡片（v11 任务二 2.4 底部） -->
    <el-card v-if="web.pages.length" class="web-card">
      <template #header>
        <div style="display:flex;justify-content:space-between;align-items:center">
          <b><AppIcon name="Globe" :size="16" /> 联网补充 · 网页</b>
          <span class="engine-note">来源：{{ enginesText }}</span>
        </div>
      </template>
      <div v-for="(p, i) in web.pages" :key="i" class="web-item">
        <a :href="p.url" target="_blank" rel="noopener" class="web-title">[W{{ i + 1 }}] {{ p.title }}</a>
        <div class="web-summary">{{ p.summary }}</div>
      </div>
    </el-card>

    <!-- 联网补充：GitHub 开源项目（独立分区） -->
    <el-card v-if="web.repos.length" class="web-card">
      <template #header>
        <b><AppIcon name="Bot" :size="16" /> 开源项目（GitHub）</b>
      </template>
      <div v-for="(r, i) in web.repos" :key="i" class="repo-item">
        <div class="repo-head">
          <a :href="r.url" target="_blank" rel="noopener" class="web-title">[G{{ i + 1 }}] {{ r.title }}</a>
          <span class="repo-meta"><AppIcon name="Star" :size="14" /> {{ r.stars ?? '—' }} · {{ r.language || '—' }}</span>
        </div>
        <div class="web-summary">{{ r.summary }}</div>
        <div v-if="r.readme_digest" class="repo-readme">README：{{ r.readme_digest.slice(0, 160) }}…</div>
      </div>
    </el-card>

    <!-- 结果工具条 -->
    <div v-if="groups.length" class="result-bar">
      <el-checkbox v-model="onlyNew" @change="applyFilter">只看未收藏</el-checkbox>
      <el-divider direction="vertical" />
      <span style="color:var(--vkb-text-3);font-size:13px">方向不对？继续追问：</span>
      <el-input v-model="refineText" placeholder="补充方向，如：要免费开源的" style="width:240px" size="small" />
      <el-button size="small" @click="refine">重搜</el-button>
      <el-divider direction="vertical" />
      <el-button size="small" type="primary" plain :loading="exporting" @click="exportResult('xlsx')">导出 Excel</el-button>
      <el-button size="small" plain :loading="exporting" @click="exportResult('docx')">导出 Word</el-button>
    </div>

    <!-- 搜索记录 -->
    <el-card style="margin-top:16px">
      <template #header><b>搜索记录</b><HelpDot text="保存每次搜索的原始需求，方便回头翻之前找过什么。" /></template>
      <el-table :data="records" size="small" max-height="220">
        <el-table-column prop="raw_query" label="原始需求" min-width="220" show-overflow-tooltip />
        <el-table-column prop="direction" label="方向" width="120" show-overflow-tooltip />
        <el-table-column label="时间" width="160">
          <template #default="{ row }">{{ (row.created_at || '').replace('T', ' ').slice(0, 16) }}</template>
        </el-table-column>
        <template #empty>
          <EmptyArt compact>
            <span style="color:var(--vkb-text-3);font-size:13px">还没有搜索记录——上方的搜索历史会保存在这里</span>
          </EmptyArt>
        </template>
      </el-table>
    </el-card>

    <!-- 报告#1：一键入库弹窗（选分类+处理级别，全平台回流知识库，PRD AC-6-5） -->
    <el-dialog v-model="importDlg" title="一键入库" width="440px">
      <div style="font-size:13px;color:var(--vkb-text-2);margin-bottom:10px;word-break:break-all">
        {{ importRow?.title || importRow?.video_url }}
      </div>
      <el-form label-width="80px">
        <el-form-item label="分类">
          <el-select v-model="importFolder" placeholder="不选则进入「未分类」" clearable style="width:100%">
            <el-option v-for="f in folderOptions" :key="f.id" :label="f.label" :value="f.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="处理级别">
          <el-radio-group v-model="importLevel">
            <el-radio-button value="basic">仅身份证（0 token）</el-radio-button>
            <el-radio-button value="enriched">+AI 自动填写</el-radio-button>
            <el-radio-button value="full">+入知识库</el-radio-button>
          </el-radio-group>
          <HelpDot text="仅身份证=只建档不耗 token；+AI 自动填写=模型补关键词/摘要；+入知识库=建档后向量化，可在知识库问答中提问。" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="importDlg = false">取消</el-button>
        <el-button type="primary" :loading="importLoading" @click="confirmImport">确认入库</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
/**
 * 智能搜索（功能2 / AC-6-1~7 + v11 联网增强）：意图澄清 → 多平台分组 → AI 综合答案 →
 * 联网补充（网页/GitHub）→ 四维分展示 → 已入库标注/只看未收藏 → 追问收敛 → 导出 → 一键入库。
 */
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import request from '../api/request'
import { downloadFile } from '../utils/download'
import HelpDot from '../components/HelpDot.vue'
import EmptyArt from '../components/visual/EmptyArt.vue'
import AppIcon from '../components/AppIcon.vue'

const route = useRoute()
const query = ref((route.query.q as string) || '')
const searching = ref(false)
const clarify = ref<any>(null)
const clarifySkipped = ref(false) // N7：跳过澄清占位开关
const answers = ref<string[]>([])
const sessionId = ref('')
const groups = ref<any[]>([])
const allGroups = ref<any[]>([])
const onlyNew = ref(false)
const refineText = ref('')
const exporting = ref(false)
const records = ref<any[]>([])
const deepThink = ref(false) // 深度思考开关
// v11：联网增强结果
const answer = ref('')
const notices = ref<string[]>([])
const web = ref<any>({ pages: [], repos: [] })
const engines = ref<string[]>([])

// v11：搜索设置（右上角设置按钮；记住为默认 → PUT /settings 持久化）
// v1.6.3：本地两源开关（本地知识库=语义 / 本地身份证=关键词）随请求透传
const opts = ref<any>({ video_limit: 15, web_limit: 10, platforms: ['douyin', 'bilibili', 'youtube'], source_mode: 'auto', manual_sources: [] as string[], github_enabled: true, local_enabled: true, card_enabled: true })
const remember = ref(false)
const settingsDirty = ref(false)

function optsPayload() {
  return {
    video_limit: opts.value.video_limit,
    web_limit: opts.value.web_limit,
    platforms: (opts.value.platforms || []).join(','),
    source_mode: opts.value.source_mode,
    manual_sources: opts.value.source_mode === 'manual' ? (opts.value.manual_sources || []).join(',') : undefined,
    github_enabled: opts.value.github_enabled,
    local_enabled: !!opts.value.local_enabled,
    card_enabled: !!opts.value.card_enabled,
  }
}
function applyOpts() {
  settingsDirty.value = true
  if (remember.value) {
    // 持久化为默认（manual_sources 单独键）
    request.put('/settings', {
      search_video_limit: String(opts.value.video_limit),
      search_web_limit: String(opts.value.web_limit),
      search_platforms: (opts.value.platforms || []).join(','),
      search_source_mode: opts.value.source_mode,
      search_manual_sources: (opts.value.manual_sources || []).join(','),
      search_github_enabled: opts.value.github_enabled ? '1' : '0',
      search_local_enabled: opts.value.local_enabled ? '1' : '0',
      search_card_enabled: opts.value.card_enabled ? '1' : '0',
    }).then(() => ElMessage.success('已保存为默认设置'))
      .catch(() => { /* 已提示 */ })
  }
}
async function loadOpts() {
  const res: any = await request.get('/settings').catch(() => null)
  const s = res?.data || {}
  opts.value.video_limit = Number(s.search_video_limit || 15)
  opts.value.web_limit = Number(s.search_web_limit ?? 10)
  opts.value.platforms = (s.search_platforms || 'douyin,bilibili,youtube').split(',').filter(Boolean)
  opts.value.source_mode = s.search_source_mode || 'auto'
  opts.value.manual_sources = (s.search_manual_sources || '').split(',').filter(Boolean)
  opts.value.github_enabled = s.search_github_enabled !== '0'
  opts.value.local_enabled = s.search_local_enabled !== '0'
  opts.value.card_enabled = s.search_card_enabled !== '0'
}

function platName(p: string) { return ({ douyin: '抖音', bilibili: 'B站', youtube: 'YouTube' } as any)[p] || p }
const enginesText = ref('')
function setEngines(es: string[]) {
  engines.value = es || []
  const names: any = { tavily: 'Tavily', anysearch: 'AnySearch', bing: 'Bing', sogou: '搜狗', github: 'GitHub' }
  enginesText.value = (es || []).map((e) => names[e] || e).join('、') || '免费源'
}

// 角标高亮渲染（[V1]/[W1]/[G1] → 彩色小标签；Markdown 粗体/列表轻量转换）
function renderAnswer(text: string) {
  // 加固（20261118）：补引号转义（内容当前只进元素内文不逃逸；补齐作纵深，
  // 与 QAView/StudyView 五字符全量转义口径一致，防未来模板改动引入属性上下文）
  const esc = text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;')
  return esc
    .replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')
    .replace(/^\d+\.\s/gm, '')
    .replace(/\[([VWG])(\d+)\]/g, '<span class="cite cite-$1">$1$2</span>')
    .replace(/\n/g, '<br>')
}

function setResult(data: any) {
  groups.value = data.groups || []
  allGroups.value = data.groups || []
  answer.value = data.answer || ''
  notices.value = data.notices || []
  web.value = data.web || { pages: [], repos: [] }
  setEngines(data.engines || [])
  applyFilter()
  saveSnapshot()
}

// ---- 挂账N12：搜索结果持久化（sessionStorage 快照，TTL 30 分钟）----
// 此前结果态全在内存 ref 且路由 :key=fullPath 每次切页整组件重挂→结果必丢。
// 对齐 QAView 模式但无需后端改造：快照含澄清中间态（恢复后可续走 answerClarify）。
const SNAPSHOT_KEY = 'vkb_search_state'
const SNAPSHOT_TTL = 30 * 60 * 1000
function saveSnapshot() {
  try {
    sessionStorage.setItem(SNAPSHOT_KEY, JSON.stringify({
      v: 1, ts: Date.now(),
      query: query.value, sessionId: sessionId.value, deepThink: deepThink.value,
      clarify: clarify.value, answers: answers.value, clarifySkipped: clarifySkipped.value,
      groups: groups.value, allGroups: allGroups.value, onlyNew: onlyNew.value,
      answer: answer.value, notices: notices.value,
      web: web.value, engines: engines.value,
    }))
  } catch { /* 配额溢出静默放弃（长文本结果体非关键数据） */ }
}
function loadSnapshot(): boolean {
  try {
    const raw = sessionStorage.getItem(SNAPSHOT_KEY)
    if (!raw) return false
    const s = JSON.parse(raw)
    if (!s || s.v !== 1 || Date.now() - s.ts > SNAPSHOT_TTL) return false
    query.value = s.query || ''
    sessionId.value = s.sessionId || ''
    deepThink.value = !!s.deepThink
    clarify.value = s.clarify || null
    answers.value = s.answers || []
    clarifySkipped.value = !!s.clarifySkipped
    groups.value = s.groups || []
    allGroups.value = s.allGroups || []
    onlyNew.value = !!s.onlyNew
    answer.value = s.answer || ''
    notices.value = s.notices || []
    web.value = s.web || { pages: [], repos: [] }
    setEngines(s.engines || [])
    applyFilter()
    return true
  } catch { return false }
}

async function start() {
  if (!query.value.trim()) return ElMessage.warning('请输入搜索需求')
  if (searching.value) return  // 审核 P2：防重入——Enter 可绕过按钮 loading 直调
  searching.value = true
  try {
    // 报告#33：搜索长链路（LLM 澄清+三平台+综合）实测可达 150s+，默认 120s 超时会
    // 静默丢结果（后端 200 但前端已断开）——与一键流程同款 300s
    const res: any = await request.post('/search/start', { query: query.value, deep_think: deepThink.value, ...optsPayload() }, { timeout: 300000 })
    sessionId.value = res.data.session_id
    if (res.data.stage === 'clarify') {
      clarify.value = res.data.clarify
      answers.value = new Array((res.data.clarify?.questions || []).length).fill('')  // P3 修：clarify 缺失防崩
      groups.value = []
      answer.value = ''
      web.value = { pages: [], repos: [] }
      notices.value = []
      saveSnapshot()  // 挂账N12：澄清中间态也入快照（恢复后可续走 answerClarify）
    } else {
      clarify.value = null
      setResult(res.data)
      loadRecords()
    }
  } catch { /* 已提示（未配置登录态 1002 等） */ } finally { searching.value = false }
}

async function answerClarify(skip = false) {
  if (searching.value) return  // 审核 P2：防重入
  // N7：跳过澄清→立即收起面板+占位提示（此前面板僵留到结果回来才消失）
  if (skip) { clarify.value = null; clarifySkipped.value = true }
  searching.value = true
  try {
    const res: any = await request.post('/search/answer-clarify', {
      session_id: sessionId.value, query: query.value, answers: answers.value, deep_think: deepThink.value, ...optsPayload(),
    }, { timeout: 300000 })
    clarify.value = null
    setResult(res.data)
    loadRecords()
  } catch { /* 已提示 */ } finally { searching.value = false; clarifySkipped.value = false }
}
async function skipClarify() {
  // 不答追问 → 后端自动生成多方向（answer-clarify 空答案即可）
  answerClarify(true)
}
async function refine() {
  if (!refineText.value.trim()) return ElMessage.warning('请输入补充方向')
  if (searching.value) return  // 审核 P2：防重入
  searching.value = true
  try {
    const res: any = await request.post('/search/refine', {
      session_id: sessionId.value, query: query.value, direction: refineText.value, deep_think: deepThink.value, ...optsPayload(),
    }, { timeout: 300000 })
    setResult(res.data)
  } catch { /* 已提示 */ } finally { searching.value = false }
}

function applyFilter() {
  if (!onlyNew.value) { groups.value = allGroups.value; return }
  groups.value = allGroups.value
    .map((g) => ({ ...g, items: g.items.filter((i: any) => !i.in_library) }))
    .filter((g) => g.items.length)
}

// 报告#1：一键入库（全平台）——/imports/single 自动识别平台并落身份证（原 /search/import 仅支持抖音）
const importingKey = ref('')
const importDlg = ref(false)
const importRow = ref<any>(null)
const importLevel = ref('enriched')
const importFolder = ref<number | null>(null)
const folderOptions = ref<any[]>([])
const importLoading = ref(false)

async function openImport(row: any) {
  importRow.value = row
  importLevel.value = 'enriched'
  importFolder.value = null
  importDlg.value = true
  if (!folderOptions.value.length) {
    const res: any = await request.get('/folders/tree').catch(() => null)
    const flat: any[] = []
    const walk = (nodes: any[], prefix: string) => {
      for (const n of nodes || []) {
        const label = prefix ? `${prefix} / ${n.name}` : n.name
        flat.push({ id: n.id, label })
        walk(n.children || [], label)
      }
    }
    walk(res?.data || [], '')
    folderOptions.value = flat
  }
}

async function confirmImport() {
  if (!importRow.value) return
  importingKey.value = importRow.value.video_url
  importLoading.value = true
  try {
    const res: any = await request.post('/imports/single', {
      url: importRow.value.video_url,
      ai_level: importLevel.value,
      folder_id: importFolder.value || undefined,
    }, { timeout: 180000 })
    // 后端 msg 已区分「已入库」/「已在库，已更新」（报告#32 验证无需前端再造）
    ElMessage.success(res?.msg || '已入库')
    importRow.value.in_library = true
    importDlg.value = false
  } catch { /* 已提示 */ } finally {
    importingKey.value = ''
    importLoading.value = false
  }
}

async function exportResult(format: string) {
  exporting.value = true
  try {
    const res: any = await request.post(`/search/sessions/${sessionId.value}/export`, { format })
    // 复审修：先判 download_url 再 success+open（旧版缺字段时 success 后 TypeError 被吞=假成功）
    if (!res?.data?.download_url) {
      ElMessage.warning(res?.msg || '导出未返回下载地址')
      return
    }
    ElMessage.success(res.msg || '导出成功——同时已留档到 exports 导出目录（设置→产物路径可查看），文件正在下载')
    await downloadFile(res.data.download_url, '搜索结果导出')
  } catch { /* 已提示 */ } finally { exporting.value = false }
}

async function loadRecords() {
  const res: any = await request.get('/search/records').catch(() => null)
  records.value = res?.data || []
}
onMounted(() => {
  loadRecords(); loadOpts()
  // 挂账N12：切页回来恢复上次结果（URL 带新搜索意图 q 时不覆盖）
  if (!route.query.q) loadSnapshot()
})
</script>

<style scoped>
.search-bar { display: flex; gap: 10px; align-items: center; }
.think-switch { display: flex; align-items: center; gap: 6px; white-space: nowrap; }
.think-label { font-size: 12px; color: var(--vkb-text-3); }
.clarify-box { margin-top: 14px; background: var(--vkb-warn-soft); border-radius: 8px; padding: 12px 16px; }
.clarify-q { display: flex; align-items: center; margin-top: 8px; font-size: 14px; }
.title-link { color: var(--vkb-text-1); font-weight: 500; text-decoration: none; }
.title-link:hover { color: var(--vkb-primary); }
.open-link { font-size: 12px; color: var(--vkb-primary); text-decoration: none; white-space: nowrap; }
/* 报告建议4：操作列按钮防折行 */
.row-ops { display: flex; align-items: center; white-space: nowrap; }
.brief { color: var(--vkb-text-3); font-size: 12px; margin-top: 2px; }
/* bug#4 截断修复：结果表「标题/精简内容」多行内容允许换行完整展示（全局表格单行省略在此不适用） */
.search-results :deep(.el-table .cell) { white-space: normal; }
.missing { color: var(--vkb-warn); font-size: 12px; }
.stats { font-size: 12px; color: var(--vkb-text-2); }
.score-total { font-size: 15px; font-weight: 700; color: var(--vkb-primary); }
.result-bar { margin-top: 14px; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
/* v11 设置弹层 */
.opts-pop { display: flex; flex-direction: column; gap: 12px; }
.opt-row { display: flex; align-items: center; gap: 10px; }
.opt-label { font-size: 13px; color: var(--vkb-text-2); min-width: 150px; }
/* AI 综合答案 */
.answer-card { margin-top: 14px; }
.answer-body { font-size: 14px; line-height: 1.8; color: var(--vkb-text-1); }
.cite-legend { font-size: 12px; color: var(--vkb-text-3); }
.answer-body :deep(.cite) { display: inline-block; font-size: 12px; font-weight: 600; border-radius: 4px; padding: 0 4px; margin: 0 1px; transform: translateY(-1px); }
.answer-body :deep(.cite-V) { background: var(--vkb-ok-soft); color: var(--vkb-ok); }
.answer-body :deep(.cite-W) { background: var(--vkb-primary-soft); color: var(--vkb-primary); }
.answer-body :deep(.cite-G) { background: var(--vkb-warn-soft); color: var(--vkb-warn); }
/* 联网补充 */
.web-card { margin-top: 14px; }
.engine-note { font-size: 12px; color: var(--vkb-text-3); }
.web-item { padding: 8px 0; border-bottom: 1px dashed var(--vkb-line-2); }
.web-item:last-child { border-bottom: none; }
.web-title { color: var(--vkb-text-1); font-weight: 500; text-decoration: none; font-size: 14px; }
.web-title:hover { color: var(--vkb-primary); }
.web-summary { color: var(--vkb-text-2); font-size: 12px; margin-top: 3px; line-height: 1.5; }
.repo-item { padding: 8px 0; border-bottom: 1px dashed var(--vkb-line-2); }
.repo-item:last-child { border-bottom: none; }
.repo-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; }
.repo-meta { font-size: 12px; color: var(--vkb-text-3); white-space: nowrap; }
.repo-readme { color: var(--vkb-text-3); font-size: 12px; margin-top: 3px; background: var(--vkb-bg-page); border-radius: 4px; padding: 4px 8px; }
</style>
