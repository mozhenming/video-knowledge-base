<template>
  <div class="study-page">
    <el-tabs v-model="activeTab">
      <!-- ================= 复习卡片（既有 FSRS 复习） ================= -->
      <el-tab-pane label="复习卡片" name="review">
        <el-row :gutter="16">
          <!-- 今日概览 -->
          <el-col :span="24">
            <el-card class="summary-card">
              <div class="summary-row">
                <div class="stat">
                  <div class="num">{{ summary.due || 0 }}</div>
                  <div class="label">今日到期</div>
                </div>
                <div class="stat">
                  <div class="num">{{ summary.new_available || 0 }}</div>
                  <div class="label">新卡</div>
                </div>
                <div class="stat">
                  <div class="num">~{{ summary.est_minutes || 0 }}</div>
                  <div class="label">预计分钟（到期卡）</div>
                </div>
                <div class="actions">
                  <el-button type="primary" size="large" :loading="loading" @click="startReview">
                    开始复习
                  </el-button>
                  <el-button size="large" @click="loadQueue">刷新</el-button>
                  <el-button size="large" @click="exportAnki">导出 Anki (TSV)</el-button>
                  <HelpDot text="今天的复习任务：到期该复习的旧卡、还能新加的卡、预计要花的时间。点「开始复习」就从到期卡开始；队列里带「新」角标的是新卡。" />
                </div>
              </div>
            </el-card>
          </el-col>

          <!-- 复习区 -->
          <el-col :xs="24" :md="16" :span="16" v-if="current">
            <el-card>
              <div class="card-meta">
                <el-tag size="small" effect="plain">{{ typeLabel(current.card_type) }}</el-tag>
                <el-tag v-if="current.is_new" size="small" type="success" effect="plain">新卡</el-tag>
              </div>
              <div class="front">{{ current.front }}</div>

              <div v-if="revealed" class="back-box">
                <div class="back">{{ current.back }}</div>
                <div v-if="current.explanation" class="explain">{{ current.explanation }}</div>

                <!-- 证据面板（每卡可回原视频） -->
                <div class="evidence" v-if="current.evidence && current.evidence.length">
                  <div class="ev-title">证据来源<HelpDot text="每张卡都附出题依据：原视频里的原话和时间点，点「打开原视频」可回看原处，保证学的都是视频里真说过的。" /></div>
                  <div v-for="(e, i) in current.evidence" :key="i" class="ev-item">
                    <span class="ev-quote">“{{ e.quote }}”</span>
                    <span class="ev-meta" v-if="e.start_ms != null">
                      （{{ fmtTs(e.start_ms) }}<template v-if="e.end_ms != null"> ~ {{ fmtTs(e.end_ms) }}</template>）
                    </span>
                    <el-button size="small" text type="primary"
                               v-if="e.video_id" @click="openVideo(e.video_id)">打开原视频</el-button>
                  </div>
                </div>
              </div>

              <div class="btn-row">
                <template v-if="!revealed">
                  <el-button type="primary" size="large" @click="revealed = true">显示答案</el-button>
                  <HelpDot text="先自己回想答案再点开对照。看完后按记得程度打分（忘了/困难/记得/太简单），分数决定下次复习时间。" />
                </template>
                <template v-else>
                  <el-button type="danger" :disabled="loading" @click="grade('again')">忘了</el-button>
                  <el-button type="warning" :disabled="loading" @click="grade('hard')">困难</el-button>
                  <el-button type="success" :disabled="loading" @click="grade('good')">记得</el-button>
                  <el-button type="primary" plain :disabled="loading" @click="grade('easy')">太简单</el-button>
                  <el-button text @click="flagCard">报告问题</el-button>
                </template>
              </div>
            </el-card>
          </el-col>

          <el-col :xs="24" :md="16" :span="16" v-else>
            <el-card>
              <el-empty :description="emptyText" :image-size="100">
                <el-button type="primary" @click="activeTab = 'learn'">去学习清单生成学习卡</el-button>
                <el-button @click="loadQueue">刷新队列</el-button>
                <el-button v-if="(summary.new_available || 0) > 0" type="warning" plain @click="retryWrong">重练错题</el-button>
              </el-empty>
            </el-card>
          </el-col>

          <!-- 队列侧栏 -->
          <el-col :xs="24" :md="8" :span="8">
            <el-card>
              <template #header><b>复习队列</b>（{{ queue.length }}）<HelpDot text="今天要复习的卡片列表，点任意一张可跳过去先复习它。复习完的卡自动从列表消失。" /></template>
              <div v-for="(c, i) in queue" :key="c.id" class="queue-item"
                   :class="{ active: current && current.id === c.id }"
                   @click="selectCard(c)">
                <span class="q-idx">{{ i + 1 }}</span>
                <span class="q-front">{{ c.front?.slice(0, 24) }}…</span>
                <!-- 报告#24：队列里区分新卡/到期卡（消除「到期 0 却有卡在学」的口径矛盾） -->
                <el-tag v-if="c.is_new" size="small" type="success" effect="plain">新</el-tag>
              </div>
              <el-empty v-if="!queue.length" :description="(summary.new_available || 0) > 0 ? `今日到期 0 张——另有 ${summary.new_available} 张新卡明日进入复习队列` : '暂无待复习'" :image-size="60" />
            </el-card>
          </el-col>
        </el-row>
      </el-tab-pane>

      <!-- ================= 学习清单（R4.3 待学习 + 复习老师） ================= -->
      <el-tab-pane label="学习清单" name="learn">
        <!-- 视图一：待学习清单 -->
        <template v-if="!activeSession">
          <el-card>
            <template #header>
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
                <b>待学习清单</b>（{{ learnQueue.length }}）
                <HelpDot text="在项目列表点卡片上的「待学习」按钮把视频加入这里。选一个开始学习，老师会带你系统讲解、答疑，学完出题检验。" />
                <span style="flex:1"></span>
                <!-- 报告⑪：历史学习会话下拉——切页/刷新后可回到之前的对话（后端会话表现成） -->
                <el-select v-model="historySid" size="small" style="width:240px"
                  placeholder="历史学习会话" clearable filterable
                  @change="resumeSession" @visible-change="(v: boolean) => v && loadLearnSessions()">
                  <el-option v-for="s in learnSessions" :key="s.session_id" :value="s.session_id"
                    :label="`${(s.video_title || '会话').slice(0, 14)}（${stageText(s.stage)}）`" />
                </el-select>
                <el-button size="small" @click="loadLearnQueue">刷新</el-button>
              </div>
            </template>
            <div v-for="v in learnQueue" :key="v.id" class="learn-row">
              <div class="lr-main">
                <div class="lr-title" :title="v.title">{{ v.title || '（无标题）' }}</div>
                <div class="lr-meta">
                  <el-tag size="small" :type="learnStateType(v.learn_state)" effect="plain">
                    {{ learnStateText(v.learn_state) }}
                  </el-tag>
                  <el-tag v-if="v.learn_state === 'done'" size="small" type="success" effect="plain">已学</el-tag>
                  <span class="lr-cards">{{ v.card_count || 0 }} 张学习卡</span>
                </div>
              </div>
              <div class="lr-actions">
                <el-button size="small" :loading="genLoading === v.id" @click="genCards(v)">
                  {{ (v.card_count || 0) > 0 ? '重新生成学习卡' : '生成学习卡' }}
                </el-button>
                <!-- v1.6.3 K6：难度下拉撤下——入门起步，对话里说「太难/太简单」自动调档 -->
                <el-button type="primary" size="small" :loading="starting === v.id" @click="startLearn(v)">{{ starting === v.id ? '老师备课中…' : '开始学习' }}</el-button>
              </div>
            </div>
            <el-empty v-if="!learnQueue.length" description="还没有待学习的视频——到项目列表点卡片上的「待学习」按钮加入复习清单" :image-size="100">
              <el-button type="primary" @click="router.push('/projects')">去项目列表</el-button>
            </el-empty>
          </el-card>
        </template>

        <!-- 视图二：老师界面 -->
        <template v-else>
          <el-card class="teacher-card">
            <div class="t-header">
              <el-button text size="small" @click="backToQueue">← 返回清单</el-button>
              <b class="t-title">{{ activeSession.video?.title || '学习中' }}</b>
              <el-tag size="small" effect="plain">{{ diffText(activeSession.difficulty) }}</el-tag>
              <el-tag size="small" :type="stageType(activeSession.stage)" effect="plain">
                {{ stageText(activeSession.stage) }}
              </el-tag>
            </div>

            <!-- 消息流 -->
            <div class="msg-list" ref="msgListEl">
              <div v-for="m in messages" :key="m.id" class="msg" :class="'msg-' + m.role + ' msg-kind-' + (m.kind || 'chat')">
                <div class="msg-role">{{ m.role === 'user' ? '我' : m.role === 'system' ? '学习记录' : '老师' }}</div>
                <div class="msg-body" v-html="renderStudy(m.content)"></div>
              </div>
            </div>

            <!-- 答题区（quizzing） -->
            <div v-if="activeSession.stage === 'quizzing' && quizQuestions.length" class="quiz-area">
              <div v-for="(q, qi) in quizQuestions" :key="q.id || qi" class="quiz-item">
                <div class="quiz-front">{{ qi + 1 }}.（{{ typeLabel(q.card_type) }}）{{ q.front }}</div>
                <div v-if="q.card_type === 'mcq'" class="q-opts">
                  <el-radio-group v-model="quizAnswers[q.id]">
                    <el-radio v-for="(o, oi) in q.options" :key="oi" :value="oi" class="q-opt">
                      {{ 'ABCD'[oi] || oi }}. {{ o }}
                    </el-radio>
                  </el-radio-group>
                </div>
                <el-input v-else v-model="quizAnswers[q.id]" type="textarea" :rows="2"
                          :placeholder="q.card_type === 'short' ? '写下你的回答…' : '填空答案…'" />
                <div class="q-ev" v-if="q.evidence && q.evidence.length">
                  <!-- 防答案泄露：原文出处默认折叠，学生先作答再点开对照 -->
                  <template v-if="shownEv[q.id]">
                    <span class="ev-quote">“{{ q.evidence[0].quote }}”</span>
                    <span class="ev-meta" v-if="q.evidence[0].start_ms != null">（{{ fmtTs(q.evidence[0].start_ms) }}）</span>
                    <el-button size="small" link @click="shownEv[q.id] = false">收起</el-button>
                  </template>
                  <el-button v-else size="small" link type="primary" @click="shownEv[q.id] = true">
                    显示原文出处（含答案——建议先作答再点）
                  </el-button>
                </div>
              </div>
              <el-button type="primary" :loading="submitting" @click="submitQuiz">提交答案</el-button>
            </div>

            <!-- 判分结果（finished 且有成绩） -->
            <div v-if="activeSession.stage === 'finished' && gradeResult" class="grade-area">
              <div class="grade-score">
                得分：{{ gradeResult.score_text }}（对 {{ gradeResult.correct }} / 错 {{ gradeResult.wrong }}）
                <HelpDot text="错题已自动记入错题本（learning/_wrong.md），可随时复习。" />
              </div>
              <div v-for="r in gradeResult.results" :key="r.card_id" class="grade-item" :class="r.correct ? 'g-ok' : 'g-bad'">
                <div class="g-front">{{ r.correct ? '正确' : '错误' }}：{{ r.front }}</div>
                <div class="g-ans">
                  <span>你的答案：{{ r.user_answer || '（未作答）' }}</span>
                  <span v-if="!r.correct">正确答案：{{ r.correct_answer }}</span>
                </div>
                <div v-if="r.explanation" class="g-exp">{{ r.explanation }}</div>
              </div>
            </div>

            <!-- 操作条 -->
            <div class="t-actions">
              <template v-if="activeSession.stage === 'lecturing'">
                <el-input v-model="chatInput" class="t-input" placeholder="随时向老师提问…（可附截图）"
                          @keydown.enter.exact.prevent="(e: any) => { if (!e.isComposing) sendChat() }" />
                <!-- v1.7.0 多模态：学习提问附图（≤8 张，需全模态模型） -->
                <el-upload :show-file-list="false" :auto-upload="false" accept="image/*"
                  :on-change="onPickStudyImages" multiple :limit="8">
                  <el-button :disabled="chatting" title="附图提问（最多 8 张）">{{ studyImages.length ? `（${studyImages.length}）` : '' }}</el-button>
                </el-upload>
                <el-button type="primary" :loading="chatting" @click="sendChat">发送</el-button>
                <el-button plain type="success" @click="finishLearn">已学习完毕</el-button>
              </template>
              <template v-else-if="activeSession.stage === 'quiz_pending'">
                <el-button type="primary" :loading="quizzing" @click="startQuiz">出几道题检验</el-button>
                <el-button @click="completeNoQuiz">不用了，完成学习</el-button>
              </template>
              <template v-else-if="activeSession.stage === 'quizzing'">
                <span class="tip">作答后点「提交答案」完成本次学习</span>
              </template>
              <template v-else>
                <el-button type="primary" :loading="noting" @click="genLearningNote">生成学习知识页</el-button>
                <el-button @click="backToQueue">返回清单</el-button>
              </template>
            </div>
          </el-card>
        </template>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup lang="ts">
