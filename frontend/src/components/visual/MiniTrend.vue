<script setup lang="ts">
/**
 * 05A · 迷你趋势线（样张 B 案：面积渐变折线，无库纯 SVG）
 * 数据源 /api/stats/daily（用户勾采用=授权只读接口）。
 * 18 点采样、44px 高、末端圆点呼吸提示「这是最新值」。
 */
import { computed, useId } from 'vue'

const props = withDefaults(defineProps<{
  /** 按日 count 序列（升序） */
  values?: number[]
  width?: number
  height?: number
}>(), { values: () => [], width: 202, height: 44 })

// 采样到最多 18 点（样张规格）
const pts = computed(() => {
  const src = props.values
  if (!src.length) return []
  const n = 18
  if (src.length <= n) return src.slice()
  const out: number[] = []
  for (let i = 0; i < n; i++) {
    // 窗口求和：把长序列折叠成 18 窗
    const start = Math.floor(i * src.length / n)
    const end = Math.max(start + 1, Math.floor((i + 1) * src.length / n))
    let s = 0
    for (let j = start; j < end && j < src.length; j++) s += src[j]
    out.push(s)
  }
  return out
})

const gradId = `trendArea-${useId()}`  // F7：多实例 id 不冲突
const W = 202, H = 44  // F2：viewBox 与默认 height 对齐，非等比拉伸不再变形
const linePoints = computed(() => {
  const v = pts.value
  if (v.length < 2) return ''
  const max = Math.max(...v, 1)
  const step = (W - 8) / (v.length - 1)
  return v.map((val, i) => {
    const x = 4 + i * step
    const y = 30 - (val / max) * 24 // 30 底边，最高到 6
    return `${x.toFixed(1)},${y.toFixed(1)}`
  }).join(' ')
})

const areaPath = computed(() => {
  const p = linePoints.value
  if (!p) return ''
  const last = pts.value.length
  const step = (W - 8) / (last - 1)
  const xEnd = 4 + (last - 1) * step
  return `M${p.split(' ')[0].replace(',', ' ')} L${p.split(' ').map(s => s.replace(',', ' ')).join(' L')} L${xEnd.toFixed(1)},30 L4,30 Z`
})

const endPoint = computed(() => {
  const p = linePoints.value
  if (!p) return null
  const lastSeg = p.split(' ').pop()!
  const [x, y] = lastSeg.split(',')
  return { x, y }
})
</script>

<template>
  <svg
    class="trend" :viewBox="`0 0 ${W} ${H}`" :width="width" :height="height"
    role="img" aria-label="近 90 日入库趋势"
  >
    <defs>
      <linearGradient :id="gradId" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="var(--vkb-primary)" stop-opacity=".26" />
        <stop offset="100%" stop-color="var(--vkb-primary)" stop-opacity="0" />
      </linearGradient>
    </defs>
    <path v-if="areaPath" :d="areaPath" :fill="`url(#${gradId})`" />
    <polyline
      v-if="linePoints" :points="linePoints" fill="none"
      stroke="var(--vkb-primary)" stroke-width="1.6" stroke-linejoin="round"
    />
    <circle v-if="endPoint" class="trend-dot" :cx="endPoint.x" :cy="endPoint.y" r="2.6" />
  </svg>
</template>

<style scoped>
.trend { display: block; }
.trend-dot {
  fill: var(--vkb-primary);
  transform-box: fill-box; transform-origin: center;  /* F8：Safari 兼容——用 scale 动画替代 r 属性动画 */
  animation: trend-breathe 2.2s ease-in-out infinite;
}
@keyframes trend-breathe {
  0%, 100% { opacity: 1; transform: scale(1); }
  50% { opacity: .55; transform: scale(1.25); }
}
@media (prefers-reduced-motion: reduce) {
  .trend-dot { animation: none; }
}
</style>
