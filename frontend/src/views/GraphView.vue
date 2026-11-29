<template>
  <!-- 01C·B 渐隐点阵页底：知识图谱页语义（节点-网格感，DESIGN.md §16.1） -->
  <div class="graph-page bg-dots">
    <!-- 条1（v1.8.1）：知识图谱独立页——侧边导航直达，ECharts 力导向+实体/关联列表 -->
    <el-card>
      <template #header>
        <b>知识图谱</b>
        <span class="tip" style="margin-left:12px">
          节点=实体（大小按关联度）、连线=共现关联（粗细按权重）——可拖拽节点、滚轮缩放；点击节点高亮其关联。
        </span>
        <div style="float:right">
          <el-select v-model="limit" size="small" style="width:160px;margin-right:8px" @change="load">
            <el-option :value="40" label="Top 40 实体" />
            <el-option :value="80" label="Top 80 实体" />
            <el-option :value="150" label="Top 150 实体" />
          </el-select>
          <el-button size="small" :loading="loading" @click="load">刷新</el-button>
        </div>
      </template>

      <!-- O3：数据异常必须自查提示而非静默空 -->
      <el-alert v-if="loaded && !kgView.available" type="info" :closable="false" style="margin-bottom:10px"
        title="知识图谱尚未构建——入库（+入知识库）后后台自动建图，建完刷新本页。" />
      <!-- 修复（20261118）：available=True 但 0 实体（全新安装/空库）此前两个提示都不命中
           =白画布无任何引导；补空库空态 -->
      <el-alert v-else-if="loaded && kgView.available && !kgView.nodes.length" type="info" :closable="false"
        style="margin-bottom:10px"
        title="图谱还没有实体——把视频「+入知识库」后后台会自动抽取实体建图，建完刷新本页即可查看。" />
      <el-alert v-else-if="loaded && kgView.available && kgView.nodes.length && !kgView.edges.length"
        type="warning" :closable="false" style="margin-bottom:10px"
        title="图谱关联提取异常：检测到实体但关联边为 0——请重建图谱（把视频重新加入知识库触发后台建图），或查看后端日志「图谱可视化数据不可用」。"
        description="正常图谱应同时存在实体与关联边；边数为 0 说明关系数据未能加载。" />

      <div v-show="hasGraph" ref="chartEl" style="width:100%;height:560px" />

      <template v-if="kgView.nodes.length">
        <el-divider />
        <div class="tip" style="margin-bottom:8px">
          共 {{ kgView.nodes.length }} 个实体（按关联度排序）、{{ kgView.edges.length }} 条关联
          ——关联度越高说明该主题在你的收藏里出现越频繁。
        </div>
        <el-row :gutter="16">
          <el-col :xs="24" :sm="24" :md="12" :span="12">
            <el-table :data="kgView.nodes" size="small" max-height="300">
              <el-table-column prop="name" label="实体" width="200" show-overflow-tooltip />
              <el-table-column prop="degree" label="关联度" width="90" sortable />
              <el-table-column prop="desc" label="说明" min-width="220" show-overflow-tooltip />
              <template #empty>
                <EmptyArt compact>
                  <span style="color:var(--vkb-text-3);font-size:13px">暂无实体——视频加入知识库并向量化后自动生成</span>
                </EmptyArt>
              </template>
            </el-table>
          </el-col>
          <el-col :xs="24" :sm="24" :md="12" :span="12">
            <el-table :data="kgView.edges" size="small" max-height="300">
              <el-table-column label="关联" min-width="240">
                <template #default="{ row }">
                  <b>{{ row.source }}</b> ⇄ <b>{{ row.target }}</b>
                </template>
              </el-table-column>
              <el-table-column prop="weight" label="权重" width="80" sortable />
              <el-table-column prop="desc" label="说明" min-width="180" show-overflow-tooltip />
              <template #empty>
                <EmptyArt compact>
                  <span style="color:var(--vkb-text-3);font-size:13px">暂无关联——入库视频越多，实体关联越丰富</span>
                </EmptyArt>
              </template>
            </el-table>
          </el-col>
        </el-row>
      </template>
    </el-card>
  </div>
</template>

