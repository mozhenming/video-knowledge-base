<template>
  <div>
    <!-- 顶部：标题 + 搜索 -->
    <el-card class="docs-head">
      <div class="head-row">
        <b style="font-size:14px">知识库文档</b>
        <HelpDot text="这里是知识库的文档库：每条视频入库后自动生成一篇 Markdown 身份证文档，按分类归档。左边点文档看全文，顶部搜索框可按文件名/标题/摘要/正文找文档；配置了向量模型时还会自动补语义相关的文档（命中来源标「语义向量」）。" />
        <el-input v-model="query" class="search-input" placeholder="搜文件名 / 标题 / 摘要 / 正文"
          clearable @keydown.enter.exact.prevent="(e: any) => { if (!e.isComposing) doSearch() }" @clear="view = 'doc'">
          <template #append>
            <el-button @click="doSearch">搜索</el-button>
          </template>
        </el-input>
      </div>
    </el-card>

    <!-- 空态引导：库里还没有文档（01C·B 渐隐点阵底：空态语义） -->
    <el-card v-if="loaded && !treeData.length" class="empty-pane bg-dots">
      <el-empty description="先入库视频自动生成文档">
        <el-button type="primary" @click="$router.push('/projects')">去采集视频</el-button>
      </el-empty>
    </el-card>

    <div v-else class="docs-layout">
      <!-- 左：目录树 -->
      <el-card class="tree-pane">
        <!-- BUG-7（20261129 拍板二批③）：只看知识库/全部切换 + 入库标识（不改目录结构） -->
        <div class="tree-filter">
          <el-radio-group v-model="kbFilter" size="small">
            <el-radio-button value="all">身份证+知识库</el-radio-button>
            <el-radio-button value="included">只看知识库</el-radio-button>
          </el-radio-group>
        </div>
        <el-tree :data="treeData" node-key="id" default-expand-all :expand-on-click-node="false"
          highlight-current :props="{ label: 'name', children: 'children' }" @node-click="onNodeClick">
          <template #default="{ data }">
            <span class="tree-node">
              <AppIcon v-if="!data.isFile" name="Folder" :size="16" class="tree-ic" />
              <AppIcon v-else-if="data.is_index" name="FileStack" :size="16" class="tree-ic" />
              <AppIcon v-else name="FileText" :size="16" class="tree-ic" />
              <span class="node-name" :title="data.title || data.name">{{ data.name }}</span>
              <!-- BUG-7：目录入库徽标（已入库数/文档总数） -->
              <span v-if="!data.isFile && data.kb_total" class="dir-badge"
                :class="{ 'dir-badge-full': data.kb_included === data.kb_total }">
                {{ data.kb_included }}/{{ data.kb_total }}
              </span>
              <!-- BUG-7：文件入库标识（已入库绿标 / 未入库灰标） -->
              <el-tag v-if="data.isFile && data.kb_status === 'included'" size="small" type="success" effect="plain">已入库</el-tag>
              <el-tag v-else-if="data.isFile" size="small" type="info" effect="plain">未入库</el-tag>
              <el-tag v-if="data.isLearning" size="small" type="warning" effect="plain">学习区</el-tag>
            </span>
          </template>
        </el-tree>
      </el-card>

      <!-- 右：搜索结果 / 文档预览 -->
      <el-card class="doc-pane">
        <!-- 搜索结果列表 -->
        <template v-if="view === 'search'">
          <div class="pane-title">
            「{{ searched }}」的搜索结果（{{ results.length }} 条）
            <HelpDot text="点任意一条结果打开对应文档；命中来源标注了是文件名/标题/摘要还是正文命中。" />
          </div>
          <el-empty v-if="!results.length" description="没有匹配的文档，换个关键词试试" />
          <div v-for="r in results" :key="r.rel_path" class="search-hit" @click="openDoc(r.rel_path)">
            <div class="hit-title">{{ r.title || r.name }}
              <el-tag v-for="h in r.hit_in" :key="h" size="small" class="hit-tag">{{ h }}</el-tag>
            </div>
            <div class="hit-snippet">{{ r.snippet }}</div>
            <div class="hit-path">{{ r.rel_path }}</div>
          </div>
        </template>

        <!-- 文档预览 -->
        <template v-else-if="view === 'doc' && doc">
          <div class="meta-bar">
            <div class="meta-title">{{ doc.front_matter.title || doc.raw_path.split('/').pop() }}</div>
            <div class="meta-tags">
              <el-tag v-if="doc.front_matter.platform" size="small" type="info">{{ doc.front_matter.platform }}</el-tag>
              <el-tag v-if="doc.front_matter.kb_status" size="small" :type="statusType(doc.front_matter.kb_status)">
                {{ statusText(doc.front_matter.kb_status) }}
              </el-tag>
              <el-tag v-for="t in docTags" :key="t" size="small" effect="plain">{{ t }}</el-tag>
              <span class="meta-path">{{ doc.raw_path }}</span>
              <!-- C7-2：笔记类可编辑（front-matter 无 video_id/aweme_id）；系统镜像只读 -->
              <el-button v-if="isNoteDoc && !editing" size="small" text type="primary" @click="startEdit">编辑</el-button>
              <el-tag v-else-if="!isNoteDoc" size="small" effect="plain" type="info">系统镜像只读</el-tag>
            </div>
          </div>
          <!-- U-6（20261111）：AI 摘要此文档（复用问答通道）
               修复：原误放搜索框 #append 插槽内（会撑坏输入框），移至文档预览区 -->
          <div v-if="doc?.html" style="margin:8px 0">
            <el-button size="small" type="primary" plain :loading="summarizing" @click="aiSummarize">AI 摘要此文档</el-button>
            <div v-if="docSummary" class="tip" style="margin-top:6px;white-space:pre-line">{{ docSummary }}</div>
          </div>
          <!-- C7-2 编辑态：textarea 简版；保存走 /docs/save -->
          <div v-if="editing" class="doc-edit">
            <el-input v-model="editContent" type="textarea" :rows="24" placeholder="Markdown 全文" />
            <div style="margin-top:10px;display:flex;gap:8px">
              <el-button type="primary" :loading="saving" @click="saveDoc">保存</el-button>
              <el-button @click="editing = false">取消</el-button>
            </div>
          </div>
          <!-- 修复（20261118）：wikilink 双链事件委托——后端 C7-4 渲染
               <a class="wikilink" data-title="…">，此前白名单剥标识+handler 缺失=双链全断 -->
          <div v-else class="doc-body" v-html="doc.html" @click="onBodyClick"></div>
        </template>

        <!-- 默认提示 -->
        <el-empty v-else description="点击左侧文档查看内容" />
      </el-card>
    </div>
  </div>
