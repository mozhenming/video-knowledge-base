<template>
  <div>
    <el-row :gutter="16">
      <!-- 概览指标 -->
      <el-col :xs="24" :md="14" :span="14">
        <el-card>
          <template #header><b>运行概览</b></template>
          <el-descriptions :column="2" border size="small">
            <el-descriptions-item label="Cookie 状态">{{ overview.cookie?.status ? statusText(overview.cookie.status) : '未配置' }}</el-descriptions-item>
            <el-descriptions-item label="最近校验">
              {{ (overview.cookie?.last_checked_at || '—').replace('T', ' ').slice(0, 19) }}
            </el-descriptions-item>
            <el-descriptions-item label="采集成功率（7天）">
              {{ overview.collect?.success_rate != null ? overview.collect.success_rate + '%' : '—' }}
              （{{ overview.collect?.tasks_7d ?? 0 }} 个任务）
            </el-descriptions-item>
            <el-descriptions-item label="问答命中率">
              {{ overview.qa?.hit_rate != null ? overview.qa.hit_rate + '%' : '—' }}
              （累计 {{ overview.qa?.total ?? 0 }} 次）
            </el-descriptions-item>
            <el-descriptions-item label="视频总数">{{ overview.videos?.total ?? 0 }}</el-descriptions-item>
            <el-descriptions-item label="搜索次数">{{ overview.search_records ?? 0 }}</el-descriptions-item>
            <el-descriptions-item label="Token 消耗（30天·按模型）" :span="2">
              <b>总计 {{ (overview.token_30d?.total ?? 0).toLocaleString() }}</b>
              <!-- v4 条5：按模型分类统计（费用分模型查看） -->
              <div v-for="(m, name) in (overview.token_30d?.by_model || {})" :key="name" class="token-model-row">
                <span class="token-model-name">{{ name }}</span>
                <el-progress :percentage="tokenPct(m.total)" :stroke-width="8" :show-text="false"
                  style="flex:1;margin:0 8px" />
                <span class="token-kind">{{ m.total.toLocaleString() }}（{{ m.count }} 次）</span>
              </div>
              <div v-if="!Object.keys(overview.token_30d?.by_model || {}).length" class="token-kind">暂无用量</div>
            </el-descriptions-item>
            <el-descriptions-item label="处理级别分布" :span="2">
              <!-- L9：互斥四桶（加总=总数）；「已AI增强」为交叉口径单独展示 -->
              <el-tag size="small">已入知识库 {{ overview.videos?.levels?.['已入知识库'] ?? 0 }}</el-tag>
              <el-tag size="small" type="info" style="margin-left:6px">待向量化 {{ overview.videos?.levels?.['待向量化'] ?? 0 }}</el-tag>
              <el-tag size="small" style="margin-left:6px">仅身份证 {{ overview.videos?.levels?.['仅身份证'] ?? 0 }}</el-tag>
              <el-tag size="small" type="info" style="margin-left:6px">其他 {{ overview.videos?.levels?.['其他'] ?? 0 }}</el-tag>
              <el-tag size="small" type="warning" style="margin-left:6px">已AI增强 {{ overview.videos?.enriched_cross ?? 0 }}（交叉口径）</el-tag>
              <div class="token-kind" style="margin-top:4px">口径：不含演示与已删除数据；四桶加总=总数</div>
            </el-descriptions-item>
          </el-descriptions>
        </el-card>
      </el-col>

      <!-- 知识库体检（借鉴增强 C：对标 Lint） -->
      <el-col :xs="24" :md="10" :span="10">
        <el-card>
          <template #header>
            <div style="display:flex;justify-content:space-between;align-items:center">
              <b>知识库体检（Lint）</b>
              <el-button size="small" @click="loadHealth">重新体检</el-button>
            </div>
          </template>
          <el-descriptions :column="1" border size="small">
            <el-descriptions-item label="孤立视频（无标签未确认）">{{ health.orphan_videos ?? '—' }}</el-descriptions-item>
            <el-descriptions-item label="缺 AI 摘要">{{ health.missing_ai_fields ?? '—' }}</el-descriptions-item>
            <el-descriptions-item label="失效/私密视频">{{ health.invalid_videos ?? '—' }}</el-descriptions-item>
            <el-descriptions-item label="待向量化积压">{{ health.pending_kb ?? '—' }}</el-descriptions-item>
            <el-descriptions-item label="待确认分类">{{ health.pending_folder ?? '—' }}</el-descriptions-item>
            <el-descriptions-item label="待补清单">{{ health.unanswered_questions ?? '—' }}</el-descriptions-item>
          </el-descriptions>
          <div v-if="health.suggestions?.length" class="suggestions">
            <div v-for="(tip, i) in health.suggestions" :key="i">{{ tip }}</div>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <!-- v1.8.0 建议 2：知识图谱可视化（实体关联表） -->
    <el-card style="margin-top:16px">
      <template #header><b>知识图谱（实体关联）</b>
        <div style="float:right">
          <el-button size="small" @click="router.push('/graph')">打开图谱页</el-button>
          <el-button size="small" style="margin-left:8px" @click="loadKgGraph">刷新</el-button>
        </div>
      </template>
      <div v-if="!kgView.available" class="suggestions">知识图谱尚未构建——入库（+入知识库）后后台自动建图。</div>
      <template v-else>
        <div class="suggestions">
          共 {{ kgView.nodes.length }} 个实体（按关联度排序）、{{ kgView.edges.length }} 条关联——
          关联度越高说明该主题在你的收藏里出现越频繁。
        </div>
        <el-table :data="kgView.nodes" size="small" max-height="260" style="margin-top:8px">
          <el-table-column prop="name" label="实体" width="220" show-overflow-tooltip />
          <el-table-column prop="degree" label="关联度" width="90" sortable />
          <el-table-column prop="desc" label="说明" min-width="300" show-overflow-tooltip />
        </el-table>
        <div v-if="kgView.edges.length" style="margin-top:10px">
          <b style="font-size:13px">实体关联（按权重排序 top {{ kgView.edges.length }}）</b>
          <div v-for="(e, i) in kgView.edges" :key="i" class="suggestions" style="margin-top:6px">
            <b>{{ e.source }}</b> ⇄ <b>{{ e.target }}</b>
            <span v-if="e.desc" style="color:var(--vkb-text-3)">—— {{ e.desc }}</span>
          </div>
        </div>
      </template>
    </el-card>

    <!-- 审计日志 -->
    <el-card style="margin-top:16px">
      <template #header><b>审计日志（关键操作可审计）</b></template>
      <el-table :data="logs" size="small" max-height="360">
        <el-table-column prop="action" label="操作" width="180" show-overflow-tooltip>
          <template #default="{ row }"><el-tag size="small" effect="plain">{{ row.action }}</el-tag></template>
        </el-table-column>
        <el-table-column label="详情" min-width="280" show-overflow-tooltip>
          <template #default="{ row }">{{ JSON.stringify(row.detail) }}</template>
        </el-table-column>
        <el-table-column label="时间" width="170">
          <template #default="{ row }">{{ (row.created_at || '').replace('T', ' ').slice(0, 19) }}</template>
        </el-table-column>
      </el-table>
      <el-pagination v-model:current-page="logPage" :page-size="30" :total="logTotal"
        layout="prev, pager, next, total" style="margin-top:10px;justify-content:center" @current-change="loadLogs" />
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { statusText } from '../utils/statusText'
/** 状态与审计页（PRD 8 可观测 + 借鉴增强 C 健康审计）。 */
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import request from '../api/request'

