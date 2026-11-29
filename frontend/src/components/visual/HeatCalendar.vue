<script setup lang="ts">
/**
 * 10D · 热力日历（样张 A 案：直角方格，13 列 × 7 行，每格 11px）
 * 4 档强度全部由 --vkb-primary 派生，不为热力图另发明一套绿。
 * 数据源 /api/stats/daily（只读，用户勾采用=授权）。
 */
import { computed } from 'vue'

const props = withDefaults(defineProps<{
  /** 按日 {date,count} 序列（升序，≤91 天） */
  series?: { date: string; count: number }[]
}>(), { series: () => [] })

interface Cell { date: string; count: number; level: 0 | 1 | 2 | 3 | 4 }

// 尾部取 91 天（13×7），从周日对齐开头（GitHub 口径：列=周，行=星期几）
const cells = computed<Cell[]>(() => {
  const src = props.series.slice(-91)
  if (!src.length) return []
  // 首格按其星期补位（空格），使每列对齐周一~周日
  const first = new Date(src[0].date + 'T00:00:00')
  const pad = (first.getDay() + 6) % 7 // 周一=0
  const max = Math.max(...src.map(s => s.count), 1)
  const out: (Cell | null)[] = Array.from({ length: pad }, () => null)
  for (const s of src) {
    const c = s.count
    const level: Cell['level'] = c === 0 ? 0 : c / max <= .25 ? 1 : c / max <= .5 ? 2 : c / max < 1 ? 3 : 4
    out.push({ date: s.date, count: c, level })
  }
  while (out.length % 7 !== 0) out.push(null)
  return out as Cell[]
})

const cols = computed(() => {
  const arr = cells.value
  const rows: (Cell | null)[][] = []
  for (let i = 0; i < arr.length; i += 7) rows.push(arr.slice(i, i + 7))
  return rows
})
</script>

<template>
  <div class="heat" role="img" aria-label="近 90 日入库热力">
    <div class="heat-grid">
      <div v-for="(col, ci) in cols" :key="ci" class="heat-col">
        <template v-for="(cell, ri) in col" :key="ri">
          <span
            v-if="cell" class="cell" :class="'l' + cell.level"
            :title="`${cell.date}：入库 ${cell.count} 条`"
          />
          <span v-else class="cell blank" />
        </template>
      </div>
    </div>
    <div class="heat-legend">
      <span>少</span>
      <span v-for="l in 5" :key="l" class="cell" :class="'l' + (l - 1)" />
      <span>多</span>
    </div>
  </div>
</template>

<style scoped>
.heat-grid { display: flex; gap: 3px; }
.heat-col { display: flex; flex-direction: column; gap: 3px; }
.cell {
  width: 11px; height: 11px; border-radius: 2px; /* 直角方格（小圆角防锐边划屏） */
  background: color-mix(in srgb, var(--vkb-text-1) 7%, transparent);
}
.cell.l1 { background: color-mix(in srgb, var(--vkb-primary) 25%, transparent); }
.cell.l2 { background: color-mix(in srgb, var(--vkb-primary) 45%, transparent); }
.cell.l3 { background: color-mix(in srgb, var(--vkb-primary) 70%, transparent); }
.cell.l4 { background: var(--vkb-primary); }
.cell.blank { background: transparent; }
.heat-legend {
  display: flex; align-items: center; gap: 3px; margin-top: 8px;
  /* 阶段2字号收敛备案特例：10px 图例与 9px 格子同比例（热力图专用，收 12px 会大于格子本身） */
  font-size: 10px; color: var(--vkb-text-3);
}
.heat-legend .cell { width: 9px; height: 9px; }
</style>