</template>

<script setup lang="ts">
/**
 * 知识库文档浏览页（R4.4）：左树右文阅读 library/ 的 Markdown 镜像。
 *
 * 数据源：/api/docs/tree|content|search（后端统一渲染 HTML，前端只 v-html）。
 * 树节点复用 FoldersView 形态 {id, name, isFile}；learning/ 节点标注「学习区」置底。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import HelpDot from '../components/HelpDot.vue'
import { statusText, statusType } from '../utils/statusText'
import AppIcon from '../components/AppIcon.vue'
import request from '../api/request'

const route = useRoute() // N6：接收分类文件夹页跳转（?doc=rel_path 定位打开）

const query = ref('')
const searched = ref('')
const results = ref<any[]>([])
const items = ref<any[]>([])
const loaded = ref(false)
const view = ref<'doc' | 'search'>('doc')
const doc = ref<any>(null)
// BUG-7（20261129）：文档树隔离——all=身份证+知识库（默认）/included=只看已入库；
// 搜索语义档跟随此开关（included→只搜知识库向量库；all→身份证+知识库全量）
const kbFilter = ref<'all' | 'included'>('all')

// ---- C7-2 笔记编辑（笔记类可写；系统镜像只读；保存走 /docs/save） ----
const editing = ref(false)
const editContent = ref('')
const saving = ref(false)
const isNoteDoc = computed(() => {
  const fm = doc.value?.front_matter || {}
  return !fm.video_id && !fm.aweme_id && !!doc.value
})

function startEdit() {
  if (!doc.value) return
  editContent.value = doc.value.raw || doc.value.content || ''
  editing.value = true
}

async function saveDoc() {
  if (!doc.value) return
  saving.value = true
  try {
    await request.post('/docs/save', { path: doc.value.raw_path, content: editContent.value })
    editing.value = false
    await openDoc(doc.value.raw_path)
  } catch {
    // 审查#9：保存失败留在编辑态（拦截器已 toast 具体原因），不再静默吞错
  } finally {
    saving.value = false
  }
}

const docTags = computed(() => {
  const t = doc.value?.front_matter?.tags
  return Array.isArray(t) ? t : []
})

// ---- 目录树构建（平铺 items → 嵌套节点，learning/ 置底标注） ----
// BUG-7（20261129）：kbFilter 过滤 + 目录节点入库徽标计数（kb_included/kb_total）
const treeData = computed(() => {
  const roots: any[] = []
  const dirMap: Record<string, any> = {}
  const dirNode = (rel: string, name: string) => {
    if (!dirMap[rel]) {
      dirMap[rel] = { id: `dir-${rel}`, name, isFile: false, children: [], isLearning: false, kb_included: 0, kb_total: 0 }
    }
    return dirMap[rel]
  }
  const visible = kbFilter.value === 'included'
    ? items.value.filter((it: any) => it.kb_status === 'included')
    : items.value
  for (const it of visible) {
    const parts = (it.rel_path || '').split('/')
    const fileName = parts.pop() as string
    let parent: any[] = roots
    let acc = ''
    for (const seg of parts) {
      acc = acc ? `${acc}/${seg}` : seg
      const node = dirNode(acc, seg)
      if (!parent.includes(node)) parent.push(node)
      if (seg === 'learning' && parts[0] === 'learning') node.isLearning = true
      parent = node.children
    }
    parent.push({ id: `file-${it.rel_path}`, name: fileName, isFile: true, ...it })
    // 目录计数：沿祖先链累计（总数；已入库数按 kb_status）
    const inc = it.kb_status === 'included' ? 1 : 0
    for (const seg of parts) {
      acc = acc ? `${acc}/${seg}` : seg
      const node = dirMap[acc]
      if (node) { node.kb_total += 1; node.kb_included += inc }
    }
  }
  // 学习区目录标注并置底（分类在前，学习区在后）
  const mark = (nodes: any[]) => {
    for (const n of nodes) {
      if (!n.isFile && n.children?.some((c: any) => c.isLearning || c.id === 'dir-learning')) {
        if (n.id === 'dir-learning') n.isLearning = true
        mark(n.children)
      }
    }
  }
  mark(roots)
  roots.sort((a, b) => Number(!!a.isLearning) - Number(!!b.isLearning))
  return roots
})

async function loadTree() {
  try {
    const res: any = await request.get('/docs/tree')
    items.value = res.data || []
  } catch { /* 拦截器已提示 */ }
  loaded.value = true
}

