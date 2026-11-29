<script setup lang="ts">
/**
 * 04F · 三行文本骨架（样张 A 案）
 * 高度必须和真实内容一致，否则加载完会跳一下——rows 由调用方按实际行数传。
 */
withDefaults(defineProps<{ rows?: number }>(), { rows: 3 })
</script>

<template>
  <div class="sk" aria-hidden="true">
    <div v-for="i in rows" :key="i" class="sk-row" :style="{ width: i === rows ? '62%' : '100%' }">
      <i />
    </div>
  </div>
</template>

<style scoped>
.sk { display: grid; gap: 10px; }
.sk-row {
  position: relative; height: 14px; border-radius: 3px;
  background: color-mix(in srgb, var(--vkb-text-1) 8%, transparent);
  overflow: hidden;
}
.sk-row i::after {
  content: ""; position: absolute; inset: 0;
  transform: translateX(-100%);
  background: linear-gradient(90deg,
    transparent,
    color-mix(in srgb, var(--vkb-surface) 90%, transparent),
    transparent);
  animation: sk-shim 1.4s ease-in-out infinite;
}
.sk-row:nth-child(2) i::after { animation-delay: .12s; }
.sk-row:nth-child(3) i::after { animation-delay: .24s; }
@keyframes sk-shim { 100% { transform: translateX(100%); } }
@media (prefers-reduced-motion: reduce) {
  .sk-row i::after { animation: none; }
}
</style>
