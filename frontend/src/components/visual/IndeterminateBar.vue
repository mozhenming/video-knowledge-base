<script setup lang="ts">
/**
 * 04G · 不确定进度（样张 B 案：来回扫条）
 * 后端给不出百分比时不要假装 90%——来回扫是诚实信号，配 f2 采集这类不可控耗时。
 */
</script>

<template>
  <div class="ind" role="progressbar" aria-label="进行中（无百分比）">
    <i />
  </div>
</template>

<style scoped>
.ind {
  position: relative; height: 6px; border-radius: 99px;
  background: color-mix(in srgb, var(--vkb-text-1) 9%, transparent);
  overflow: hidden;
}
.ind i {
  position: absolute; top: 0; bottom: 0; width: 34%;
  border-radius: 99px; background: var(--vkb-primary);
  animation: ind-sweep 1.5s cubic-bezier(.45, 0, .2, 1) infinite;
}
@keyframes ind-sweep {
  0% { transform: translateX(-110%); }
  100% { transform: translateX(330%); }
}
@media (prefers-reduced-motion: reduce) {
  /* F3：降级彻底——静止渐变条替代无限扫动（前庭安全） */
  .ind i { animation: none; width: 100%; opacity: .4; background: linear-gradient(90deg, transparent, var(--vkb-primary), transparent); }
}
</style>