<script setup lang="ts">
/**
 * 知识图谱独立页（v1.8.1 条1）：
 * - 此前图谱展示埋在「状态与审计」页最底部卡片，入口太深=功能价值未兑现；
 * - 本页用 ECharts 力导向渲染 /kg/view（节点=实体、连线=关联边），列表兜底。
 * - O3：边=0 等数据异常给出自查提示（与 N4 修复配套）。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import * as echarts from 'echarts'
import request from '../api/request'
import EmptyArt from '../components/visual/EmptyArt.vue'

const loading = ref(false)
const loaded = ref(false)
const limit = ref(80)
const kgView = ref<any>({ nodes: [], edges: [], available: false })
const chartEl = ref<HTMLElement | null>(null)
let chart: echarts.ECharts | null = null

const hasGraph = computed(() =>
  loaded.value && kgView.value.available && kgView.value.nodes.length > 0)

/** N5 防御：实体/边说明里的 <SEP> 多段分隔符替换为可读分隔（后端亦清洗，双保险） */
function cleanSep(s: string): string {
  return String(s || '').replace(/<SEP>/gi, '；').trim()
}

/** 审核修：echarts HTML tooltip 拼接字段统一转义（实体 desc 源自第三方内容） */
function esc(s: string): string {
  return String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;')
}

let loadSeq = 0  // P3 修（20261118）：过期响应守卫——Top40/80/150 快速切换旧响应曾覆盖新结果
async function load() {
  const seq = ++loadSeq
  loading.value = true
  const res: any = await request
    .get('/settings/kg/view', { params: { limit: limit.value }, headers: { 'X-Quiet': '1' } })
    .catch(() => null)
  if (seq !== loadSeq) return
  loading.value = false
  loaded.value = true
  kgView.value = res?.data || { nodes: [], edges: [], available: false }
  kgView.value.nodes = (kgView.value.nodes || []).map((n: any) => ({ ...n, desc: cleanSep(n.desc) }))
  kgView.value.edges = (kgView.value.edges || []).map((e: any) => ({ ...e, desc: cleanSep(e.desc) }))
  renderChart()
}

async function renderChart() {
  if (!hasGraph.value) return
  // 审核修（（红））：v-show 刚翻真时 DOM 未刷新，init 拿到 0×0 画布→首屏恒空白
  await nextTick()
  if (!chartEl.value) return
  if (!chart) chart = echarts.init(chartEl.value)
  // v1.8.5 审核修：echarts 是 canvas 渲染，不认 CSS var()——色值必须运行时解析 token 实值
  const cssVar = (name: string, fallback: string): string =>
    getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback
  chart.resize() // 二次保险：容器尺寸就绪后再定一次
  const nodes = kgView.value.nodes.map((n: any) => ({
    id: n.name,
    name: n.name,
    symbolSize: Math.min(60, 8 + (n.degree || 1) * 4),
    category: 0,
    value: n.degree,
    title: n.desc,
  }))
  const links = kgView.value.edges.map((e: any) => ({
    source: e.source,
    target: e.target,
    lineStyle: { width: Math.max(0.5, Math.min(6, e.weight || 1)), opacity: 0.55, curveness: 0.15 },
  }))
  chart.setOption({
    tooltip: {
      formatter: (p: any) => p.dataType === 'edge'
        ? `${esc(p.data.source)} ⇄ ${esc(p.data.target)}`
        : `${esc(p.name)}（关联度 ${p.value}）${p.data.title ? '<br/>' + esc(p.data.title) : ''}`,
    },
    series: [{
      type: 'graph',
      layout: 'force',
      roam: true,          // 拖拽平移+滚轮缩放
      draggable: true,     // 拖拽单个节点
      data: nodes,
      links,
      force: { repulsion: 140, edgeLength: [40, 130], gravity: 0.08, friction: 0.2 },
      label: { show: nodes.length <= 60, fontSize: 10, color: cssVar('--vkb-text-2', '#606266'), position: 'right' },
      emphasis: { focus: 'adjacency' },  // 点击节点高亮相邻关联
      lineStyle: { color: cssVar('--vkb-text-4', '#C0C4CC') },
      itemStyle: { color: cssVar('--vkb-primary', '#409EFF') },
    }],
  }, true)
}

function onResize() { chart?.resize() }

onMounted(async () => {
  await load()
  window.addEventListener('resize', onResize)
})
onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  chart?.dispose()
  chart = null
})
</script>

<style scoped>
/* 01C·B 点阵页底：给点阵层留呼吸空间（点阵本身是全局 .bg-dots） */
.graph-page {
  min-height: calc(100vh - 96px);
  padding: 4px 2px 24px;
}
</style>