const router = useRouter() // 条1：图谱卡「打开图谱页」跳转

const overview = ref<any>({})
const health = ref<any>({})
const logs = ref<any[]>([])
const logPage = ref(1)
// v1.8.0 建议 2：知识图谱可视化
const kgView = ref<any>({ available: false, nodes: [], edges: [] })
async function loadKgGraph() {
  const res: any = await request.get('/settings/kg/view', { headers: { 'X-Quiet': '1' } }).catch(() => null)
  if (res?.data) kgView.value = res.data
}
const logTotal = ref(0)

async function loadOverview() {
  const res: any = await request.get('/stats/overview').catch(() => null)
  if (res) overview.value = res.data
}
async function loadHealth() {
  const res: any = await request.get('/stats/knowledge-health').catch(() => null)
  if (res) health.value = res.data
}
async function loadLogs() {
  const res: any = await request.get('/stats/audit', { params: { page: logPage.value } }).catch(() => null)
  if (res) { logs.value = res.data.items || []; logTotal.value = res.data.total || 0 }  // P3 修：缺字段兜底
}
// v4 条5：模型占比计算
function tokenPct(t: number) {
  const total = overview.value?.token_30d?.total || 1
  return Math.min(100, Math.round((t / total) * 100))
}

onMounted(() => { loadOverview(); loadHealth(); loadLogs(); loadKgGraph() })
</script>

<style scoped>
.token-model-row { display: flex; align-items: center; margin-top: 4px; }
.token-model-name { font-size: 12px; color: var(--vkb-text-1); width: 130px; }
.token-kind { color: var(--vkb-text-3); font-size: 12px; margin-left: 8px; }
.suggestions { margin-top: 12px; background: var(--vkb-bg-block); border-radius: 6px; padding: 10px 12px;
  font-size: 13px; color: var(--vkb-text-2); line-height: 1.9; }
</style>
