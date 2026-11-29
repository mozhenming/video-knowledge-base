<script setup lang="ts">
import { computed } from 'vue'
/**
 * 04E · 分段进度（样张 A 案：等宽分段）
 * 语义：离散步骤（下载→转写→切分→向量化→入库）——分段比百分比诚实，能看出卡在哪一步。
 */
const props = withDefaults(defineProps<{
  /** 总段数 */
  total?: number
  /** 已完成段数 */
  done?: number
  /** 段标签（可选，悬浮提示） */
  labels?: string[]
}>(), { total: 5, done: 0, labels: () => [] })

const idxs = computed(() => Array.from({ length: Math.max(1, props.total) }, (_, i) => i))  // F6：响应 props.total 变化
</script>

<template>
  <div class="seg" role="progressbar" :aria-valuenow="done" :aria-valuemax="total">
    <span
      v-for="i in idxs" :key="i"
      class="seg-cell" :class="{ on: i < done, now: i === done }"
      :title="labels[i] || ''"
    />
  </div>
</template>

<style scoped>
.seg { display: flex; gap: 3px; }
.seg-cell {
  flex: 1; height: 6px; border-radius: 1px;
  background: color-mix(in srgb, var(--vkb-text-1) 11%, transparent);
  transition: background .3s;
}
.seg-cell.on { background: var(--vkb-primary); }
.seg-cell.now {
  background: var(--vkb-primary); opacity: .55;
  animation: seg-pulse 1.6s ease-in-out infinite;
}
@keyframes seg-pulse { 50% { opacity: .25; } }
@media (prefers-reduced-motion: reduce) {
  .seg-cell.now { animation: none; opacity: .55; }
}
</style>
