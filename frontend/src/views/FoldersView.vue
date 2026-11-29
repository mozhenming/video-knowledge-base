<template>
  <div>
  <!-- v6：模式开关 + 双向同步 + 回收站 -->
  <div class="folders-toolbar">
    <ModeSwitch />
    <el-button v-if="!isDemo" size="small" :loading="syncing" @click="syncDisk"><AppIcon name="RefreshCw" :size="16" class="btn-ic" /><span>双向同步</span></el-button>
    <HelpDot v-if="!isDemo" text="让分类树和磁盘文件夹保持一致：磁盘新建的目录导入成分类，库里删掉的目录补建或移入回收站。" />
    <el-button v-if="!isDemo" size="small" @click="openTrash"><AppIcon name="Trash2" :size="16" class="btn-ic" /><span>回收站</span></el-button>
    <span v-if="isDemo" class="tip">演示模式：增删改只在演示树生效，不写磁盘</span>
  </div>
  <el-row :gutter="16">
    <!-- 左：分类树（文件夹 + 文件叶子节点） -->
    <el-col :xs="24" :md="10" :span="10">
      <el-card>
        <template #header>
          <div style="display:flex;justify-content:space-between;align-items:center">
            <span style="display:inline-flex;align-items:center;gap:6px"><b>分类文件夹（主文件夹唯一 · 多标签）</b>
            <HelpDot text="用文件夹给视频分类归档，跟磁盘目录一一对应。可拖动节点调整层级，悬停节点出现的按钮可增删改合并。" /></span>
            <el-button size="small" type="primary" text @click="createRoot">+ 一级分类</el-button>
          </div>
        </template>
        <el-tree :data="treeData" node-key="id" default-expand-all draggable :allow-drop="allowDrop"
          @node-drop="onDrop" @node-click="(data: any) => onNodeClick(data)">
          <template #default="{ data }">
            <span class="tree-node" :class="{ file: data.isFile }">
              <span :title="data.isFile ? data.name : data.path" class="ft-cell"><AppIcon v-if="data.isFile" :name="(fileIcon(data.ext) as any)" :size="14" /> {{ data.name }}</span>
              <!-- R4.1 角标：已入知识库数 / 身份证总数（含子树） -->
              <span v-if="!data.isFile && (data.video_count_all || 0) > 0" class="node-badge"
                :title="`身份证 ${data.video_count_all} 条（直连 ${data.video_count}），其中已入知识库 ${data.kb_count_all} 条`">
                <el-tag v-if="data.kb_count_all" size="small" type="success" effect="plain">{{ data.kb_count_all }}</el-tag>
                <el-tag size="small" type="info" effect="plain">{{ data.video_count_all }}</el-tag>
              </span>
              <span v-if="!data.isFile" class="node-actions">
                <el-button text size="small" @click.stop="reveal(data)" title="在资源管理器中打开"><AppIcon name="FolderOpen" :size="16" /></el-button>
                <el-button text type="primary" size="small" @click.stop="createChild(data)">+</el-button>
                <el-button text size="small" @click.stop="rename(data)">改名</el-button>
                <el-button text size="small" @click.stop="merge(data)">合并</el-button>
                <el-button text type="danger" size="small" @click.stop="remove(data)">删</el-button>
              </span>
            </span>
          </template>
        </el-tree>
        <div v-if="!isDemo" class="tip" style="margin-top:8px">
          树中文件图标节点为该文件夹内的磁盘文件（任意格式；Thumbs.db 等系统垃圾已排除）
        </div>
      </el-card>
    </el-col>

    <!-- 右：文件列表 + 分类体检 + 待确认建议 + 知识页 -->
    <el-col :xs="24" :md="14" :span="14">
      <!-- v6 场景6：选中分类的文件列表 + R4.1 身份证列表 -->
      <el-card v-if="selected">
        <template #header>
          <div style="display:flex;justify-content:space-between;align-items:center">
            <b><AppIcon name="Folder" :size="16" /> {{ selected.path }}</b>
            <el-button size="small" @click="loadFiles(); loadFolderVideos()">刷新</el-button>
          </div>
        </template>
        <el-tabs v-model="folderTab">
          <el-tab-pane :label="`磁盘文件（${fileList.length}）`" name="files">
            <el-table v-if="fileList.length" :data="fileList" size="small" max-height="260">
              <el-table-column label="名称" min-width="220" show-overflow-tooltip>
                <template #default="{ row }"><span class="ft-cell"><AppIcon :name="(fileIcon(row.ext) as any)" :size="14" /> {{ row.name }}</span></template>
              </el-table-column>
              <el-table-column label="格式" width="70">
                <template #default="{ row }"><el-tag size="small" type="info">{{ row.ext }}</el-tag></template>
              </el-table-column>
              <el-table-column label="大小" width="90">
                <template #default="{ row }">{{ fmtSize(row.size) }}</template>
              </el-table-column>
              <el-table-column label="修改时间" width="130" prop="mtime" show-overflow-tooltip />
              <el-table-column label="标签" width="90">
                <template #default><span class="tip">—</span></template>
              </el-table-column>
            </el-table>
            <el-empty v-else description="该文件夹下暂无文件（磁盘实时扫描）" :image-size="60" />
          </el-tab-pane>
          <el-tab-pane :label="`身份证（${folderVideos.length}）`" name="videos">
            <!-- R4.1 打通：分类→身份证卡片列表（含子分类），此前只能看磁盘文件 -->
            <el-table v-if="folderVideos.length" :data="folderVideos" size="small" max-height="260">
              <el-table-column label="标题" min-width="220" show-overflow-tooltip>
                <template #default="{ row }">{{ row.title }}</template>
              </el-table-column>
              <el-table-column label="平台" width="80">
                <template #default="{ row }"><el-tag size="small" type="info">{{ row.platform }}</el-tag></template>
              </el-table-column>
              <el-table-column label="知识库" width="90">
                <template #default="{ row }">
                  <el-tag size="small" :type="row.kb_status === 'included' ? 'success' : 'info'">
                    {{ row.kb_status === 'included' ? '已入库' : row.kb_status === 'pending' ? '待入库' : '仅身份证' }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column label="操作" width="90">
                <template #default="{ row }">
                  <el-button size="small" text type="primary"
                    @click="$router.push(`/projects/${row.project_id}?video_id=${row.id}`)">查看</el-button>
                </template>
              </el-table-column>
            </el-table>
            <el-empty v-else description="该分类下暂无身份证（含子分类）" :image-size="60" />
          </el-tab-pane>
        </el-tabs>
      </el-card>

      <el-card :style="{ marginTop: selected ? '16px' : 0 }">
        <template #header>
          <div style="display:flex;justify-content:space-between;align-items:center">
            <span style="display:inline-flex;align-items:center;gap:6px"><b>分类体检（AI 检查分类是否合理）</b>
            <HelpDot text="让 AI 检查分类是否合理：找出放错位置的视频和可以合并的分类，你确认后一键调整。会消耗少量 token。" /></span>
            <el-button size="small" type="primary" :disabled="!llmReady" :loading="checkupLoading"
              @click="runCheckup">开始体检</el-button>
          </div>
        </template>
        <div v-if="!llmReady" class="tip">未配置大模型——到「设置 → 模型相关」配置后可用（体检会消耗 token）</div>
        <template v-else-if="checkupResult">
          <el-alert type="info" :closable="false"
            :title="checkupResult.summary || '体检完成'" style="margin-bottom:10px" />
          <div v-if="(checkupResult.misclassified || []).length">
            <b>放错分类的视频（{{ checkupResult.misclassified.length }}）：</b>
            <div v-for="it in checkupResult.misclassified" :key="it.video_id" class="checkup-row">
              <span>#{{ it.video_id }} {{ (it.now_path || '').split('/').pop() }} → <b>{{ it.suggest_path }}</b>
                <span class="tip">（{{ it.reason }}）</span></span>
            </div>
            <el-button size="small" type="primary" style="margin-top:8px" @click="applyCheckup(false)">一键采纳分类调整</el-button>
          </div>
          <div v-if="(checkupResult.merge_suggestions || []).length" style="margin-top:10px">
            <b>可合并的分类：</b>
            <div v-for="(it, i) in checkupResult.merge_suggestions" :key="i" class="checkup-row">
              {{ it.from }} → {{ it.to }} <span class="tip">（{{ it.reason }}）</span>
            </div>
            <el-button size="small" style="margin-top:8px" @click="applyCheckup(true)">采纳合并建议</el-button>
          </div>
          <div v-if="(checkupResult.rejected_merges || []).length" style="margin-top:10px">
            <el-tooltip content="目标是源分类自身或其子分类——此类合并会把目录搬进自己内部，已自动拦截">
              <b style="color:var(--vkb-warn)">已拦截的非法合并建议（{{ checkupResult.rejected_merges.length }}）：</b>
            </el-tooltip>
            <div v-for="(it, i) in checkupResult.rejected_merges" :key="i" class="checkup-row tip">
              {{ it.from }} → {{ it.to }}
            </div>
          </div>
        </template>
        <el-empty v-else description="点击「开始体检」让 AI 分析分类合理性（会先提示 token 消耗）" :image-size="60" />
      </el-card>

      <!-- 待确认建议折叠保留（PRD AC-5.5-2/3 不能删） -->
      <el-collapse style="margin-bottom:16px">
        <el-collapse-item :title="`AI 分类建议 · 待确认（${pending.length}）`">
          <template #title>
            <span>AI 分类建议 · 待确认（{{ pending.length }}）</span>
            <HelpDot text="AI 给新视频推荐的分类先放这里等你确认，确认后才正式归档。可逐条确认或全部一次确认。" />
          </template>
          <div style="margin-bottom:8px">
            <el-button size="small" type="primary" @click="batchConfirm">全部确认</el-button>
          </div>
          <el-table :data="pending" size="small" max-height="220">
            <el-table-column label="视频" prop="title" show-overflow-tooltip min-width="200" />
            <el-table-column label="建议分类" width="200" show-overflow-tooltip>
              <template #default="{ row }">
                <el-tag size="small" type="warning">{{ row.suggest_path || '无建议' }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="90">
              <template #default="{ row }">
                <el-button size="small" type="primary" text @click="confirmOne(row)">确认</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-collapse-item>
      </el-collapse>

      <!-- 分类知识页（借鉴增强 A：生成/更新 + 归档区展示） -->
      <el-card style="margin-top:16px" v-if="selected">
        <template #header>
          <div style="display:flex;justify-content:space-between;align-items:center">
            <span style="display:inline-flex;align-items:center;gap:6px"><b>知识页 · {{ selected.path }}</b>
            <HelpDot text="把这一分类下所有视频的内容汇总成一页知识总结，还能把问答归档进来，方便系统性回顾一个主题。" /></span>
            <el-button size="small" type="primary" :loading="compiling" @click="compileWiki(false)">
              {{ wiki.exists ? '更新知识页' : '生成知识页' }}
            </el-button>
          </div>
        </template>
        <div v-if="wiki.exists">
          <pre class="wiki-content">{{ wiki.content_md }}</pre>
          <template v-if="wiki.archived_md">
            <el-divider>归档问答（借鉴 LLM Wiki Archive）</el-divider>
            <pre class="wiki-content archived">{{ wiki.archived_md }}</pre>
          </template>
        </div>
        <el-empty v-else description="尚未生成知识页。点击右上角生成（无模型时生成目录模式）" :image-size="60" />
      </el-card>
    </el-col>
  </el-row>

  <!-- v6：双向同步报告 + 差异清单 -->
  <el-dialog v-model="syncDialog" title="双向同步报告" width="720px">
    <el-alert v-if="syncReport" type="success" :closable="false" :title="syncMsg" style="margin-bottom:12px" />
    <template v-if="syncReport">
      <div style="margin-bottom:10px;font-size:13px">
        <div v-if="syncReport.imported_folders?.length">从磁盘导入分类 {{ syncReport.imported_folders.length }} 个（含文件 {{ syncReport.imported_files }} 个）：<div class="tip">{{ syncReport.imported_folders.join('、') }}</div></div>
        <div v-if="syncReport.created_dirs?.length">补建磁盘目录 {{ syncReport.created_dirs.length }} 个：<div class="tip">{{ syncReport.created_dirs.join('、') }}</div></div>
        <div v-if="!syncReport.imported_folders?.length && !syncReport.created_dirs?.length && !syncReport.diffs?.length" class="tip">磁盘与分类树已一致（幂等：重复同步不产生重复数据）</div>
      </div>
      <template v-if="syncReport.diffs?.length">
        <el-divider content-position="left">待人工确认差异（{{ syncReport.diffs.length }} 条——不自动删除任何数据）</el-divider>
        <el-table :data="syncReport.diffs" size="small" max-height="300">
          <el-table-column label="路径" min-width="240" show-overflow-tooltip prop="path" />
          <el-table-column label="类型" width="110">
            <template #default="{ row }">
              <el-tag size="small" :type="row.kind === 'soft_left' ? 'warning' : 'info'">
                {{ row.kind === 'soft_left' ? '库已删·盘残留' : row.kind === 'invalid_dir' ? '目录名无法导入' : '补建失败' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="说明" min-width="160" show-overflow-tooltip prop="detail" />
          <el-table-column label="操作" width="240">
            <template #default="{ row }">
              <el-button v-if="row.actions.includes('import')" size="small" type="primary"
                @click="resolveDiff(row, 'import')">导入为分类</el-button>
              <el-button v-if="row.actions.includes('trash')" size="small" type="warning"
                @click="resolveDiff(row, 'trash')">移入回收站</el-button>
              <el-button size="small" text @click="resolveDiff(row, 'ignore')">忽略</el-button>
            </template>
          </el-table-column>
        </el-table>
      </template>
    </template>
    <template #footer>
      <el-button @click="syncDialog = false">关闭</el-button>
      <el-button type="primary" @click="syncDisk">再同步一次</el-button>
    </template>
  </el-dialog>

  <!-- v6：回收站 -->
  <el-dialog v-model="trashDialog" title="回收站（删除的分类在此还原）" width="640px">
    <el-table v-if="trashList.length" :data="trashList" size="small">
      <el-table-column label="分类路径" min-width="220" show-overflow-tooltip prop="path" />
      <el-table-column label="删除时间" width="140" prop="trashed_at" />
      <el-table-column label="子分类" width="70" prop="folders" />
      <el-table-column label="文件" width="60" prop="files" />
      <el-table-column label="操作" width="90">
        <template #default="{ row }">
          <el-button size="small" type="primary" @click="restoreTrash(row)">还原</el-button>
        </template>
      </el-table-column>
    </el-table>
    <el-empty v-else description="回收站为空" :image-size="60" />
    <div class="tip" style="margin-top:8px">
      回收站位于 backend/data/_trash/（按删除日期保留原层级结构），也可在资源管理器中手动找回
    </div>
    <template #footer>
      <el-popconfirm title="清理全部历史软删记录（无磁盘去向的旧数据行；回收站数据保留，视频记录只解除引用不删除）？"
        @confirm="purgeDeleted">
        <template #reference>
          <el-button size="small" type="danger" plain>清理历史软删记录</el-button>
        </template>
      </el-popconfirm>
      <el-button @click="trashDialog = false">关闭</el-button>
    </template>
  </el-dialog>
  </div>
</template>

<script setup lang="ts">
/**
 * 分类文件夹管理（PRD 5.5 / AC-5.5-1~4 + v6 双向同步改造）。
 * v6：树文件叶子、右侧文件列表、双向同步报告+差异清单、删除预览、回收站还原。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import request from '../api/request'
import { safePrompt, safeConfirm } from '../utils/ask'
import ModeSwitch from '../components/ModeSwitch.vue'
import HelpDot from '../components/HelpDot.vue'
import AppIcon from '../components/AppIcon.vue'

const router = useRouter() // N6：md 叶子跳知识库文档页

const tree = ref<any[]>([])
const pending = ref<any[]>([])
const selected = ref<any>(null)
const wiki = ref<any>({ exists: false })
const compiling = ref(false)
// v4 条2：分类体检
const llmReady = ref(false)
const checkupLoading = ref(false)
const checkupResult = ref<any>(null)
// v5/v6：模式、同步、回收站
const isDemo = ref(true)
const syncing = ref(false)
const syncDialog = ref(false)
const syncReport = ref<any>(null)
const syncMsg = ref('')
const trashDialog = ref(false)
const trashList = ref<any[]>([])
const filesMap = ref<Record<string, any[]>>({})
const fileList = ref<any[]>([])

// 树数据 = 分类树 + 文件叶子（v6 场景6）
const treeData = computed(() => {
  const build = (nodes: any[]): any[] =>
    (nodes || []).map((n) => {
      const files = (filesMap.value[String(n.id)] || []).map((f) => ({
        id: `file-${n.id}-${f.name}`, name: f.name, isFile: true,
        folder_path: n.path, // N6：叶子带父分类路径——md 点击跳文档页定位用
        ...f,
      }))
      return { ...n, children: [...build(n.children || []), ...files] }
    })
  return build(tree.value)
})

function fileIcon(ext: string): string {
  const e = (ext || '').toLowerCase()
  if (['mp4', 'mkv', 'avi', 'mov', 'webm', 'flv', 'wmv'].includes(e)) return 'Film'
  if (['jpg', 'jpeg', 'png', 'gif', 'webp', 'bmp'].includes(e)) return 'Image'
  if (['srt', 'ass', 'vtt', 'ssa'].includes(e)) return 'MessageSquare'
  if (['mp3', 'wav', 'flac', 'aac', 'm4a'].includes(e)) return 'Music'
  if (['doc', 'docx', 'pdf', 'txt', 'md'].includes(e)) return 'FileText'
  if (['xls', 'xlsx', 'csv'].includes(e)) return 'FileBarChart'
  if (['ppt', 'pptx'].includes(e)) return 'FileVideo'
  if (['zip', 'rar', '7z', 'tar', 'gz'].includes(e)) return 'FileArchive'
  return 'Paperclip' // json/其他任意格式统一附件图标
}
function fmtSize(n: number): string {
  if (n == null) return '—'
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`
  return `${(n / 1024 / 1024 / 1024).toFixed(2)} GB`
}

function onNodeClick(data: any) {
  // N6：md 文件叶子点击→跳知识库文档页并定位打开（此前零响应，与文档页行为不一致）
  if (data.isFile) {
    if (String(data.ext || '').toLowerCase() === 'md' && data.folder_path) {
      router.push({ path: '/docs', query: { doc: `${data.folder_path}/${data.name}` } })
    } else {
      ElMessage.info('仅 .md 文档支持跳转预览；其他文件可在项目详情或磁盘目录查看')
    }
    return
  }
  selectFolder(data)
}

async function syncDisk() {
  syncing.value = true
  try {
    const res: any = await request.post('/folders/sync-disk', {})
    syncReport.value = res.data
    syncMsg.value = res.msg
    syncDialog.value = true
    loadTree(); loadFilesMap()
  } catch { /* 已提示 */ } finally { syncing.value = false }
}

async function resolveDiff(row: any, action: string) {
  if (action === 'trash') {
    if (!(await safeConfirm(
      `把磁盘目录「${row.path}」移入回收站？（不删除任何文件，可还原）`, '差异处理', { type: 'warning' },
    ))) return
  }
  const res: any = await request.post('/folders/resolve-diff', { kind: row.kind, path: row.path, action }).catch(() => null)
  if (!res) return
  ElMessage.success(res.msg)
  await syncDisk() // 处理后刷新清单
}

async function openTrash() {
  trashDialog.value = true
  const res: any = await request.get('/folders/trash').catch(() => null)
  trashList.value = res?.data || []
}

async function restoreTrash(row: any) {
  const res: any = await request.post(`/folders/${row.id}/restore`, {}).catch((e: any) => e)
  if (res?.code === 0) {
    ElMessage.success(res.msg)
    openTrash(); loadTree(); loadFilesMap()
  }
}

async function purgeDeleted() {
  const res: any = await request.post('/folders/purge-deleted', {}).catch((e: any) => e)
  if (res?.code === 0) {
    ElMessage.success(res.msg)
    loadTree(); loadFilesMap()
  }
}

async function loadTree() {
  const res: any = await request.get('/folders/tree').catch(() => null)
  tree.value = res?.data || []
}
async function loadFilesMap() {
  if (isDemo.value) { filesMap.value = {}; return }
  const res: any = await request.get('/folders/files-map').catch(() => null)
  filesMap.value = res?.data || {}
}
async function loadFiles() {
  if (!selected.value) return
  const res: any = await request.get(`/folders/${selected.value.id}/files`).catch(() => null)
  fileList.value = res?.data || []
}
// R4.1：分类→身份证列表（含子分类）
const folderTab = ref('files')
const folderVideos = ref<any[]>([])
async function loadFolderVideos() {
  if (!selected.value) return
  const res: any = await request.get(`/folders/${selected.value.id}/videos`).catch(() => null)
  folderVideos.value = res?.data?.items || []
}
async function loadPending() {
  const projects: any = await request.get('/projects').catch(() => null)
  const list: any[] = []
  // P2 修（20261118）：并发 + 翻页到底——串行 N+1 与 page_size=100 硬截断曾致
  // 项目多时页面长时间挂起、「全部确认」永远漏 >100 条项目的条目
  const fetchAll = async (pid: number) => {
    const items: any[] = []
    for (let page = 1; page <= 50; page++) {
      const res: any = await request.get(`/projects/${pid}/videos`, { params: { page_size: 100, page } }).catch(() => null)
      const got = res?.data?.items || []
      items.push(...got)
      const total = res?.data?.total ?? 0
      if (got.length < 100 || (total && items.length >= total)) break
    }
    return items
  }
  const perProject = await Promise.all((projects?.data || []).map((p: any) => fetchAll(p.id)))
  for (const items of perProject) {
    for (const v of items) {
      if (v.folder_status === 'pending' && v.folder_suggest_reason) {
        // R4.1 修复：建议列用建议字段（此前误用当前分类字段，恒显示「无建议」）
        list.push({ id: v.id, title: v.title, suggest_path: v.folder_suggest_path, suggest_id: v.folder_suggest_id })
      }
    }
  }
  pending.value = list
}

async function selectFolder(data: any) {
  selected.value = data
  loadFiles()
  loadFolderVideos()
  const res: any = await request.get(`/wiki/folders/${data.id}`).catch(() => null)
  wiki.value = res?.data || { exists: false }
}
async function compileWiki(force: boolean) {
  compiling.value = true
  try {
    const res: any = await request.post(`/wiki/folders/${selected.value.id}/compile${force ? '?force=1' : ''}`)
    wiki.value = res.data
    ElMessage.success('知识页已更新')
  } catch { /* 已提示 */ } finally { compiling.value = false }
}

async function createRoot() {
  const value = await safePrompt('一级分类名称', '新建分类')
  if (!value) return
  const res: any = await request.post('/folders', { name: value }).catch(() => null)
  if (!res) return
  loadTree(); loadFilesMap()
}
async function createChild(data: any) {
  const value = await safePrompt(`在「${data.name}」下新建子分类`, '新建子分类')
  if (!value) return
  const res: any = await request.post('/folders', { name: value, parent_id: data.id }).catch(() => null)
  if (!res) return
  loadTree(); loadFilesMap()
}
async function rename(data: any) {
  const value = await safePrompt('新名称（磁盘原地改名，内容不动）', '重命名', { inputValue: data.name })
  if (!value) return
  const res: any = await request.patch(`/folders/${data.id}`, { name: value }).catch(() => null)
  if (!res) return
  ElMessage.success(res.msg || '已重命名')
  loadTree(); loadFilesMap()
  if (selected.value?.id === data.id) { selected.value = { ...selected.value, name: value }; loadFiles() }
}

function flatTree(): any[] {
  const out: any[] = []
  const walk = (nodes: any[]) => (nodes || []).forEach((n) => { if (!n.isFile) { out.push(n); walk(n.children) } })
  walk(tree.value)
  return out
}
async function merge(data: any) {
  const flat = flatTree().filter((f) => f.id !== data.id)
  // v6 BUG-1 前端拦截：目标不能是源自身或其子分类（后端再兜底）
  const illegal = (p: string) => p === data.path || p.startsWith(data.path + '/')
  const value = await safePrompt(
    `把「${data.name}」的视频/子分类/文件全部合并到目标分类（输入目标完整路径）`, '合并分类',
    { inputValue: flat[0]?.path || '' },
  )
  if (!value) return
  const target = flat.find((f) => f.path === value)
  if (!target) return ElMessage.warning('目标分类不存在')
  if (illegal(target.path)) return ElMessage.warning('不能合并到自身或它的子分类下')
  const res: any = await request.post(`/folders/${data.id}/merge`, { target_id: target.id }).catch(() => null)
  if (!res) return
  ElMessage.success(res.msg)
  loadTree(); loadFilesMap()
}

async function remove(data: any) {
  // v6 BUG-3：先预览影响面再确认
  const prev: any = await request.get(`/folders/${data.id}/delete-preview`).catch(() => null)
  const p = prev?.data
  if (!p) return ElMessage.error('获取删除预览失败')
  const lines = [`将删除分类「${p.path}」`]
  if (p.folders > 1) lines.push(`含子分类 ${p.folders - 1} 个`)
  if (p.files) lines.push(`磁盘文件 ${p.files} 个（整体移入回收站，可还原）`)
  if (p.videos) lines.push(`已入库视频记录 ${p.videos} 条（保留关联，不删除）`)
  if (!(await safeConfirm(lines.join('；') + '。确认删除？', '删除分类', { type: 'warning' }))) return
  const res: any = await request.delete(`/folders/${data.id}`).catch(() => null)
  if (!res) return
  ElMessage.success(res.msg || '已删除')
  if (selected.value?.id === data.id) { selected.value = null; fileList.value = [] }
  loadTree(); loadFilesMap()
}

async function reveal(data: any) {
  const res: any = await request.post(`/folders/${data.id}/reveal`).catch(() => null)
  if (res) ElMessage.success('已在 Windows 资源管理器中打开')
}
// 全量审核 P1（20261120）：EP allow-drop 实际以 3 参调用 (draggingNode, dropNode, type)——
// 旧签名 4 参导致 drop 收 type 字符串、type 恒 undefined → NaN 恒 false → 拖拽完全不可用
function allowDrop(drag: any, drop: any, type: string) {
  if (drop.data?.isFile) return false  // 审查#14：文件叶子不可作为拖放目标
  // 层级上限 7 级（v6 放宽；后端 MAX_LEVEL 兜底）
  // 三轮扫漏 P3：旧公式 targetLevel - drag.level <= 7 限制的是位移非绝对层级——
  // 低 level 节点可拖到 >MAX_LEVEL 深度。改 targetLevel <= 7
  const targetLevel = type === 'inner' ? drop.level + 1 : drop.level
  return targetLevel <= 7
}
async function onDrop(dragNode: any, dropNode: any, dropType: string) {
  const drag = dragNode.data
  const newParent = dropNode.data
  if (drag.isFile) return // 文件叶子不可拖
  // P1 修复：before/after 是同级排序，不能挂成目标的子节点
  const parentId = dropType === 'inner' ? newParent.id : (newParent.parent_id ?? null)
  // 审查#6：同级排序是 no-op（后端 PATCH 无排序参数）——如实告知，不再假成功
  if (dropType !== 'inner' && (newParent.parent_id ?? null) === (drag.parent_id ?? null)) {
    ElMessage.info('同级排序暂不支持——拖到目标分类上（变为子级）或拖到其他分类实现移动')
    loadTree(); loadFilesMap()  // 审核 P2：el-tree 乐观更新已移位——重建树防 UI 与数据劈叉
    return
  }
  // 复审修：失败重建树防劈叉（旧版 el-tree 已移动但后端拒绝时 UI 停在错误结构）
  const res: any = await request.patch(`/folders/${drag.id}`, {
    parent_id: drag.id === parentId ? null : parentId,
  }).catch(() => null)
  if (res) {
    ElMessage.success('移动成功（知识库归属同步更新）')
  }
  loadTree(); loadFilesMap()
}

async function confirmOne(row: any) {
  const res: any = await request.post(`/videos/${row.id}/confirm-folder`, {}).catch(() => null)
  if (!res) return  // 审查#9：失败不刷列表（拦截器已 toast）
  ElMessage.success('已确认')
  loadPending()
}
async function batchConfirm() {
  const res: any = await request.post(`/videos/batch-confirm-folder`, { video_ids: pending.value.map((p) => p.id) }).catch(() => null)
  if (!res?.data) return
  ElMessage.success(`已确认 ${res.data.confirmed} 条`)
  loadPending()
}

async function runCheckup() {
  const est: any = await request.get('/folders/checkup/estimate').catch(() => null)
  const tokens = est?.data?.estimate_tokens ?? 500
  if (!(await safeConfirm(`本次体检约消耗 ${tokens} token（估算值），是否继续？`, '分类体检', { type: 'info' }))) return
  checkupLoading.value = true
  try {
    const res: any = await request.post('/folders/checkup')
    checkupResult.value = res.data
    ElMessage.success('体检完成')
  } catch { /* 已提示（含未配置模型） */ } finally { checkupLoading.value = false }
}
async function applyCheckup(withMerges: boolean) {
  // N3 修复：合并建议会对磁盘真实生效（内容并走+源目录移除）——前置列出 from→to 清单
  if (withMerges) {
    const merges = (checkupResult.value?.merge_suggestions || checkupResult.value?.merges || []) as any[]
    const detail = merges.length
      ? merges.slice(0, 8).map((m: any) => `「${m.from_name || m.from || m.source}」→「${m.to_name || m.to || m.target}」`).join('\n')
      : '（体检结果中的全部合并建议）'
    try {
      await ElMessageBox.confirm(
        `采纳合并建议将对磁盘真实生效：源文件夹内容并走后移除，不可自动撤销。共 ${merges.length || '若干'} 项：\n${detail}\n\n确定执行？`,
        '磁盘合并确认', { confirmButtonText: '确认合并', cancelButtonText: '取消', type: 'warning' })
    } catch { return }
  }
  const res: any = await request.post('/folders/checkup/apply', {
    result: checkupResult.value, apply_merges: withMerges,
  })
  ElMessage.success(res.msg)
  checkupResult.value = null
  loadTree(); loadPending()
}

onMounted(async () => {
  const settings: any = await request.get('/settings').catch(() => null)
  isDemo.value = settings?.data?.ui_mode !== 'real'
  llmReady.value = !!(settings?.data?.llm_base_url && settings?.data?.llm_model)
  loadTree(); loadFilesMap(); loadPending()
})
</script>

<style scoped>
.folders-toolbar { display: flex; align-items: center; gap: 12px; margin-bottom: 14px; }
.tree-node { display: flex; justify-content: space-between; align-items: center; width: 100%; padding-right: 8px; }
.tree-node.file { color: var(--vkb-text-2); font-size: 13px; }
.node-actions { visibility: hidden; flex-shrink: 0; }
:hover > .node-actions,
:focus-within > .node-actions { visibility: visible; }  /* N5：键盘聚焦可达（visibility 元素仍占位故可聚焦） */
/* N16：树节点名称截断——长文件夹名不再与隐藏按钮区重叠 */
.ft-cell { display: inline-flex; align-items: center; gap: 4px; flex: 1; min-width: 0;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.node-badge { margin-left: 6px; display: inline-flex; gap: 3px; transform: scale(0.9); transform-origin: left center; }
.checkup-row { font-size: 13px; padding: 4px 0; border-bottom: 1px dashed var(--vkb-bg-block); }
/* .tip 已收编至 ep-override.css 全局 */
.wiki-content { white-space: pre-wrap; font-size: 13px; line-height: 1.8; max-height: 420px; overflow-y: auto;
  background: var(--vkb-bg-page); padding: 12px; border-radius: 6px; }
.wiki-content.archived { background: var(--vkb-warn-soft); }
</style>
