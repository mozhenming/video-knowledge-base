<script setup lang="ts">
/**
 * 04D · 圆环进度（样张 A 案：细环 3px，纯 SVG + stroke-dashoffset）
 * 意见落实（04D）：中心文字与环里外分层——百分比大字在上、标签小字在下，
 * 外留白加大，不再挤在环内同一行。
 */
import { computed } from 'vue'

const props = withDefaults(defineProps<{
  /** 0~1 */
  percent?: number
  /** 直径（像素） */
  size?: number
  /** 环下标签文字 */
  label?: string
  stroke?: number
}>(), { percent: 0, size: 72, label: '', stroke: 3 })

const R = 26 // viewBox 固定半径，尺寸由外层缩放
const CIRC = 2 * Math.PI * R // 163.36
const pct = computed(() => Math.max(0, Math.min(1, props.percent)))
const offset = computed(() => CIRC * (1 - pct.value))
// F1 修复：stroke prop 真正生效——把像素宽换算为 viewBox 单位（60 坐标系），各尺寸环宽一致
const strokeUnits = computed(() => Math.max(1, (props.stroke * 60) / props.size))
</script>

<template>
  <div class="ring" :style="{ width: size + 'px', height: size + 'px' }">
    <svg viewBox="0 0 60 60" :width="size" :height="size" aria-hidden="true">
      <circle class="ring-track" cx="30" cy="30" :r="R" fill="none" :stroke-width="strokeUnits" />
      <circle
        class="ring-fill" cx="30" cy="30" :r="R" fill="none"
        :stroke-width="strokeUnits"
        :stroke-dasharray="CIRC.toFixed(1)" :stroke-dashoffset="offset.toFixed(1)"
      />
    </svg>
    <!-- 中心文字里外分层：百分比大字 + 标签小字，与环留足间距 -->
    <div class="ring-center">
      <div class="ring-num">{{ Math.round(pct * 100) }}<span class="ring-pct">%</span></div>
      <div v-if="label" class="ring-label">{{ label }}</div>
    </div>
  </div>
</template>

<style scoped>
.ring { position: relative; display: inline-grid; place-items: center; }
svg { transform: rotate(-90deg); }
.ring-track { stroke: var(--vkb-line); }
.ring-fill {
  stroke: var(--vkb-primary); stroke-linecap: round;
  animation: ring-in 1.3s cubic-bezier(.2, .8, .2, 1) both;
}
@keyframes ring-in { from { stroke-dashoffset: 163.4; } }
.ring-center {
  position: absolute; inset: 0;
  display: grid; place-content: center; text-align: center;
  gap: 1px; padding: 0 10px;
}
.ring-num {
  /* 字号走 CSS 变量：外层按环径放大数字（默认 15px 兼容小环） */
  font-size: var(--ring-num-size, 15px); font-weight: 600; color: var(--vkb-text-1);
  line-height: 1.1; font-variant-numeric: tabular-nums;
}
.ring-pct { font-size: calc(var(--ring-num-size, 15px) * 0.67); font-weight: 400; color: var(--vkb-text-3); margin-left: 1px; }
.ring-label {
  font-size: calc(var(--ring-num-size, 15px) * 0.5); color: var(--vkb-text-3); line-height: 1.2;
  max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
@media (prefers-reduced-motion: reduce) {
  .ring-fill { animation: none; }
}
</style>