async function openDoc(relPath: string) {
  // N1 修复：编辑态切文档前确认——防把 A 文内容写进 B 文路径（静默数据损坏）
  if (editing.value && editContent.value !== (doc.value?.raw || doc.value?.content || '')) {
    try {
      await ElMessageBox.confirm('当前文档有未保存的修改，切换将丢弃。继续切换？', '未保存提醒', {
        confirmButtonText: '丢弃并切换', cancelButtonText: '留在本页', type: 'warning',
      })
    } catch { return }  // 用户取消：不切换
    editing.value = false
  }
  try {
    const res: any = await request.get('/docs/content', { params: { path: relPath } })
    doc.value = res.data
    view.value = 'doc'
  } catch { /* 拦截器已提示 */ }
}

// wikilink 双链跳转（20261118）：[[标题]] → 按标题在文档树中解析 rel_path → 打开
function onBodyClick(e: MouseEvent) {
  const target = e.target as HTMLElement
  const link = target.closest?.('.wikilink') as HTMLElement | null
  if (!link) return
  // 关键：wikilink 的 href 被后端协议白名单置为「#」——不阻止默认行为会触发
  // hash 路由跳到 dashboard（复审实测抓到），openDoc 被页面切换盖掉
  e.preventDefault()
  const title = (link.getAttribute('data-title') || link.textContent || '').trim()
  if (!title) return
  const hit = (items.value || []).find((it: any) => {
    const fileName = String(it.rel_path || '').split('/').pop() || ''
    return (it.title || '') === title || fileName.replace(/\.md$/i, '') === title
      || String(it.rel_path || '') === title
  })
  if (hit?.rel_path) {
    openDoc(hit.rel_path)
  } else {
    ElMessage.info(`未找到双链指向的文档「${title}」——可能尚未归档入库`)
  }
}

function onNodeClick(data: any) {
  if (data.isFile && data.rel_path) openDoc(data.rel_path)
}

async function doSearch() {
  const q = query.value.trim()
  if (!q) return
  // BUG-7：语义搜索范围跟随树顶开关——只看知识库→scope=kb；身份证+知识库→scope=all
  try {
    const res: any = await request.get('/docs/search',
      { params: { q, scope: kbFilter.value === 'included' ? 'kb' : 'all' } })
    results.value = res.data?.results || []
    searched.value = q
    view.value = 'search'
  } catch { /* 拦截器已提示 */ }
}

