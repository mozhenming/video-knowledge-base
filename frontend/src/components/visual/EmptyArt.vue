<script setup lang="ts">
/**
 * 空态插画（阶段2挂账B4：全站空态规范——自绘几何线条插画，与视觉组件族同风格）。
 * 用法：<EmptyArt>可放操作按钮</EmptyArt>；compact 变体用于侧栏/卡片内窄区。
 * 引导型空态约定：必须带 1 个 primary 操作按钮（default slot）。
 */
withDefaults(defineProps<{
  /** 紧凑档：侧栏/卡片内窄区 */
  compact?: boolean
}>(), { compact: false })
</script>

<template>
  <div class="empty-art" :class="{ compact }">
    <svg :width="compact ? 56 : 88" :height="compact ? 44 : 68" viewBox="0 0 88 68" fill="none" aria-hidden="true">
      <!-- 底盘：文件夹剪影（几何线条，与视频库语境呼应） -->
      <path d="M10 24 h16 l6 7 h34 a4 4 0 0 1 4 4 v22 a4 4 0 0 1 -4 4 H10 a4 4 0 0 1 -4 -4 V28 a4 4 0 0 1 4 -4 Z"
        stroke="var(--vkb-line-2)" stroke-width="2" fill="var(--vkb-bg-block)" />
      <!-- 播放键圆 -->
      <circle cx="42" cy="42" r="12" stroke="var(--vkb-primary)" stroke-width="2" fill="var(--vkb-surface)" />
      <path d="M39 36.5 L48 42 L39 47.5 Z" fill="var(--vkb-primary)" opacity=".75" />
      <!-- 装饰点 -->
      <circle cx="70" cy="20" r="3" fill="var(--vkb-primary)" opacity=".35" />
      <circle cx="20" cy="14" r="2" fill="var(--vkb-line-2)" />
    </svg>
    <div class="empty-slot">
      <slot />
    </div>
  </div>
</template>

<style scoped>
.empty-art {
  display: flex; flex-direction: column; align-items: center;
  gap: 12px; padding: 26px 12px; text-align: center;
}
.empty-art.compact { gap: 8px; padding: 14px 8px; }
.empty-slot { display: flex; gap: 8px; flex-wrap: wrap; justify-content: center; }
</style>