/**
 * 学习页（v1.5 阶段 2 + R4.3 学习闭环）：
 * Tab1 复习卡片 = 今日概览 + FSRS 复习队列 + 证据面板（既有）；
 * Tab2 学习清单 = 待学习身份证列表 → 复习老师界面（讲解/答疑/完毕/出题/判分/反哺知识页）。
 */
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { safePrompt } from '../utils/ask'
import request from '../api/request'
import { downloadFile } from '../utils/download'
import HelpDot from '../components/HelpDot.vue'

// P3（1b 修复）：学习消息轻渲染（markdown 加粗；转义后安全）
function renderStudy(content: string): string {
  const esc = (content || '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  return esc
    .replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>')
    .replace(/\n/g, '<br/>')
}

const router = useRouter()
const activeTab = ref('review')

// ---- 复习卡片（既有） ----
const summary = ref<any>({})
const queue = ref<any[]>([])
const current = ref<any>(null)
const revealed = ref(false)
const loading = ref(false)

const emptyText = computed(() =>
  queue.value.length ? '请选择一张卡开始' :
    (summary.value?.new_available || 0) > 0 ? '今日无到期卡——新卡将在明日进入队列（可到「学习清单」继续学新内容）' : '还没有待复习的学习卡——到「学习清单」选一个视频点「生成学习卡」')

function typeLabel(t: string) {
  return ({ cloze: '填空', mcq: '单选', short: '简答' } as any)[t] || t || '卡片'
}
function fmtTs(ms: number) {
  const s = Math.floor(ms / 1000)
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`
}

async function loadSummary() {
  const res: any = await request.get('/study/summary').catch(() => null)
  summary.value = res?.data || {}
}
async function loadQueue() {
  await loadSummary()
  const res: any = await request.get('/study/queue', { params: { limit: 20 } }).catch(() => null)
  queue.value = res?.data || []
  if (!current.value && queue.value.length) selectCard(queue.value[0])
}
/** U1（P1-8）：错题重练——把错题卡移回今日队列 */
async function retryWrong() {
  const res: any = await request.post('/study/retry-wrong', {}).catch(() => null)
  if (res) ElMessage.success(res?.msg || '已重练') // 20261111：失败不冒充成功（原兜底 || '已重练' 误导）
  loadQueue()
}

function selectCard(c: any) {
  current.value = c
  revealed.value = false
}
function startReview() {
  if (!queue.value.length) {
    ElMessage.info('今日无待复习——可到「学习清单」生成学习卡')
    return
  }
  selectCard(queue.value[0])
}

async function grade(rating: string) {
  if (!current.value || loading.value) return
  // P1 修复三重竞态：①快照当前卡 ②按钮 loading 防双击 ③idx>=0 守卫
  const card = current.value
  loading.value = true
  try {
    const res: any = await request.post('/study/review', { card_id: card.id, rating })
    ElMessage.success(res.msg || '已评分')
    // 下一张（用快照 id，避免 await 期间 current 已变）
    const idx = queue.value.findIndex((c) => c.id === card.id)
    if (idx >= 0) queue.value.splice(idx, 1)
    if (queue.value.length) selectCard(queue.value[0])
    else { current.value = null; revealed.value = false }
    loadSummary()
  } catch (e: any) {
    ElMessage.error(e?.msg || e?.message || '评分失败')
  } finally {
    loading.value = false
  }
}

async function flagCard() {
  if (!current.value) return
  const value = await safePrompt(
    '哪里有问题？（wrong_answer=答案错 / wrong_evidence=证据错 / too_easy / duplicate / other）',
    '报告问题', { inputPattern: /.+/, inputErrorMessage: '请填原因码' })
  if (!value) return
  const res: any = await request.post('/study/flag', { card_id: current.value.id, reason: value }).catch(() => null)
  // 复审修：失败不再假成功（旧版 catch(null) 后无条件 success）
  if (res) ElMessage.success('已报告，累计 3 次将自动挂起')
}

async function openVideo(videoId: number) {
  // N11 修复：先查视频归属项目，跳 /projects/<pid>?video_id=xx 让详情页精准定位；
  // 无归属项目则直接打开原链接
  try {
    const res: any = await request.get(`/videos/${videoId}`)
    const v = res?.data || {}
    if (v.project_id) {
      router.push({ path: `/projects/${v.project_id}`, query: { video_id: videoId } })
      return
    }
    if (v.video_url) { window.open(v.video_url, '_blank'); return }
    ElMessage.info('该视频未归属任何项目')
  } catch { ElMessage.info('视频信息获取失败') }
}

// ---- 学习清单 + 复习老师（R4.3） ----
const learnQueue = ref<any[]>([])
const genLoading = ref<number | null>(null)
const activeSession = ref<any>(null)
const messages = ref<any[]>([])
const chatInput = ref('')
const chatting = ref(false)
const quizzing = ref(false)
const submitting = ref(false)
const noting = ref(false)
const quizQuestions = ref<any[]>([])
const quizAnswers = ref<Record<number, any>>({})
const shownEv = ref<Record<number, boolean>>({})  // 出题原文出处默认折叠（防答案泄露，点击才显示）
const gradeResult = ref<any>(null)
const msgListEl = ref<HTMLElement | null>(null)

function learnStateText(s: string) {
  return ({ queued: '待学习', learning: '学习中', done: '已学完', none: '未加入' } as any)[s] || s || '待学习'
}
function learnStateType(s: string) {
  return ({ queued: 'warning', learning: 'primary', done: 'success', none: 'info' } as any)[s] || 'info'
}
function diffText(d: string) {
  return ({ beginner: '入门', intermediate: '进阶', advanced: '深度' } as any)[d] || '入门'
}
function stageText(s: string) {
  return ({ lecturing: '讲解/答疑', quiz_pending: '待出题', quizzing: '答题中', finished: '已结束' } as any)[s] || s
}
function stageType(s: string) {
  return ({ lecturing: 'primary', quiz_pending: 'warning', quizzing: 'danger', finished: 'success' } as any)[s] || 'info'
}

async function loadLearnQueue() {
  const res: any = await request.get('/study/learn/queue').catch(() => null)
  // v1.6.3 K6：难度下拉已撤——后端默认 beginner，学情错题率自动降档
  learnQueue.value = res?.data || []
}

// 修复既有 bug①：空态引导不再指向不存在的「视频详情生成学习卡」——清单行就有按钮
async function genCards(v: any) {
  genLoading.value = v.id
  try {
    const res: any = await request.post('/study/generate', { video_id: v.id })
    ElMessage.success(res?.msg || '已生成学习卡')
    await loadLearnQueue()
  } catch (e: any) {
    ElMessage.error(e?.msg || e?.message || '生成失败')
  } finally {
    genLoading.value = null
  }
}

const starting = ref<number | null>(null)  // P0-3（20261111）：长请求 loading（开场白生成 15~30s，此前无反馈被误判「按钮失灵」）
async function startLearn(v: any) {
  if (starting.value) return
  starting.value = v.id
  try {
    const res: any = await request.post('/study/learn/start', {
      video_id: v.id,  // v1.6.3：不传 difficulty——后端入门起步+学情自动调档
    }).catch(() => null)
    if (!res?.data?.session_id) {
      ElMessage.error(res?.msg || '启动学习失败')
      return
    }
    activeSession.value = res.data
    messages.value = []
    if (res.data.resumed) {
      // 报告⑪：复用未结束会话——恢复历史消息，不重复显示开场白
      await loadSessionMessages()
      ElMessage.info('已回到上次的学习会话（未重新备课）')
    } else if (res.data.opening) {
      messages.value.push({ id: 'opening', role: 'assistant', kind: 'opening', content: res.data.opening })
    }
    gradeResult.value = null
    quizQuestions.value = []
    loadLearnSessions()
    scrollBottom()
  } finally {
    starting.value = null
  }
}

// 报告⑪：历史会话下拉（后端 /study/learn/sessions + /study/learn/session/<sid> 均现成）
const learnSessions = ref<any[]>([])
const historySid = ref('')
async function loadLearnSessions() {
  const res: any = await request.get('/study/learn/sessions').catch(() => null)
  learnSessions.value = res?.data || []
}
async function resumeSession(sid: string) {
  if (!sid) return
  const res: any = await request.get(`/study/learn/session/${sid}`).catch(() => null)
  if (!res?.data) { ElMessage.error('会话加载失败'); return }
  activeSession.value = {
    session_id: res.data.session_id, stage: res.data.stage,
    difficulty: res.data.difficulty, quiz: res.data.quiz || [],
    video: { title: res.data.video_title || '学习中' },
  }
  messages.value = res.data.messages || []
  quizQuestions.value = res.data.stage === 'quizzing' ? (res.data.quiz || []) : []
  gradeResult.value = res.data.stage === 'finished' ? (res.data.score || null) : null
  scrollBottom()
}

async function loadSessionMessages() {
  if (!activeSession.value?.session_id) return
  const res: any = await request.get(`/study/learn/session/${activeSession.value.session_id}`).catch(() => null)
  if (res?.data) {
    messages.value = res.data.messages || []
    activeSession.value.stage = res.data.stage
    scrollBottom()
  }
}

// 报告#25：Anki 导出 UI 入口（后端 TSV 端点已有，此前前端无门）
// BUG-12 修：直链 window.open 不带登录态 → fetch+blob
async function exportAnki() {
  const okDl = await downloadFile('/api/study/export/anki', 'study_cards.tsv')
  if (okDl) ElMessage.info('已开始下载 TSV——Anki 里「文件 → 导入」即可使用')
}

// v1.7.0 多模态：学习提问附图
const studyImages = ref<string[]>([])
function onPickStudyImages(file: any) {
  const raw = file?.raw
  if (!raw) return
  if (raw.size > 3 * 1024 * 1024) {
    ElMessage.warning('「' + raw.name + '」超过 3MB——请压缩后重试')
    return
  }
  const reader = new FileReader()
  reader.onload = () => {
    if (studyImages.value.length >= 8) {
      ElMessage.warning('最多 8 张')
      return
    }
    studyImages.value.push(String(reader.result || ''))
  }
  reader.readAsDataURL(raw)
}

async function sendChat() {
  const text = chatInput.value.trim()
  if ((!text && !studyImages.value.length) || !activeSession.value || chatting.value) return
  chatting.value = true
  const imgs = [...studyImages.value]
  studyImages.value = []
  messages.value.push({ id: 'u' + Date.now(), role: 'user', kind: 'chat',
                        content: text + (imgs.length ? `（附 ${imgs.length} 张截图）` : '') })
  chatInput.value = ''
  scrollBottom()
  try {
    const res: any = await request.post('/study/learn/chat', {
      session_id: activeSession.value.session_id, message: text,
      images: imgs.length ? imgs : undefined,
    })
    if (res?.data?.answer) {
      messages.value.push({ id: 'a' + Date.now(), role: 'assistant', kind: 'chat', content: res.data.answer })
    }
    // v1.6.3 K6：难度自适应反馈——调档后界面即时可见
    if (res?.data?.difficulty_changed) {
      if (activeSession.value) activeSession.value.difficulty = res.data.difficulty_changed
      ElMessage.success(res.data.difficulty_note || '讲解难度已调整')
    }
    scrollBottom()
  } catch (e: any) {
    ElMessage.error(e?.msg || e?.message || '提问失败')
    // 审查#13：发送失败回填图片，重发不用重新贴图
    if (imgs.length) studyImages.value = [...imgs, ...studyImages.value]
    if (!chatInput.value.trim()) chatInput.value = text
  } finally {
    chatting.value = false
  }
}

async function finishLearn() {
  const res: any = await request.post('/study/learn/finish', {
    session_id: activeSession.value.session_id,
  }).catch(() => null)
  if (!res?.data) {
    ElMessage.error(res?.msg || '操作失败')
    return
  }
  activeSession.value.stage = res.data.stage
  if (res.data.message) messages.value.push(res.data.message)
  scrollBottom()
}

async function startQuiz() {
  quizzing.value = true
  try {
    const res: any = await request.post('/study/learn/quiz', {
      session_id: activeSession.value.session_id, count: 3,
    })
    if (!res?.data?.questions) {
      ElMessage.error(res?.msg || '出题失败')
      return
    }
    activeSession.value.stage = res.data.stage
    quizQuestions.value = res.data.questions
    quizAnswers.value = {}
    ElMessage.success(res.msg || '已出题')
    scrollBottom()
  } catch (e: any) {
    ElMessage.error(e?.msg || e?.message || '出题失败')
  } finally {
    quizzing.value = false
  }
}

async function submitQuiz() {
  if (submitting.value) return
  submitting.value = true
  try {
    const answers = quizQuestions.value.map((q: any) => ({
      card_id: q.id,
      answer: q.card_type === 'mcq' ? (quizAnswers.value[q.id] ?? null) : (quizAnswers.value[q.id] || ''),
    }))
    const res: any = await request.post('/study/learn/submit', {
      session_id: activeSession.value.session_id, answers,
    })
    if (!res?.data?.grade) {
      ElMessage.error(res?.msg || '提交失败')
      return
    }
    gradeResult.value = res.data.grade
    activeSession.value.stage = res.data.stage
    ElMessage.success(res.msg || '已判分')
    loadLearnQueue()
  } catch (e: any) {
    ElMessage.error(e?.msg || e?.message || '提交失败')
  } finally {
    submitting.value = false
  }
}

async function completeNoQuiz() {
  const res: any = await request.post('/study/learn/complete', {
    session_id: activeSession.value.session_id,
  }).catch(() => null)
  if (!res?.data) {
    ElMessage.error(res?.msg || '操作失败')
    return
  }
  activeSession.value.stage = res.data.stage
  if (res.data.msg) {
    messages.value.push({ id: 'sys' + Date.now(), role: 'system', kind: 'finish', content: res.data.msg })
  }
  ElMessage.success(res.msg || '本次学习结束')
  loadLearnQueue()
}

async function genLearningNote() {
  noting.value = true
  try {
    const res: any = await request.post('/study/learn/note', {
      session_id: activeSession.value.session_id,
    })
    ElMessage.success(res?.msg || '学习知识页已生成')
  } catch (e: any) {
    ElMessage.error(e?.msg || e?.message || '生成失败（视频需先确认分类）')
  } finally {
    noting.value = false
  }
}

function backToQueue() {
  activeSession.value = null
  messages.value = []
  gradeResult.value = null
  quizQuestions.value = []
  loadLearnSessions()  // 报告⑪：返回清单时刷新历史会话（刚学的会话立即可选）
  loadLearnQueue()
}

function scrollBottom() {
  nextTick(() => {
    msgListEl.value?.scrollTo({ top: msgListEl.value.scrollHeight, behavior: 'smooth' })
  })
}

onMounted(() => {
  loadQueue()
  loadLearnQueue()
  loadLearnSessions()  // 报告⑪：历史学习会话下拉
})
</script>

<style scoped>
.study-page { padding: 4px; }
.summary-card .summary-row { display: flex; align-items: center; gap: 40px; }
.stat .num { font-size: var(--vkb-fs-num); font-weight: 700; color: var(--vkb-primary); }
.stat .label { color: var(--vkb-text-3); font-size: 13px; margin-top: 2px; }
.summary-row .actions { margin-left: auto; }
.card-meta { margin-bottom: 10px; display: flex; gap: 8px; }
.front { font-size: 18px; font-weight: 600; line-height: 1.6; min-height: 60px; }
.back-box { margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--vkb-line); }
.back { font-size: 15px; color: var(--vkb-ok); font-weight: 600; }
.explain { margin-top: 8px; color: var(--vkb-text-3); font-size: 13px; }
.evidence { margin-top: 14px; padding: 10px 12px; background: var(--vkb-bg-page); border-radius: 8px; }
.ev-title { font-size: 12px; color: var(--vkb-text-4); margin-bottom: 6px; }
.ev-item { font-size: 13px; margin: 4px 0; }
.ev-quote { color: var(--vkb-text-2); }
.ev-meta { color: var(--vkb-text-4); margin-left: 4px; }
.btn-row { margin-top: 18px; display: flex; gap: 10px; flex-wrap: wrap; }
.queue-item { display: flex; gap: 8px; padding: 8px; border-radius: 6px; cursor: pointer; }
.queue-item:hover { background: var(--vkb-bg-block); }
.queue-item.active { background: var(--vkb-primary-soft); }
.q-idx { color: var(--vkb-text-4); font-size: 12px; min-width: 18px; }
.q-front { font-size: 13px; color: var(--vkb-text-2); }

/* ---- 学习清单 ---- */
.learn-row { display: flex; align-items: center; gap: 12px; padding: 10px 6px; border-bottom: 1px solid var(--vkb-bg-block); }
.learn-row:last-child { border-bottom: none; }
.lr-main { flex: 1; min-width: 0; }
.lr-title { font-size: 15px; font-weight: 600; color: var(--vkb-text-1); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.lr-meta { margin-top: 4px; display: flex; gap: 8px; align-items: center; }
.lr-cards { color: var(--vkb-text-4); font-size: 12px; }
.lr-actions { display: flex; gap: 8px; align-items: center; flex-shrink: 0; }

/* ---- 老师界面 ---- */
.teacher-card .t-header { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; }
.t-title { font-size: 15px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 50%; }
.msg-list { max-height: 52vh; overflow-y: auto; padding: 8px 4px; background: var(--vkb-bg-page); border-radius: 8px; }
.msg { margin: 10px 0; }
.msg-role { font-size: 12px; color: var(--vkb-text-4); margin-bottom: 4px; }
.msg-body { padding: 10px 14px; border-radius: 10px; line-height: 1.7; white-space: pre-wrap; word-break: break-word; font-size: 14px; }
.msg-user .msg-body { background: var(--vkb-primary-soft); color: var(--vkb-primary-deep); margin-left: 18%; }
.msg-assistant .msg-body { background: var(--vkb-surface); border: 1px solid var(--vkb-line); margin-right: 10%; }
.msg-system .msg-body { background: var(--vkb-warn-soft); color: var(--vkb-warn); font-size: 13px; }
.msg-kind-opening .msg-body { background: var(--vkb-ok-soft); border: 1px solid var(--vkb-ok-soft); }
.t-actions { margin-top: 14px; display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.t-input { flex: 1; min-width: 220px; }
/* .tip 已收编至 ep-override.css 全局 */

/* ---- 答题与判分 ---- */
.quiz-area { margin-top: 14px; padding: 12px; border: 1px dashed var(--vkb-line); border-radius: 8px; }
.quiz-item { margin-bottom: 16px; }
.quiz-front { font-size: 15px; font-weight: 600; color: var(--vkb-text-1); margin-bottom: 8px; }  /* F4：拆类名防冲突，对齐 front 风格 */
.q-opts { display: flex; flex-direction: column; gap: 4px; }
html .q-opt { margin-right: 0; }
.q-ev { margin-top: 6px; font-size: 12px; color: var(--vkb-text-3); background: var(--vkb-bg-page); padding: 6px 8px; border-radius: 6px; }
.grade-area { margin-top: 14px; }
.grade-score { font-size: 15px; font-weight: 700; color: var(--vkb-primary); margin-bottom: 12px; }
.grade-item { padding: 10px 12px; border-radius: 8px; margin-bottom: 8px; border-left: 4px solid transparent; }
.grade-item.g-ok { background: var(--vkb-ok-soft); border-left-color: var(--vkb-ok); }
.grade-item.g-bad { background: var(--vkb-bad-soft); border-left-color: var(--vkb-bad); }
.g-front { font-weight: 600; }
.g-ans { margin-top: 4px; font-size: 13px; color: var(--vkb-text-2); display: flex; gap: 16px; flex-wrap: wrap; }
.g-exp { margin-top: 4px; font-size: 12px; color: var(--vkb-text-4); }
</style>