onMounted(async () => {
  await loadTree()
  // N6：从分类文件夹页跳转过来时定位打开指定文档（?doc=rel_path）
  const docPath = (route.query.doc as string) || ''
  if (docPath) await openDoc(docPath)
})

const summarizing = ref(false)
const docSummary = ref('')
async function aiSummarize() {
  if (!doc.value?.html) return
  summarizing.value = true
  docSummary.value = ''
  try {
    const text = String(doc.value.html).replace(/<[^>]+>/g, ' ').slice(0, 6000)
    // 报告#17：摘要提问走 docsum- 前缀独立会话——工具型提问不再混入问答历史列表
    const res: any = await request.post('/qa/ask', {
      question: '请用 5 句话以内摘要以下文档的核心内容：\n' + text,
      session_id: 'docsum-' + Date.now().toString(36),
    })
    docSummary.value = res?.data?.answer || res?.msg || '（无摘要）'
  } catch (e: any) {
    docSummary.value = e?.msg || '摘要失败'
  } finally {
    summarizing.value = false
  }
}
</script>

<style scoped>
.docs-head { margin-bottom: 16px; }
.head-row { display: flex; align-items: center; gap: 8px; }
.search-input { margin-left: auto; flex: 1; min-width: 320px; max-width: 520px; }
.empty-pane { padding: 40px 0; }
.docs-layout { display: flex; gap: 16px; align-items: flex-start; }
.tree-pane { width: 320px; flex-shrink: 0; max-height: calc(100vh - 220px); overflow-y: auto; }
.doc-pane { flex: 1; min-width: 0; max-height: calc(100vh - 220px); overflow-y: auto; }

.tree-node { display: flex; align-items: center; gap: 6px; width: 100%; }
.tree-ic { color: var(--vkb-text-3); }
.node-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

/* BUG-7：树顶隔离开关与入库标识 */
.tree-filter { margin-bottom: 8px; }
.dir-badge {
  flex-shrink: 0; font-size: 11px; line-height: 1; padding: 3px 6px;
  border-radius: 9px; color: var(--vkb-text-3);
  background: var(--vkb-bg-block);
}
.dir-badge-full { color: #256b3e; background: #e2f3e8; }

.pane-title { font-weight: 600; margin-bottom: 12px; }
.search-hit { padding: 10px 12px; border-bottom: 1px solid var(--vkb-bg-block); cursor: pointer; border-radius: 8px; }
.search-hit:hover { background: var(--vkb-bg-page); }
.hit-title { font-weight: 600; }
.hit-tag { margin-left: 6px; }
.hit-snippet { color: var(--vkb-text-2); font-size: 13px; margin: 4px 0; line-height: 1.6; }
.hit-path { color: var(--vkb-text-3); font-size: 12px; }

.meta-bar { border-bottom: 1px solid var(--vkb-bg-block); padding-bottom: 12px; margin-bottom: 16px; }
.meta-title { font-size: 18px; font-weight: 600; margin-bottom: 8px; }
.meta-tags { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.meta-path { color: var(--vkb-text-3); font-size: 12px; margin-left: auto; }

/* 正文排版（后端渲染 HTML，此处只管观感）——h1 22px 为 prose 排版特例（阶梯备案） */
.doc-body :deep(h1) { font-size: 22px; margin: 12px 0; }
.doc-body :deep(h2) { font-size: 18px; margin: 18px 0 10px; }
.doc-body :deep(h3) { font-size: 15px; margin: 14px 0 8px; }
.doc-body :deep(p) { line-height: 1.8; margin: 8px 0; }
.doc-body :deep(ul), .doc-body :deep(ol) { padding-left: 22px; line-height: 1.8; }
.doc-body :deep(blockquote) { border-left: 4px solid var(--vkb-line); margin: 10px 0; padding: 4px 14px;
  color: var(--vkb-text-2); background: var(--vkb-bg-page); border-radius: 0 8px 8px 0; }
.doc-body :deep(pre) { background: var(--vkb-code-bg); color: var(--vkb-code-fg); padding: 14px; border-radius: 8px;
  overflow-x: auto; line-height: 1.6; }
.doc-body :deep(code) { font-family: Consolas, monospace; font-size: 13px; }
.doc-body :deep(table) { border-collapse: collapse; margin: 12px 0; width: 100%; }
.doc-body :deep(th), .doc-body :deep(td) { border: 1px solid var(--vkb-line-2); padding: 8px 12px; text-align: left; }
.doc-body :deep(th) { background: var(--vkb-bg-page); }
.doc-body :deep(hr) { border: none; border-top: 1px solid var(--vkb-line-2); margin: 18px 0; }
</style>
