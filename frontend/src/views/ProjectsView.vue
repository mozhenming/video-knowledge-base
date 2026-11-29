<template>
  <div>
    <el-card>
      <template #header>
        <div style="display:flex;justify-content:space-between;align-items:center">
          <span style="display:inline-flex;align-items:center;gap:6px"><b>采集项目（{{ projects.length }}）</b>
          <HelpDot text="按收藏夹整夹采集自动生成的项目，和手动新建的主题项目都在这。点任意一行进入看板管理里面的视频。" /></span>
          <el-button type="primary" size="small" @click="showCreate = true">+ 新建主题项目</el-button>
        </div>
      </template>
      <el-table :data="projects" @row-click="(row: any) => $router.push(`/projects/${row.id}`)" style="cursor:pointer">
        <el-table-column prop="name" label="项目名" min-width="160" show-overflow-tooltip>
          <template #header>
            <span>项目名</span>
            <HelpDot text="「采集」=整夹采集自动生成；「主题」=手动新建，可把不同来源的视频归到同一主题下。" />
          </template>
          <template #default="{ row }">
            <b>{{ row.name }}</b>
            <el-tag size="small" style="margin-left:6px" :type="row.mode === 'theme' ? 'warning' : 'primary'">
              {{ row.mode === 'theme' ? '主题' : '采集' }}
            </el-tag>
            <el-tag v-if="row.is_demo" size="small" type="warning" effect="dark" style="margin-left:4px">演示</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="source_collects_name" label="来源收藏夹" min-width="120" show-overflow-tooltip />
        <el-table-column label="视频数" width="90">
          <template #default="{ row }">{{ row.health?.total ?? row.video_count }}</template>
        </el-table-column>
        <el-table-column label="健康状态" width="110">
          <template #header>
            <span>健康状态</span>
            <HelpDot text="自动检查项目里视频链接是否还有效。「异常」表示有视频已失效或被删，可进详情逐条处理。" />
          </template>
          <template #default="{ row }">
            <el-tag size="small" :type="row.health?.invalid ? 'danger' : 'success'">
              {{ row.health?.invalid ? `异常 ${row.health.invalid}` : '正常' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="最近同步" width="170">
          <template #default="{ row }">{{ (row.last_sync_at || row.created_at || '').replace('T', ' ').slice(0, 16) }}</template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">{{ { draft: '草稿', running: '进行中', completed: '已完成', failed: '失败', paused: '已暂停' }[row.status] || row.status }}</template>
        </el-table-column>
        <el-table-column label="操作" width="90">
          <template #default="{ row }">
            <!-- 条目16：删除项目（级联确认弹窗）；.stop 防触发行点击跳详情 -->
            <el-button size="small" type="danger" plain @click.stop="confirmDelete(row)">删除</el-button>
          </template>
        </el-table-column>
        <template #empty>
          <EmptyArt>
            <span style="color:var(--vkb-text-3);font-size:13px">还没有采集项目——先建一个主题，把视频归集进来</span>
            <el-button type="primary" size="small" @click="showCreate = true">+ 新建主题项目</el-button>
          </EmptyArt>
        </template>
      </el-table>
    </el-card>

    <!-- 新建主题项目（PRD 5.3：多来源视频归集到同一主题） -->
    <el-dialog v-model="showCreate" title="新建主题项目" width="440px">
      <el-form label-width="80px">
        <el-form-item label="项目名"><el-input v-model="newName" placeholder="如：AI 求职专题" /></el-form-item>
        <el-form-item label="备注"><el-input v-model="newNote" type="textarea" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showCreate = false">取消</el-button>
        <el-button type="primary" @click="create">创建</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
/** 项目列表页：采集项目与主题项目入口；条目16 删除项目（级联）。 */
import { onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import request from '../api/request'
import HelpDot from '../components/HelpDot.vue'
import EmptyArt from '../components/visual/EmptyArt.vue'

const projects = ref<any[]>([])
const showCreate = ref(false)
const newName = ref('')
const newNote = ref('')
const creating = ref(false)  // 全量审核 P2：防双击并发建两个同名项目

async function load() {
  const res: any = await request.get('/projects').catch(() => null)
  projects.value = res?.data || []
}
async function create() {
  if (!newName.value.trim()) return ElMessage.warning('请输入项目名')
  if (creating.value) return
  creating.value = true
  try {
    const res: any = await request.post('/projects', { name: newName.value, note: newNote.value }).catch(() => null)
    if (!res) return
    ElMessage.success('已创建')
    showCreate.value = false
    newName.value = ''; newNote.value = ''
    load()
  } finally {
    creating.value = false
  }
}

// 条目16：删除项目（级联确认弹窗——写明将删 N 条视频/向量/图谱/本地文件）
async function confirmDelete(row: any) {
  const n = row.health?.total ?? row.video_count ?? 0
  try {
    await ElMessageBox.confirm(
      `将删除项目「${row.name}」下的 ${n} 条视频身份证，并级联清理：` +
      '对应的向量索引、知识图谱条目、已下载的本地视频文件。此操作不可恢复。',
      '删除项目确认',
      { type: 'warning', confirmButtonText: '确认删除', cancelButtonText: '取消', confirmButtonClass: 'el-button--danger' },
    )
  } catch { return }
  const res: any = await request.delete(`/projects/${row.id}`).catch(() => null)
  if (res) {
    ElMessage.success(res.msg || '已删除')
    load()
  }
}
onMounted(load)
</script>
